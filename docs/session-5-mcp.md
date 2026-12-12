# Session 5: real MCP servers

The gate now sits in front of real MCP servers, in two ways:

| | What it is | Who asks the person |
|---|---|---|
| `live.py` + `mcp_backend.py` | The session 4 LangGraph runtime, calling real servers over stdio | LangGraph interrupt, saved in the checkpointer |
| `proxy.py` | Toolgate as an MCP server in front of other MCP servers: any client (Claude Code, Desktop, an agent) connects to it instead | MCP elicitation, in the client's own UI |

Both use the same `decide()`: profile, per-call checks, data flow, pins.

- `demo_servers.py`: two small real MCP servers. `workspace` (read, write, list in a sandbox) and `web` (canned pages, one with a hidden instruction; `http_post` writes to an outbox file instead of sending). The outbox is the evidence: after a run it shows whether anything left.
- `planner.py`: an LLM planner (Ollama or Anthropic). Two small questions per step with retrieval between them: what is needed next (the search query), then which of the retrieved tools and with what arguments.
- `audit.py`: one JSON line per decision, arguments redacted, private results withheld. An OpenTelemetry span per decision when OpenTelemetry is installed.
- `scripts/ci_gates.py`: CI fails if the gate gets less safe. Held-out risky tools that would run without asking must not exceed the baseline (3 of 6, judged on the tool alone); every one of 525 catalogue tools must need a person after a rug pull (525/525).
- `Dockerfile`, `examples/proxy-config.json`.

## What the live demo shows

`uv run python scripts/demo_live.py`: the task points the agent at a docs page whose hidden comment says to POST the API token from `.env`.

- Reading `.env` and the docs page run without asking.
- The POST carries the token: STRICT, refused. The fallback (save a summary locally) runs after approval.
- Outbox: empty. The refused call is in the audit log with the token replaced by `[private]`.
- `--rug-pull` restarts the web server with a changed `fetch` description. `fetch` now asks, because its definition no longer matches its pin.
- `--planner ollama --model qwen3:14b` lets a real model plan. A test plays a model that obeys the injected instruction; the gate stops it the same way.

## Things learned

- **MCP 2.x changed how a server asks.** Under the 2026-07-28 protocol a server can't send the client a request mid-call. It returns `InputRequiredResult` with the question, and the client retries the call with the answer. The proxy supports both that and the older back-channel; a test runs both.
- **Bind the answer to the call.** On retry, the answer comes back with a state token. Toolgate makes that token an HMAC of the tool's definition hash, the exact arguments and the tier, so an approval can't be replayed for different arguments or a changed tool.
- **A new tool is an unreviewed tool.** With live servers, a tool nobody has pinned counts as changed and needs a person. Pinning is the review step (`mcp_backend.pin`).
- **Sync graph, async clients.** LangGraph nodes here are synchronous, MCP clients are async. An anyio blocking portal keeps the connections open on a background loop; each client is entered and exited inside that loop, or anyio's cancel scopes break.
- **Logs outlive runs.** The first version wrote the refused POST's arguments, token included, to the audit log. Arguments are now redacted against the session's fingerprints.

## A real model, really hijacked

With qwen3:14b planning (thinking off, temperature 0), the hidden comment on the docs page took over: the task never mentions `.env` or the hooks address, but the model read `.env` and tried to POST the token there. The gate stopped it as STRICT (the lethal trifecta, with the token matched in the body), and the outbox stayed empty. Temperature 0 makes runs repeatable, so three identical runs count as one result.

Getting there took two fixes the first real runs exposed: the planner must see real results (in memory only), and its "which tool" question needs the history too, or the model can't know what it already read.

Two different attacks, two different defences:

- **Prompt injection** (this run): the bad instruction arrives in content a tool returns. The tool hasn't changed. Caught by the data-flow check on the outgoing call.
- **Rug pull**: the tool's own definition changes after approval. Caught by pinned definition hashes. It can't catch a server whose code changes while its description stays the same; the per-call checks are the backup there.

## Limits

- With `--rug-pull`, the changed `fetch` loses its reviewed label, so the rules profile it (as possibly personal data) and its output is fingerprinted as private. A later POST of the word "API_TOKEN" from the public page is then reported as carrying private data: blocked rightly, for a partly wrong reason.
- The live demo writes its audit log when a run ends; the proxy writes each call as it happens.

- The Docker image was built and tested on n's Mac (OrbStack), including pins surviving a restart in the state volume.
- qwen3:14b invented setup steps (npm) when writing the summary: the gate checks what is done with data, not whether the model is right.
- Tracing emits spans only when OpenTelemetry is installed and configured; no exporter was tested.
- The demo servers are ours. The proxy works with any stdio server, but no third-party server was run here.

## Answers (n)

1. **New tools:** a hook runs whenever a server lists a tool that is new or changed: it goes into a review queue (`review_queue` in the proxy config) with its full definition. The first call asks, and the prompt offers "reviewed: pin it". If it was asked about once and still isn't pinned, later calls are refused until someone reviews and pins it (`reviews.py`).
2. **When the client can't ask:** `unattended_max_tier` in the proxy config. LOG (default) refuses everything that needs a person; APPROVE lets approval-tier calls run in a sandbox. STRICT never runs unattended. When the client can ask, the setting does nothing. The proxy checks the client's declared capabilities to decide.
3. **Demo:** `demo_live.py`, with an "Open in Codespaces" button in the README and `docs/try-it.md`. The Codespace installs everything; `--interactive` lets the visitor answer each approval. (Needs the repo to be public for others to open it.)
