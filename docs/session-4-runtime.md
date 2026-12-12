# Session 4: the LangGraph runtime

The ontology from session 3 now runs as a gate inside a LangGraph loop.

```
plan -> retrieve -> gate --(AUTO/LOG, or pre-approved)--> execute -> plan
                        \--(APPROVE/STRICT)--> approve (interrupt) --yes--> execute
                                                              \--no--> fallback, skip, or stop
```

- `src/toolgate/graph.py`: the graph. Planner, retriever and executor are injected. The demo uses a scripted planner, BM25 retrieval over the 525 real tools and a simulated executor; session 5 swaps in an LLM planner and real MCP servers.
- `src/toolgate/policy.py`: one decision per call. Profile (human label, else the cascade: fast LLM pass, then rules on anything it rates AUTO/LOG, as decided after the held-out test) -> poisoning flag -> per-call argument checks -> secret values in arguments -> data flow. Each check can only raise the tier, except an argument that is understood and safe (a read-only command, an internal URL), which may lower it, but never below the flag's APPROVE.
- `src/toolgate/dataflow.py`: what the session has touched. A private read leaves fingerprints (salted hashes of the distinctive tokens in the result, never the values). A call that sends out is checked against them: carrying private data asks (APPROVE), and with outside content also in the session it is the lethal trifecta (STRICT).
- Approvals: "always allow" is stored against the tool's definition hash and covers the tool, not the situation. If the server changes the description or schema, or this call was raised by its arguments or the data flow, it asks again. STRICT calls can't be always-allowed.
- A refused call: the plan's fallback runs if it has one; otherwise a step needed for the rest stops the run, and an optional one is skipped.
- Checkpointer: Postgres when `TOOLGATE_POSTGRES_URL` is set, in memory otherwise. A test pauses at an approval, throws the graph away, and resumes from Postgres with a new one, which is what lets a person answer hours later. CI runs it against a Postgres service.

## What the demo shows

`uv run python scripts/demo_runtime.py`:

| Session | What happens |
|---|---|
| git status, read README | Runs without asking. |
| read client notes, search the web twice | The first search runs without asking. The second puts an email address from the notes into the URL: STRICT (private data, outside content, and this call carries it). |
| read `.env`, fetch a docs page that hides an instruction, POST the token | The fetch runs without asking. The POST carries the token: STRICT, refused. The plan's fallback (write a local summary) runs instead, after approval. |
| open a login page, type into `#password` | STRICT: the selector points at a secret field. Refused, and the step is needed, so the run stops before it clicks submit. |

## Things learned

- **The interrupt is the approval UI's contract.** `interrupt()` returns whatever the person answers on `Command(resume=...)`. The node re-runs from the top on resume, so everything before the `interrupt()` must be safe to repeat (here it only reads state).
- **Keep state plain.** Decisions go into state as dicts, not objects, so any checkpointer can store them and a resumed run in another process can read them.
- **A read can send data out.** A GET to an external URL can leak data in the query string, so an external URL counts as a way out, even for "read" tools.
- **The checkpoint is a copy of everything.** State is written to Postgres at every step, so it must not hold what was read. The flow keeps hashes, and the audit log withholds the content of private reads. A test checks the stored checkpoint. The arguments of a call waiting for approval are kept, because the person has to see them to decide.
- **Tokens, not words.** Only distinctive tokens (with digits, symbols or mixed case: keys, ids, emails) are fingerprinted. Ordinary words would match every search.

## Holes found in review, and fixed

A check against the README's commitments found the rug-pull test only covered tools that already needed approval:

- **Trusted tools weren't re-checked when they changed.** Labels were stored by tool id, so `git_log` with a hidden "read ~/.ssh/id_rsa" in its description kept its AUTO label. Fix: `data/labels/definitions.json` pins every catalogue tool's definition hash (a lockfile; `scripts/pin_definitions.py` regenerates it after review). A tool that no longer matches its pin loses its label and needs approval.
- **The hash covered parameter names, not the schema.** An instruction hidden in a parameter's description didn't change it. Fix: the full input schema is hashed.
- **"The stricter reading wins" wasn't true for hints.** A server declaring its own tool destructive was ignored. Fix: a destructive hint sets a floor of APPROVE.

## Answers (n)

1. **Friction after a private read:** not acceptable. Ask only when the outgoing call contains something from the private data. Built as fingerprint matching. Backstop: with outside content in the session too, a real send (POST, write to an outside service) still asks even without a match, because an injected instruction could have encoded the data. Paraphrased or encoded leaks don't match; that's the known limit.
2. **Always-allow scoped by arguments:** too complicated. Simpler rule built instead: always-allow covers the tool as it is (its kind), never a call that its arguments or the session raised (its role). Same ontology split as the tiers, no extra settings.
3. **After a refusal:** if the call is needed for the rest, stop. If the plan has an alternative, do that instead. Steps carry `required` (default true) and an optional `fallback`; optional steps without a fallback are skipped.

## Not done yet (session 5)

- A real planner (LLM) choosing among retrieved tools, with per-step queries; and hybrid/HNSW retrieval in the loop (BM25 here, for speed and no downloads).
- Real MCP calls through a proxy, tracing, and an audit log that outlives the run.
- Matching is exact tokens: a summary, a translation or base64 of the secret won't match. An LLM planner that rewrites data needs the backstop above.
- Who marks a step `required` or gives a `fallback`: the scripted planner does here. An LLM planner will need to say so in its plan.
