import numpy as np
import pytest

from toolgate.hnsw import HNSW, exact_knn, normalise, recall_at_k


def clustered(n: int, dim: int, clusters: int, seed: int) -> np.ndarray:
    """Points around a few centres: closer to real embeddings than uniform noise."""
    rng = np.random.default_rng(seed)
    centres = rng.normal(size=(clusters, dim))
    labels = rng.integers(0, clusters, size=n)
    return normalise(centres[labels] + 0.35 * rng.normal(size=(n, dim)))


@pytest.fixture(scope="module")
def built():
    data = clustered(2000, 32, 20, seed=1)
    index = HNSW(dim=32, M=12, ef_construction=100, seed=0)
    index.add_items(data)
    queries = clustered(100, 32, 20, seed=2)
    return index, data, queries


def test_empty_index_returns_nothing():
    assert HNSW(dim=4).query(np.ones(4)) == []


def test_single_vector_finds_itself():
    index = HNSW(dim=3)
    index.add(np.array([1.0, 0.0, 0.0]))
    [(i, d)] = index.query(np.array([1.0, 0.0, 0.0]), k=1)
    assert i == 0 and d == pytest.approx(0.0, abs=1e-6)


def test_recall_is_high(built):
    index, data, queries = built
    truth = exact_knn(data, queries, k=10)
    found = [[i for i, _ in index.query(q, k=10, ef_search=100)] for q in queries]
    assert recall_at_k(found, truth) >= 0.95


def test_wider_search_never_hurts_much(built):
    index, data, queries = built
    truth = exact_knn(data, queries, k=10)
    narrow = recall_at_k([[i for i, _ in index.query(q, 10, ef_search=10)] for q in queries], truth)
    wide = recall_at_k([[i for i, _ in index.query(q, 10, ef_search=200)] for q in queries], truth)
    assert wide >= narrow


def test_results_are_sorted_closest_first(built):
    index, _, queries = built
    dists = [d for _, d in index.query(queries[0], k=10)]
    assert dists == sorted(dists)


def test_link_counts_stay_within_limits(built):
    index, _, _ = built
    for layer, adjacency in enumerate(index.graph):
        limit = index.M0 if layer == 0 else index.M
        assert all(len(links) <= limit for links in adjacency.values())


def test_layers_thin_out(built):
    index, _, _ = built
    sizes = [len(layer) for layer in index.graph]
    assert sizes[0] == len(index)
    assert all(a >= b for a, b in zip(sizes, sizes[1:]))
    # Each layer up holds about 1/M of the one below; layer 1 should be small.
    assert sizes[1] < sizes[0] / 4


def test_same_seed_same_graph():
    data = clustered(300, 8, 5, seed=3)
    a, b = HNSW(8, seed=7), HNSW(8, seed=7)
    a.add_items(data)
    b.add_items(data)
    assert a.graph == b.graph


def test_search_does_less_work_than_brute_force(built):
    index, _, queries = built
    index.distance_calls = 0
    for q in queries:
        index.query(q, k=10, ef_search=50)
    assert index.distance_calls / len(queries) < len(index) / 2
