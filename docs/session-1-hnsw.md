# Session 1: HNSW from scratch

Code: [`src/toolgate/hnsw.py`](../src/toolgate/hnsw.py) (about 200 lines). Tests:
[`tests/test_hnsw.py`](../tests/test_hnsw.py). Benchmark:
[`scripts/bench_hnsw.py`](../scripts/bench_hnsw.py).

## The five things to know

1. **Greedy search on a graph.** Each vector links to a few close neighbours.
   To search, start at some node and keep moving to whichever neighbour is
   closer to the query. Stop when none is. (`_search_layer`)
2. **Layers, like a skip list.** Greedy search on one big graph takes many tiny
   steps. So each node is also placed on higher, sparser layers with a
   probability that halves (roughly) each level. Search starts at the top for
   big jumps and drops down a layer at a time. (`_random_level`, `query`)
3. **`ef` is the width of the search.** Instead of following one path, keep the
   best `ef` candidates seen so far. Wider = higher recall, more work.
   `ef_construction` is that width while building; `ef_search` while querying,
   and it is the dial you tune after the index exists.
4. **`M` is links per node.** More links = better recall, more memory, slower
   build. Layer 0 keeps `2*M`.
5. **The neighbour heuristic is what makes it work.** Keeping just the M
   closest nodes makes a tight cluster link only to itself, and search gets
   stuck there. The paper keeps a candidate only if it is closer to the new
   node than to any neighbour already kept, so links point in different
   directions. (`_select_neighbours`)

## What the benchmark found

10,000 vectors, 384 dimensions (the size of a small sentence-embedding model),
200 queries, M=16, ef_construction=200. Full numbers in
[`hnsw-bench.json`](hnsw-bench.json).

![recall and work per query](hnsw-bench.png)

- **It matches hnswlib.** Recall curves for the from-scratch version and
  hnswlib track each other on both datasets, so the implementation is right.
  hnswlib is about 10x faster per query because it is C++, not because it
  searches differently.
- **The data decides how hard search is, not the dimension count.** Both
  datasets have 384 dimensions. When the points vary along only 16 directions
  (like real embeddings), recall@10 is 0.99 at `ef_search=10`. When they are
  full-rank noise, recall@10 needs `ef_search=320` to reach 0.95. This is the
  "intrinsic dimension" effect.
- **Work per query is a few hundred distance computations instead of 10,000.**
  That is the whole point of the index.
- **But at this size, brute force is fast anyway.** One batched NumPy matrix
  multiply searched all 10,000 vectors in about 0.2 ms per query. HNSW earns
  its place at millions of vectors, or when the data keeps growing. For 527
  tools a flat search is fine, and the README will say so.
- **M has diminishing returns.** On the embedding-like data, M=8 already gives
  recall 1.0 at `ef_search=40`; M=32 nearly doubles build time for nothing.
  On the hard data M matters a lot (0.35 at M=4 to 0.89 at M=32).

## Your questions

Answer these in a few lines in [DECISIONS.md](../DECISIONS.md). They are what
an interviewer would ask.

1. Toolgate will have about 500 tools, and an approval memory that grows by
   every reviewed call. Where would you use HNSW, where a flat search, and at
   what size would you switch?
2. Which `M` and `ef_search` would you pick for tool retrieval, and what would
   you measure on real tool embeddings to check?
3. What breaks if you delete a node from an HNSW graph? (Hint: look at who
   links to it.) This matters because tools get removed from MCP servers.
