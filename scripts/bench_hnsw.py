"""Benchmark the from-scratch HNSW against exact search and hnswlib.

    uv run python scripts/bench_hnsw.py            # full run, a few minutes
    uv run python scripts/bench_hnsw.py --quick    # small run for a smoke test

Writes docs/hnsw-bench.json and docs/hnsw-bench.png.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import hnswlib
import numpy as np

from toolgate.hnsw import HNSW, exact_knn, normalise, recall_at_k

OUT = Path(__file__).resolve().parent.parent / "docs"
K = 10
EF_SEARCH = [10, 20, 40, 80, 160, 320]
M_VALUES = [4, 8, 16, 32]


def clustered(n: int, dim: int, clusters: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    centres = rng.normal(size=(clusters, dim))
    labels = rng.integers(0, clusters, size=n)
    return normalise(centres[labels] + 0.35 * rng.normal(size=(n, dim)))


def low_rank(n: int, dim: int, intrinsic: int, seed: int) -> np.ndarray:
    """Clusters on a 16-dimensional surface inside 384 dimensions.

    Real sentence embeddings behave more like this than like full-rank noise:
    they use 384 numbers but vary along far fewer directions.
    """
    rng = np.random.default_rng(seed)
    basis = np.random.default_rng(99).normal(size=(intrinsic, dim))
    centres = np.random.default_rng(98).normal(size=(50, intrinsic))
    labels = rng.integers(0, 50, size=n)
    z = centres[labels] + 0.35 * rng.normal(size=(n, intrinsic))
    return normalise(z @ basis + 0.02 * rng.normal(size=(n, dim)))


DATASETS = {
    "low intrinsic dimension (embedding-like)": lambda n, dim, seed: low_rank(n, dim, 16, seed),
    "full-rank noise (hard case)": lambda n, dim, seed: clustered(n, dim, 50, seed),
}


def timed_queries(fn, queries):
    t0 = time.perf_counter()
    found = [fn(q) for q in queries]
    return found, (time.perf_counter() - t0) / len(queries) * 1000


def run(make, n: int, dim: int, n_queries: int, m_sweep_n: int) -> dict:
    data = make(n, dim, 1)
    queries = make(n_queries, dim, 2)

    t0 = time.perf_counter()
    truth = exact_knn(data, queries, K)
    exact_ms = (time.perf_counter() - t0) / n_queries * 1000

    t0 = time.perf_counter()
    ours = HNSW(dim, M=16, ef_construction=200, seed=0)
    ours.add_items(data)
    ours_build = time.perf_counter() - t0

    t0 = time.perf_counter()
    lib = hnswlib.Index(space="cosine", dim=dim)
    lib.init_index(max_elements=n, M=16, ef_construction=200, random_seed=0)
    lib.add_items(data, num_threads=1)
    lib_build = time.perf_counter() - t0

    ef_rows = []
    for ef in EF_SEARCH:
        ours.distance_calls = 0
        found, ms = timed_queries(lambda q: [i for i, _ in ours.query(q, K, ef)], queries)
        row = {"ef_search": ef, "ours_recall": recall_at_k(found, truth), "ours_ms": ms,
               "ours_distance_calls": ours.distance_calls / n_queries}
        lib.set_ef(ef)
        found, ms = timed_queries(lambda q: lib.knn_query(q, k=K)[0][0].tolist(), queries)
        row |= {"hnswlib_recall": recall_at_k(found, truth), "hnswlib_ms": ms}
        ef_rows.append(row)
        print(row)

    # How M changes recall and build time (ours only, smaller set).
    sub, sub_truth = data[:m_sweep_n], exact_knn(data[:m_sweep_n], queries, K)
    m_rows = []
    for m in M_VALUES:
        t0 = time.perf_counter()
        idx = HNSW(dim, M=m, ef_construction=200, seed=0)
        idx.add_items(sub)
        build = time.perf_counter() - t0
        found, ms = timed_queries(lambda q: [i for i, _ in idx.query(q, K, 40)], queries)
        m_rows.append({"M": m, "recall_at_ef40": recall_at_k(found, sub_truth), "query_ms": ms, "build_s": build})
        print(m_rows[-1])

    return {
        "setup": {"n": n, "dim": dim, "queries": n_queries, "k": K, "M": 16, "ef_construction": 200, "m_sweep_n": m_sweep_n},
        "exact_ms_per_query_numpy": exact_ms,
        "build_seconds": {"ours": ours_build, "hnswlib_1_thread": lib_build},
        "ef_sweep": ef_rows,
        "m_sweep": m_rows,
    }


def plot(results: dict) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (a, b) = plt.subplots(1, 2, figsize=(11, 4.2))
    for (name, result), colour in zip(results.items(), ["tab:blue", "tab:orange"]):
        rows = result["ef_sweep"]
        ef = [r["ef_search"] for r in rows]
        a.plot(ef, [r["ours_recall"] for r in rows], marker="o", color=colour, label=f"{name}: from scratch")
        a.plot(ef, [r["hnswlib_recall"] for r in rows], marker="x", linestyle="--", color=colour,
               label=f"{name}: hnswlib")
        b.plot(ef, [r["ours_distance_calls"] for r in rows], marker="o", color=colour, label=name)
    n = next(iter(results.values()))["setup"]["n"]
    a.set(xscale="log", xlabel="ef_search", ylabel=f"recall@{K}", title="Recall rises with ef_search", ylim=(0, 1.02))
    a.legend(fontsize=7)
    b.axhline(n, linestyle="--", color="grey")
    b.text(10, n * 0.9, "exact search compares all vectors", fontsize=8, va="top")
    b.set(xscale="log", yscale="log", xlabel="ef_search", ylabel="distance computations per query",
          title="Work per query (from scratch)")
    b.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(OUT / "hnsw-bench.png", dpi=150)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--quick", action="store_true")
    args = p.parse_args()
    OUT.mkdir(exist_ok=True)
    size = dict(n=2000, dim=64, n_queries=50, m_sweep_n=1000) if args.quick else \
        dict(n=10_000, dim=384, n_queries=200, m_sweep_n=3000)
    results = {}
    for name, make in DATASETS.items():
        print("==", name)
        results[name] = run(make, **size)
    (OUT / "hnsw-bench.json").write_text(json.dumps(results, indent=2))
    plot(results)
    print("wrote", OUT / "hnsw-bench.json")
