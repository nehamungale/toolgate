# toolgate

**Toolgate stands between an AI agent and its tools, and stops any call that can't be taken back until a person says yes.**

[![Demo: the gate stops an agent from sending an API token](site/demo.gif)](https://nehamungale.github.io/toolgate/)

*A hidden instruction on a docs page tricked a real model (qwen3:14b) into reading `.env` and posting the API token.
Toolgate stopped the post. The steps are from that run, replayed against the real gate and MCP servers; the web
pages, token and sending are simulated.*

**[Try it in your browser](https://nehamungale.github.io/toolgate/)**: nothing to install, you answer the gate's questions.
To run the real thing: [![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/nehamungale/toolgate?quickstart=1) ([what to run](docs/try-it.md)).

**Tested on 20 tools it had never seen:** keyword rules alone would let 4 of the 6 risky tools run without asking.
Adding a fast local model as a first pass cuts that to 1, at a cost: it also asks about 7 of the 14 safe ones.
Twenty tools is a small test. A blind labeller wrote the labels; a person then reviewed all 20 and changed 4,
after the first results were known (on the original labels: 4 of 5, then 1, and 8 of 15). [Full results](docs/session-3-ontology.md#held-out-test-20-unseen-tools-blind-labels).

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
| 5 | Real MCP servers, MCP proxy with elicitation, LLM planner, audit log, Docker, CI eval gates | done ([notes](docs/session-5-mcp.md)) |

## Setup

    uv sync
    uv run pytest
    uv run python scripts/bench_hnsw.py       # about 3 minutes
    uv run python scripts/eval_retrieval.py   # about 2 minutes; downloads a 67 MB model once
    uv run python scripts/eval_risk.py        # seconds; --llm --provider ollama for qwen3, --heldout for unseen tools
    uv run python scripts/demo_runtime.py     # the gate on scripted sessions over catalogue tools
    uv run python scripts/demo_live.py        # the gate in front of two real MCP servers; --planner ollama, --rug-pull
    uv run python scripts/ci_gates.py         # the eval gates CI runs

## Use it as an MCP proxy

Point any MCP client at Toolgate instead of the servers it would use. Toolgate
lists their tools as `server__tool`, runs every call through the gate, and asks
the person through the client's own UI (MCP elicitation) when a call needs it.
A client that can't ask gets a refusal, never a silent run.

    python -m toolgate.proxy examples/proxy-config.json
    docker build -t toolgate . && docker run -i --rm -v toolgate-state:/app/state toolgate

The config names the downstream servers, the reviewed labels, the pinned tool
definitions and the audit log. A tool that is new or whose definition changed
since it was pinned needs a person until it is reviewed and pinned again.

Postgres for the checkpointer (optional; in memory otherwise):

    uv sync --all-extras && docker compose up -d
    export TOOLGATE_POSTGRES_URL=postgresql://postgres:toolgate-local@localhost:5432/toolgate
