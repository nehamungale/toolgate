# Session 4: the LangGraph runtime

The ontology from session 3 now runs as a gate inside a LangGraph loop.

```
plan -> retrieve -> gate --(AUTO/LOG, or pre-approved)--> execute -> plan
                        \--(APPROVE/STRICT)--> approve (interrupt) --yes--> execute
                                                              \--no--> plan
```

- `src/toolgate/graph.py`: the graph. Planner, retriever and executor are injected. The demo uses a scripted planner, BM25 retrieval over the 525 real tools and a simulated executor; session 5 swaps in an LLM planner and real MCP servers.
- `src/toolgate/policy.py`: one decision per call. Profile (human label, else the cascade: fast LLM pass, then rules on anything it rates AUTO/LOG, as decided after the held-out test) -> poisoning flag -> per-call argument checks -> secret values in arguments -> data flow. Each check can only raise the tier, except an argument that is understood and safe (a read-only command, an internal URL), which may lower it, but never below the flag's APPROVE.
- `src/toolgate/dataflow.py`: what the session has touched. Private data plus outside content plus a call that sends out is the lethal trifecta: STRICT.
- Approvals: "always allow" is stored against the tool's definition hash. If the server changes the description or schema, the next call asks again. STRICT calls can't be always-allowed.
- Checkpointer: Postgres when `TOOLGATE_POSTGRES_URL` is set, in memory otherwise. A test pauses at an approval, throws the graph away, and resumes from Postgres with a new one, which is what lets a person answer hours later. CI runs it against a Postgres service.

## What the demo shows

`uv run python scripts/demo_runtime.py`:

| Session | What happens |
|---|---|
| git status, read README | Runs without asking. README is not a secret, so the session isn't marked private. |
| read `.env`, fetch a docs page, POST a summary | The fetch asks (APPROVE): after reading a secret, any external URL can carry it out. The POST is STRICT: lethal trifecta. Refused, so it never runs. |
| open a login page, type into `#password` | STRICT: the selector points at a secret field. This is the tool every classifier missed on the held-out set; a per-call check catches it whatever the tool's label says. |

## Things learned

- **The interrupt is the approval UI's contract.** `interrupt()` returns whatever the person answers on `Command(resume=...)`. The node re-runs from the top on resume, so everything before the `interrupt()` must be safe to repeat (here it only reads state).
- **Keep state plain.** Decisions go into state as dicts, not objects, so any checkpointer can store them and a resumed run in another process can read them.
- **A read can send data out.** A GET to an external URL after reading a secret can leak it in the query string. So the data-flow check treats an external URL as a way out, even for "read" tools.
- **Label for the worst case, track for the actual case.** `filesystem/read_file` is labelled `data: secret` because it could read `~/.ssh`. For the data flow, a path we can read and know isn't secret (README.md) only brings in internal data. Otherwise every file read would taint the session.

## Not done yet (session 5)

- A real planner (LLM) choosing among retrieved tools, with per-step queries; and hybrid/HNSW retrieval in the loop (BM25 here, for speed and no downloads).
- Real MCP calls through a proxy, tracing, and an audit log that outlives the run.
- Taint is per tool, not per value: it doesn't know whether the secret actually went into the outgoing call.

## Questions for n

1. After any private read, every external URL asks first. A common agent task is "read my notes, then search the web", which will now ask every time. Is that friction acceptable, or should we only ask when the URL contains something from the private data (more precise, needs value tracking)?
2. "Always allow" is per tool definition. Should it also be limited by arguments, such as "always allow fetch, but only for docs.example.com"?
3. After a STRICT call is refused, the agent carries on with the next step. Should a refused STRICT call stop the whole run instead?
