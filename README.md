# toolgate

Retrieval decides what an agent *could* do. Toolgate decides what it *may* do.

Agents now connect to hundreds of tools through MCP. Finding the right tool is
mostly solved. Deciding which retrieved tools are safe to run without a person
watching is not: the risk hints MCP servers declare about their own tools
(`readOnlyHint`, `destructiveHint`) are, per the spec, untrusted.

Toolgate retrieves tools with hybrid search (HNSW + BM25), classifies every
tool against a small risk ontology (one-way or two-way door, who it reaches,
what data it touches), and routes each call through a LangGraph graph: two-way
doors run, one-way doors stop for a person.

## Status

Built in short sessions. Each one ends with working code, a short note in
`docs/`, and the choices made in [DECISIONS.md](DECISIONS.md).

| Session | What | Status |
|---|---|---|
| 1 | HNSW from scratch, benchmarked against exact search and hnswlib | done ([notes](docs/session-1-hnsw.md)) |
| 2 | Tool catalogue, hybrid retrieval, retrieval eval on LiveMCPBench | done ([notes](docs/session-2-retrieval.md)) |
| 3 | Risk ontology, classifier, hint-mismatch and poisoning checks | next |
| 4 | LangGraph runtime: policy gate, approval interrupts, Postgres checkpointer | |
| 5 | MCP proxy, tracing, audit log, Docker, CI eval gates, demo | |

## Setup

    uv sync
    uv run pytest
    uv run python scripts/bench_hnsw.py       # about 3 minutes
    uv run python scripts/eval_retrieval.py   # about 2 minutes; downloads a 67 MB model once
