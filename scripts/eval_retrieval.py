"""Retrieval eval on LiveMCPBench: which method finds the tools each task needs?

    uv run python scripts/eval_retrieval.py

Two ways of querying:
  task:  the whole task text is one query; take the top k tools.
  steps: each annotated step is its own query; take the top 3 per step and
         pool them. This is closer to how an agent searches (one need at a
         time), but uses the annotators' steps, so it is an upper bound on
         what an agent writing its own step queries would get.

A gold tool counts as found if any retrieved tool has its name (13 names
appear on more than one server). Gold names that are not in the catalogue
(5 of 256) are left out of the denominator.

Writes docs/retrieval-eval.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from toolgate.catalog import load_tasks, load_tools
from toolgate.retrieval import BM25Retriever, DenseRetriever, Embedder, HybridRetriever, tool_text

OUT = Path(__file__).resolve().parent.parent / "docs" / "retrieval-eval.json"
KS = [5, 10, 20]
STEP_K = 3


def score(found_names: set[str], gold: set[str]) -> tuple[float, bool]:
    hit = len(found_names & gold)
    return hit / len(gold), hit == len(gold)


def main() -> None:
    tools = load_tools()
    names = [t.name for t in tools]
    catalogue = set(names)
    tasks = [t for t in load_tasks() if t.gold_tools & catalogue]
    print(f"{len(tools)} tools, {len(tasks)} tasks")

    embedder = Embedder()
    vectors = embedder.docs([tool_text(t) for t in tools])
    bm25 = BM25Retriever(tools)
    dense = DenseRetriever(tools, embedder, vectors=vectors)
    methods = {"bm25": bm25, "dense": dense, "hybrid": HybridRetriever(bm25, dense)}

    q_vec = embedder.query  # cached inside Embedder

    results: dict = {"setup": {"tools": len(tools), "tasks": len(tasks), "embed_model": "BAAI/bge-small-en-v1.5",
                               "step_k": STEP_K}, "task_query": {}, "step_queries": {}}
    for name, method in methods.items():
        row = {}
        for k in KS:
            recalls, completes = zip(*(score({names[i] for i in method.search(t.question, k)},
                                             set(t.gold_tools & catalogue)) for t in tasks))
            row[f"recall@{k}"] = float(np.mean(recalls))
            row[f"complete@{k}"] = float(np.mean(completes))
        results["task_query"][name] = row

        recalls, completes, pools = [], [], []
        for t in tasks:
            pool = {i for step in t.steps for i in method.search(step, STEP_K)}
            r, c = score({names[i] for i in pool}, set(t.gold_tools & catalogue))
            recalls.append(r), completes.append(c), pools.append(len(pool))
        results["step_queries"][name] = {"recall": float(np.mean(recalls)), "complete": float(np.mean(completes)),
                                         "mean_tools_returned": float(np.mean(pools))}
        print(name, results["task_query"][name], results["step_queries"][name])

    # Q2 from session 1: how wide must our HNSW search be to match exact search on real tool embeddings?
    queries = [q_vec(t.question) for t in tasks] + [q_vec(s) for t in tasks for s in t.steps]
    exact = [set(np.argsort(-(vectors @ q))[:10].tolist()) for q in queries]
    sweep = []
    for ef in [10, 20, 40, 80]:
        h = DenseRetriever(tools, embedder, use_hnsw=True, ef_search=ef, vectors=vectors)
        h.hnsw.distance_calls = 0
        agree = np.mean([len(set(h.search_vector(q, 10)) & e) / 10 for q, e in zip(queries, exact)])
        sweep.append({"ef_search": ef, "recall@10_vs_exact": float(agree),
                      "distance_calls_per_query": h.hnsw.distance_calls / len(queries)})
        print(sweep[-1])
    results["hnsw_vs_exact"] = {"queries": len(queries), "M": 16, "sweep": sweep}

    OUT.write_text(json.dumps(results, indent=2))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
