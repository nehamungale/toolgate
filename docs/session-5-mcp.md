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
- `scripts/ci_gates.py`: CI fails if the gate gets less safe. Held-out risky tools that would run without asking must not exceed the baseline (3 of 5, judged on the tool alone); every one of 525 catalogue tools must need a person after a rug pull (525/525).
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

## Limits

- The Docker image wasn't built here (no Docker in this environment). The proxy was run end to end over stdio.
- The LLM planner has been tested with a fake model only; a run with qwen3:14b on n's Mac is the next check.
- Tracing emits spans only when OpenTelemetry is installed and configured; no exporter was tested.
- The demo servers are ours. The proxy works with any stdio server, but no third-party server was run here.

## Questions for n

1. A new tool from a server asks on first use. Should it instead be blocked until someone runs the pin step?
2. A client that can't ask a person gets a refusal. Should there be a setting for unattended runs, for example allow APPROVE in a sandbox but never STRICT?
3. For interviews, which demo: the proxy inside Claude Code, or `demo_live.py` in a terminal?
