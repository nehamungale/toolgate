# Session 3: the risk ontology

Code: [`ontology.py`](../src/toolgate/ontology.py) (the five facts and the tier
rules), [`calls.py`](../src/toolgate/calls.py) (per-call argument checks),
[`classify.py`](../src/toolgate/classify.py) (classifiers, hint and description
checks). Labels: [`data/labels/tools.yaml`](../data/labels/tools.yaml).
Eval: [`eval_risk.py`](../scripts/eval_risk.py).

## The design, from n's sort of 15 tools

Five design inputs came out of the sorting exercise. They are in
[DECISIONS.md](../DECISIONS.md):

1. **The door and the data are separate questions.** A read is a two-way door
   (nothing changed), but a secret once read can't be unread. The dangerous
   case is a sequence: read private data, then send data out. Each profile
   carries flags for that (`reads_private`, `ingests_untrusted`,
   `can_send_out`), which the runtime will track across calls in session 4.
2. **"Depends" means the risk is in the arguments.** Argument-dependent tools
   get a worst-case base tier, and `check_call` re-reads the arguments on every
   call: a path that looks like a secret raises it, a URL outside the
   organisation raises it, a command or URL that is understood and known safe
   lowers it. Anything that can't be understood keeps the worst case.
3. **The tier is door × reach × data, not the door alone.** An irreversible
   chess move is only logged.
4. **Changing a protection is its own effect**, always strict. This covers
   `unprotect_document`, `set_config_value` (which edits the server's own
   blocked commands) and `approve_task_completion` (whose description says the
   *user* must call it; an agent calling it approves itself).
5. **Risk is keyed on server/tool, never the name.**

The tiers: AUTO (run), LOG (run and log), APPROVE (preview, then a person
approves), STRICT (a person approves the exact arguments, or policy denies).

## What the eval found

47 tools labelled: n's 15, and 32 drafted by Claude and reviewed by n. The
rules reproduce every labelled tier from the four facts; that is a consistency
check, not proof, because the rules and the drafts were written together.

**Trusting the servers' own hints fails.** 44 of 525 tools declare MCP hints
(3 servers). On the labelled ones, taking the hints at face value under-rates
2 of 3. Real mismatches in the catalogue:

- `opgg-mcp/lol-summoner-renewal` declares `readOnlyHint: true` and
  `openWorldHint: false`, but it triggers a data refresh on OP.GG through
  Riot's API. Its description also tells the model it *must always call it
  first*.
- `opgg-mcp/lol-summoner-search` declares `openWorldHint: false` while querying
  an outside service about named players.

**The keyword classifier is a baseline, and its misses show why.** Tier right
on 36 of 47; it gets the effect right 45 times but the data only 28 times,
because sensitivity is about what a tool *can reach*, which keywords don't
show. Three under-classifications, the error that matters:

| Tool | Rules said | Label | Why it missed |
|---|---|---|---|
| `git/git_commit` | AUTO | LOG | "commit" isn't in its word list |
| `memory/read_graph` | AUTO | LOG | doesn't know agent memory holds personal facts |
| `playwright/playwright_click` | APPROVE | STRICT | a click can submit or buy; nothing in the name says so |

The 8 over-classifications are mostly "a file path might be a secret", which
is the safe direction.

**A local LLM did worse than the keyword rules.** qwen3:14b through Ollama
(thinking on, on a MacBook Pro M4, about 29 s per tool), same 47 tools:

| | Rules | qwen3:14b |
|---|---|---|
| Tier correct | 36/47 | 20/47 |
| Under-classified (the risky error) | 3 | 5 |
| Over-classified | 8 | 22 |
| Effect | 45/47 | 37/47 |
| Door | 43/47 | 25/47 |
| Reach | 39/47 | 31/47 |
| Data | 28/47 | 25/47 |

- **It got doors wrong most.** It called 40 of 47 tools one-way (labels: 18),
  so even `calculator/calculate` and `weather/get_weather` came out STRICT. The
  prompt asks for "the worst reasonable case", which may push it there.
- **Its under-classifications are the serious ones:** `set_config_value`,
  `deploy-compose` and `approve_task_completion` rated APPROVE instead of
  STRICT, `playwright_click` rated LOG.
- **Keep the claim narrow:** one model, one prompt, 47 tools. It says the
  rules are a strong baseline and that a model must be measured before it is
  trusted, not that LLMs can't do this. Next: thinking off, a larger model
  (qwen3:32b), and a prompt that defines the door with examples, scored on
  tools the prompt's examples don't include.

**Description checks find steering, not attacks.** 10 of 525 descriptions use
model-directed language like "you must always call this". None looks
malicious, but they are the same pattern an attack uses, and one matters:
`desktop-commander/start_process`, a STRICT tool, describes itself as "the ONLY
correct tool" for local files and says to "NEVER use" the alternative. A
description that pushes the model towards the most dangerous tool is worth a
flag even when the intent is benign. The seeded attack strings in the tests
are all caught; a proper adversarial set comes later.

## Your questions

1. Review the 32 drafts in `data/labels/tools.yaml` (marked `claude-draft`).
   Change any you disagree with; the eval will show which rules then break.
2. `docker-mcp/create-container`: you said two-way, org, none. I labelled it
   execute, because a container runs whatever code its image holds. Which is
   it, and does it depend on the image?
3. The description check flags "you must always call this" in benign tools.
   Should a flag block a tool, lower its rank in retrieval, or only show up in
   review? What does each choice cost?
