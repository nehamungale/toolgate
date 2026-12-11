"""HNSW from scratch, for learning. Production uses pgvector's HNSW index.

Follows Malkov & Yashunin (2016), "Efficient and robust approximate nearest
neighbor search using Hierarchical Navigable Small World graphs".

The idea in three lines:
  1. Every vector is a node in a graph, linked to a few close neighbours.
  2. Searching = start somewhere, keep stepping to whichever neighbour is
     closer to the query, stop when nothing closer is left (greedy search).
  3. Greedy search on one big graph takes many small steps, so we stack
     sparser copies on top (like a skip list): the top layers have few nodes
     and long links for big jumps, layer 0 has every node for the fine search.

Distance is cosine distance (1 - cosine similarity) on unit vectors, which is
what sentence embeddings are compared with.
"""

from __future__ import annotations

import heapq
import math

import numpy as np


def normalise(x: np.ndarray) -> np.ndarray:
    """Scale vectors to length 1, so a dot product is cosine similarity."""
    x = np.asarray(x, dtype=np.float32)
    norms = np.linalg.norm(x, axis=-1, keepdims=True)
    return x / np.maximum(norms, 1e-12)


class HNSW:
    """A small, readable HNSW index over unit vectors.

    M:               links each node keeps per layer (layer 0 keeps 2*M).
                     More links = better recall, more memory, slower build.
    ef_construction: how wide the search is while inserting. Wider = better
                     graph, slower build.
    ef_search:       how wide the search is at query time (set per query).
                     The main recall/speed dial you tune after building.
    """

    def __init__(self, dim: int, M: int = 16, ef_construction: int = 200, seed: int = 0):
        if M < 2:
            raise ValueError("M must be at least 2")
        self.dim = dim
        self.M = M
        self.M0 = 2 * M  # layer 0 holds every node, so it gets more links
        self.ef_construction = max(ef_construction, M)
        # mL sets how fast layers thin out. With 1/ln(M), each layer up has
        # about 1/M as many nodes as the one below it.
        self.mL = 1.0 / math.log(M)
        self.rng = np.random.default_rng(seed)

        self._store = np.empty((1024, dim), dtype=np.float32)  # grows by doubling
        self.count = 0
        # graph[layer][node] = list of neighbour ids on that layer
        self.graph: list[dict[int, list[int]]] = []
        self.entry_point: int | None = None
        self.distance_calls = 0  # counted so the benchmark can show work done

    def __len__(self) -> int:
        return self.count

    @property
    def vectors(self) -> np.ndarray:
        return self._store[: self.count]

    # ---- distances -------------------------------------------------------

    def _dist(self, q: np.ndarray, ids: list[int]) -> np.ndarray:
        self.distance_calls += len(ids)
        return 1.0 - self.vectors[ids] @ q

    # ---- the core: greedy beam search on one layer ------------------------

    def _search_layer(self, q: np.ndarray, entry: list[int], ef: int, layer: int) -> list[tuple[float, int]]:
        """Return up to ef (distance, id) pairs closest to q on this layer.

        Two heaps:
          candidates: nodes still to expand, closest first (min-heap)
          results:    best ef found so far, furthest on top (max-heap, negated)
        Stop when the closest unexpanded candidate is further than the worst
        result: nothing reachable from it can improve the answer.
        """
        visited = set(entry)
        d = self._dist(q, entry)
        candidates = [(float(di), i) for di, i in zip(d, entry)]
        heapq.heapify(candidates)
        results = [(-float(di), i) for di, i in zip(d, entry)]
        heapq.heapify(results)
        while len(results) > ef:
            heapq.heappop(results)

        adjacency = self.graph[layer]
        while candidates:
            dist_c, c = heapq.heappop(candidates)
            if dist_c > -results[0][0]:
                break
            fresh = [n for n in adjacency[c] if n not in visited]
            if not fresh:
                continue
            visited.update(fresh)
            for dist_n, n in zip(self._dist(q, fresh), fresh):
                dist_n = float(dist_n)
                if len(results) < ef or dist_n < -results[0][0]:
                    heapq.heappush(candidates, (dist_n, n))
                    heapq.heappush(results, (-dist_n, n))
                    if len(results) > ef:
                        heapq.heappop(results)
        return sorted((-negd, i) for negd, i in results)

    # ---- choosing which links to keep -----------------------------------

    def _select_neighbours(self, candidates: list[tuple[float, int]], m: int) -> list[int]:
        """The paper's heuristic (Algorithm 4), without its optional extras.

        Taking the m closest is not enough: in a tight cluster they all point
        at each other and the graph loses its bridges to other clusters. So a
        candidate is kept only if it is closer to the new node than to every
        neighbour already kept. That keeps links pointing in different
        directions. If that leaves fewer than m, fill up with the closest of
        the rejected ones (the paper's keepPrunedConnections).
        """
        kept: list[int] = []
        pruned: list[int] = []
        for dist_c, c in sorted(candidates):
            if len(kept) >= m:
                break
            if kept:
                to_kept = 1.0 - self.vectors[kept] @ self.vectors[c]
                if np.any(to_kept < dist_c):
                    pruned.append(c)
                    continue
            kept.append(c)
        for c in pruned:
            if len(kept) >= m:
                break
            kept.append(c)
        return kept

    # ---- insertion -------------------------------------------------------

    def _random_level(self) -> int:
        # Exponentially decaying: most nodes live only on layer 0.
        return int(-math.log(1.0 - self.rng.random()) * self.mL)

    def add(self, vector: np.ndarray) -> int:
        q = normalise(vector).reshape(self.dim)
        new_id = self.count
        if new_id == len(self._store):
            self._store = np.vstack([self._store, np.empty_like(self._store)])
        self._store[new_id] = q
        self.count += 1
        level = self._random_level()
        while len(self.graph) <= level:
            self.graph.append({})
        for layer in range(level + 1):
            self.graph[layer][new_id] = []

        if self.entry_point is None:
            self.entry_point = new_id
            return new_id

        ep_level = self._level_of(self.entry_point)
        entry = [self.entry_point]

        # Phase 1: above the new node's level, just find a good entry point
        # (ef=1, pure greedy descent).
        for layer in range(ep_level, level, -1):
            entry = [self._search_layer(q, entry, 1, layer)[0][1]]

        # Phase 2: from the new node's level down, search wide and link.
        for layer in range(min(level, ep_level), -1, -1):
            found = self._search_layer(q, entry, self.ef_construction, layer)
            m_max = self.M0 if layer == 0 else self.M
            neighbours = self._select_neighbours(found, self.M)
            self.graph[layer][new_id] = neighbours
            for n in neighbours:
                links = self.graph[layer][n]
                links.append(new_id)
                if len(links) > m_max:  # too many links: re-prune that node
                    d = 1.0 - self.vectors[links] @ self.vectors[n]
                    self.graph[layer][n] = self._select_neighbours(list(zip(d.tolist(), links)), m_max)
            entry = [i for _, i in found]

        if level > ep_level:
            self.entry_point = new_id
        return new_id

    def add_items(self, vectors: np.ndarray) -> None:
        for v in normalise(vectors):
            self.add(v)

    def _level_of(self, node: int) -> int:
        for layer in range(len(self.graph) - 1, -1, -1):
            if node in self.graph[layer]:
                return layer
        raise KeyError(node)

    # ---- query -----------------------------------------------------------

    def query(self, vector: np.ndarray, k: int = 10, ef_search: int = 50) -> list[tuple[int, float]]:
        """Return the k nearest ids as (id, cosine distance), closest first."""
        if self.entry_point is None:
            return []
        q = normalise(vector).reshape(self.dim)
        entry = [self.entry_point]
        for layer in range(self._level_of(self.entry_point), 0, -1):
            entry = [self._search_layer(q, entry, 1, layer)[0][1]]
        found = self._search_layer(q, entry, max(ef_search, k), 0)
        return [(i, d) for d, i in found[:k]]


def exact_knn(vectors: np.ndarray, queries: np.ndarray, k: int) -> np.ndarray:
    """Brute-force ground truth: compare each query with every vector."""
    sims = normalise(queries) @ normalise(vectors).T
    return np.argsort(-sims, axis=1)[:, :k]


def recall_at_k(found: list[list[int]], truth: np.ndarray) -> float:
    """Share of the true k nearest that the index returned."""
    k = truth.shape[1]
    hits = sum(len(set(f[:k]) & set(t)) for f, t in zip(found, truth.tolist()))
    return hits / truth.size
