# Toolgate decisions

Short records of choices made while building, and why. Newest first.

## Session 5: real MCP servers

- **New or changed tools:** a review hook queues them; the first call asks and
  offers to pin; if still unpinned after one ask, calls are refused until reviewed.
- **Unattended runs:** `unattended_max_tier`, LOG by default, APPROVE for a
  sandbox, never STRICT. Ignored when the client can ask a person.
- **Try-it interface:** `demo_live.py` in a Codespace (button in the README),
  over a browser page, because it runs the real code and servers with no rewrite.

## Session 4: runtime

- **Q1, asking after a private read:** only when the outgoing call contains
  something from the private data (fingerprints of distinctive tokens, stored as
  hashes). Backstop: a real send after private data and outside content still asks.
- **Kind vs role, stated precisely (n):** a tool is a kind; only some tools can
  play a role in a call (argument-dependent, a source of outside content, a way
  out for private data). Roles are optional, as not every person is a student:
  130 of 525 tools can play one, the other 395 keep a fixed tier. The tiers
  themselves are ratings, not types.
- **Q2, always-allow by arguments:** too complicated. Always-allow covers the tool
  as it is, never a call raised by its arguments or the data flow.
- **Q3, after a refusal:** stop if the step is needed for the rest; run the plan's
  alternative if it has one; skip an optional step.

## Session 4 plan: tool identity over time

- **Approvals are keyed to a hash of the tool's definition**: server/tool +
  description + input schema + annotations. A changed definition voids the
  approval and needs re-approval. This handles "rug pull" changes, where a
  server swaps a tool's behaviour after it was approved.
- **README states the ontological commitments** (server/tool identity,
  independent axes, kind vs role, hints as claims).

## Session 3: risk ontology

**Classifier choice (revised after the held-out test).** Keep the ontology.
Neither the keyword rules nor qwen3:14b is good enough alone. Start with the
cascade (thinking off, then rules), plus checks on each call.
Why: on the 47 seen tools the rules scored 36/47 with nothing let through, but
on 20 unseen, blind-labelled tools they scored 5/20 and let 4 of 5 risky tools
run without asking. The cascade cut that to 1 with 8 needless asks. The tier
rules applied to the blind labeller's own facts matched its tiers on 15/20, so
the ontology carries over; the description-to-facts step is what overfit.
(Blind-label numbers. n later changed 4 of the 20 labels: 7/20, 4 of 6, 1 and 7,
16/20. The decision stands.)
First call: "Keyword rules stay the classifier" (36/47 vs qwen3 20/47 and 28/47).

**When is an edit a two-way door?** When the call itself carries the old text, so
it can be undone: `filesystem/edit_file` and `edit_block` are LOG, a line editor
that overwrites by number is APPROVE. Changing a file that looks like a secret
always needs a person, undoable or not.
So does changing a file that runs on its own later (`~/.zshrc` and other shell
startup files, login agents, git hooks): n chose this.

From sorting 15 real tools (labels in data/labels/tools.yaml, with first takes):

- **Door and data are separate.** A read is a two-way door, but a secret once
  read can't be unread. The danger is the sequence: read private data, then
  send data out (Simon Willison's "lethal trifecta"). The gate tracks this
  across calls.
- **"Depends" means the risk is in the arguments.** Base tier assumes the
  worst; each call's arguments are re-checked. Only an argument that is
  understood and known safe can lower it.
- **Tier is door x reach x data.** Chess: irreversible, harmless, only logged.
- **Changing a protection is its own effect**, always strict.
- **Risk is keyed on server/tool**, never on the name.

**Q1. Review the claude-draft labels.**
Reviewed; accepted as they are.

**Q2. Is create-container execute, or two-way/org/none?**
It depends on the image. Worst case it is execute (the image's code runs), so
the base tier is strict and `image` is an argument checked per call; a known,
trusted image could lower it later.

**Q3. Should a description flag block, down-rank, or only show in review?**
Block it from running without a person: a flagged tool needs approval, and the
flag is shown in the approval request, otherwise it looks like a normal tool.
It slows things down because a person is asked, and that is the point.
(`gate_tier` in classify.py.)

## Session 2: tool retrieval

**Q1. What if the agent writes bad step queries, and how to measure it?**
A bad query misses the tool even when the search method is right, so query
quality needs its own measurement against a golden set. LiveMCPBench gives one
(annotated steps and gold tools). Run the eval twice: with the annotators'
steps and with steps the agent writes itself. The gap is the loss from query
writing, separate from the loss from search.

**Q2. Which k when retrieved tools go into the prompt?**
A fixed k is wrong because tasks need different numbers of tools (3 to 6
here). Retrieving per step makes the total scale with the task: about 3 per
step, with a cap on the total (around 10 to 15 tools) because every tool
definition costs prompt tokens and too many choices lower accuracy.

**Q3. Why do duplicate tool names matter for a risk gate?**
The same name can carry different risk on different servers: `read_file` on a
server that can reach secrets or private data is riskier than one in a
sandbox. So risk is keyed on server/tool, never on the name alone. It is also
an attack: a malicious server can register a tool with a trusted tool's name
to intercept calls (tool shadowing).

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
