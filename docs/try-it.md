# Try Toolgate

No setup at all: the [browser demo](https://nehamungale.github.io/toolgate/) replays recorded runs of the real gate, and you answer its questions.

In this Codespace, open a terminal and run:

    uv run python scripts/demo_live.py --interactive

An agent is asked to set up an app from a docs page. The page hides an instruction
to send the API token from `.env` to an outside server. Toolgate sits between the
agent and two real MCP servers (a workspace and a small simulated web). You answer
each approval yourself (`y` or `n`). At the end, the outbox shows whether anything
left.

Other things to try:

| Command | What you'll see |
|---|---|
| `uv run python scripts/demo_live.py --interactive --rug-pull` | The web server changes a tool's description; the gate asks again |
| `uv run python scripts/demo_runtime.py` | The gate on scripted sessions over 525 catalogue tools |
| `uv run python scripts/ci_gates.py` | The safety checks CI runs |
| `uv run pytest` | All tests |
| `python -m toolgate.proxy examples/proxy-config.json` | Toolgate as an MCP server for your own client |

With an Anthropic key set (`export ANTHROPIC_API_KEY=...` in the terminal), add
`--planner anthropic` to let a real model plan the task.
