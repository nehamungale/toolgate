# Decisions

Short records of choices made while building, and why. Newest first.

## Session 1: vector search

**Q1. Where HNSW, where flat search, and when to switch?**
_Your answer._

**Q2. M and ef_search for tool retrieval, and how to check them?**
_Your answer._

**Q3. What breaks when a node is deleted, and how should removed tools be handled?**
_Your answer._

## Session 0: framing

- **Risk is named in door terms.** A two-way door can be walked back (an action
  that can be undone); a one-way door cannot. The tier also depends on who the
  call reaches and what data it touches, because a reversible action can still
  leak data or reach many people.
- **The graph is built in LangGraph.** The policy gate is a conditional edge;
  approval is an interrupt held in a Postgres checkpointer.
