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

## Ontological commitments

What the risk model takes to be true, stated so it can be argued with:

- **Risk belongs to `server/tool`, not to a tool name.** Two `read_file` tools
  on different servers are different things.
- **Door, reach and data are independent axes.** Whether a call can be walked
  back, who it reaches and what data it touches vary separately; the tier
  combines them.
- **A tool is a kind; only some tools can play roles.** Every `server/tool`
  has fixed facts, the way a person is always a person. Some tools can also
  play a role in a particular call, the way a person is a student only while
  enrolled: a source of private data, a source of outside content, the way
  out for private data, or a call whose URL, path or command makes it riskier. Being able to play a role
  is itself a fixed fact (the tool takes a URL, or reaches outside); playing
  it depends on the call and the session. Only tools that can play a role are
  checked per call: 130 of 525 in the catalogue (`policy.can_play_role`,
  counted in the tests). The other 395 keep their
  fixed tier. (One check runs on every call anyway: a password or key in the
  arguments.)
- **Declared hints are claims to verify, not facts.** MCP annotations come from
  the server; the gate checks them against its own profile and the stricter
  reading wins.
- **An approval is for one definition of a tool.** It is keyed to a hash of
  the tool's server, name, description, input schema and annotations. If any
  of those change, the approval is void. STRICT calls are never pre-approved.

## Status

Built in short sessions. Each one ends with working code, a short note in
`docs/`, and the choices made in [DECISIONS.md](DECISIONS.md).

| Session | What | Status |
|---|---|---|
| 1 | HNSW from scratch, benchmarked against exact search and hnswlib | done ([notes](docs/session-1-hnsw.md)) |
| 2 | Tool catalogue, hybrid retrieval, retrieval eval on LiveMCPBench | done ([notes](docs/session-2-retrieval.md)) |
| 3 | Risk ontology, classifier, hint-mismatch and poisoning checks | done ([notes](docs/session-3-ontology.md)) |
| 4 | LangGraph runtime: policy gate, approval interrupts, data-flow tracking, Postgres checkpointer | done ([notes](docs/session-4-runtime.md)) |
| 5 | MCP proxy, tracing, audit log, Docker, CI eval gates, demo | next |

## Setup

    uv sync
    uv run pytest
    uv run python scripts/bench_hnsw.py       # about 3 minutes
    uv run python scripts/eval_retrieval.py   # about 2 minutes; downloads a 67 MB model once
    uv run python scripts/eval_risk.py        # seconds; --llm --provider ollama for qwen3, --heldout for unseen tools
    uv run python scripts/demo_runtime.py     # the gate on three scripted sessions; --interactive to answer yourself

Postgres for the checkpointer (optional; in memory otherwise):

    uv sync --all-extras && docker compose up -d
    export TOOLGATE_POSTGRES_URL=postgresql://postgres:toolgate-local@localhost:5432/toolgate
