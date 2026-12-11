# Toolgate decisions

Short records of choices made while building, and why. Newest first.

## Session 2: tool retrieval

**Q1. What if the agent writes bad step queries, and how to measure it?**
_Your answer._

**Q2. Which k when retrieved tools go into the prompt?**
_Your answer._

**Q3. Why do duplicate tool names matter for a risk gate?**
_Your answer._

## Session 1: vector search

**Q1. Where HNSW, where flat search, and when to switch?**
With ~500 tools a flat search is enough. The part that grows is the approval
memory (every reviewed call). Brute-force cost grows linearly: ~0.2 ms per
query at 10k vectors, so roughly 20 ms at 1M. Stay flat until about 100k
vectors or until it breaks the latency budget, then add pgvector's HNSW index.
It is one CREATE INDEX, so the decision is cheap to defer.

**Q2. M and ef_search for tool retrieval, and how to check them?**
Start at the defaults (M=16, ef_search=40 in pgvector); M has diminishing
returns. Then measure on the real tool embeddings: recall@10 against exact
search, and pick the smallest ef_search that reaches 0.99. Measured in session
2: ef_search=20 gives 0.990 and 40 gives 0.999, so 40.

**Q3. What breaks when a node is deleted?**
Other nodes link to it. If it was a bridge between clusters, part of the graph
can become unreachable; if it was the entry point, search has nowhere to start.
So real indexes mark nodes deleted (still walked through, never returned) and
repair or rebuild later. For Toolgate: mark removed tools deleted and rebuild
nightly; at 500 tools a rebuild takes seconds.

Note on "hard data": real embeddings vary along few directions, so the nearest
neighbour is clearly nearer than the rest. Full-rank noise makes all points
about equally far apart, so greedy search needs a much wider ef.

## Session 0: framing

- Risk is named in door terms: a two-way door can be walked back, a one-way
  door cannot. The tier also depends on who the call reaches and what data it
  touches, because a reversible action can still leak data or reach many people.
- The graph is built in LangGraph. The policy gate is a conditional edge;
  approval is an interrupt held in a Postgres checkpointer.
