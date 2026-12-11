"""Three ways to find tools for a request, and one way to combine them.

- BM25: keyword match. Good at exact names ("weread", "pdf", "maven").
- Dense: embedding similarity. Good at meaning ("make a chart" ~ "generate_word_cloud_chart").
- Hybrid: run both, merge the two ranked lists with reciprocal rank fusion.
"""

from __future__ import annotations

import os
import re
from typing import Protocol

import bm25s
import numpy as np

from toolgate.catalog import Tool
from toolgate.hnsw import HNSW, normalise

EMBED_MODEL = "BAAI/bge-small-en-v1.5"  # 384 dims, ~67 MB, runs on CPU via ONNX
# bge models were trained with this prefix on queries (not on documents).
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def tool_text(tool: Tool) -> str:
    """What we index for each tool: its name in words, server, description, parameter names."""
    words = re.sub(r"[_\-]+", " ", tool.name)
    params = ", ".join(tool.params)
    return f"{words} ({tool.server}): {tool.description} Parameters: {params}"


def tokenise(text: str) -> list[str]:
    """Split snake_case and camelCase, so 'get_stock_price' matches 'stock price'."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return [t for t in re.split(r"[^a-z0-9]+", text.lower()) if len(t) > 1]


class Retriever(Protocol):
    def search(self, query: str, k: int) -> list[int]: ...


class BM25Retriever:
    def __init__(self, tools: list[Tool]):
        self.index = bm25s.BM25()  # defaults: k1=1.5 (repeat saturation), b=0.75 (length normalisation)
        self.index.index([tokenise(tool_text(t)) for t in tools], show_progress=False)
        self.n = len(tools)

    def search(self, query: str, k: int) -> list[int]:
        tokens = tokenise(query)
        if not tokens:
            return []
        ids, scores = self.index.retrieve([tokens], k=min(k, self.n), show_progress=False)
        return [int(i) for i, s in zip(ids[0], scores[0]) if s > 0]


class Embedder:
    def __init__(self, model: str = EMBED_MODEL):
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        from fastembed import TextEmbedding

        self.model = TextEmbedding(model)
        self._cache: dict[str, np.ndarray] = {}

    def docs(self, texts: list[str]) -> np.ndarray:
        return normalise(np.array(list(self.model.embed(texts))))

    def query(self, text: str) -> np.ndarray:
        if text not in self._cache:  # agents repeat queries; embedding is the slow part
            self._cache[text] = normalise(np.array(list(self.model.embed([QUERY_PREFIX + text])))[0])
        return self._cache[text]


class DenseRetriever:
    """Embedding search, either exact (compare with every tool) or through our HNSW."""

    def __init__(self, tools: list[Tool], embedder: Embedder, use_hnsw: bool = False,
                 ef_search: int = 40, vectors: np.ndarray | None = None):
        self.embedder = embedder
        self.vectors = vectors if vectors is not None else embedder.docs([tool_text(t) for t in tools])
        self.ef_search = ef_search
        self.hnsw = None
        if use_hnsw:
            self.hnsw = HNSW(dim=self.vectors.shape[1], M=16, ef_construction=200, seed=0)
            self.hnsw.add_items(self.vectors)

    def search_vector(self, q: np.ndarray, k: int) -> list[int]:
        if self.hnsw is not None:
            return [i for i, _ in self.hnsw.query(q, k=k, ef_search=self.ef_search)]
        return np.argsort(-(self.vectors @ q))[:k].tolist()

    def search(self, query: str, k: int) -> list[int]:
        return self.search_vector(self.embedder.query(query), k)


def rrf(rankings: list[list[int]], k: int, c: int = 60) -> list[int]:
    """Reciprocal rank fusion: score = sum of 1/(c + rank) over the lists.

    Uses only ranks, never raw scores, so BM25 scores and cosine similarities
    don't need to be on the same scale. c=60 is the value from the original
    paper (Cormack et al., 2009); it damps the difference between rank 1 and 2.
    """
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking):
            scores[item] = scores.get(item, 0.0) + 1.0 / (c + rank + 1)
    return sorted(scores, key=lambda i: -scores[i])[:k]


class HybridRetriever:
    def __init__(self, bm25: BM25Retriever, dense: DenseRetriever, depth: int = 50):
        self.bm25, self.dense, self.depth = bm25, dense, depth

    def search(self, query: str, k: int) -> list[int]:
        return rrf([self.bm25.search(query, self.depth), self.dense.search(query, self.depth)], k)
