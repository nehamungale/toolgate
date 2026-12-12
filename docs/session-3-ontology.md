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

**A local LLM did worse than the keyword rules, with thinking on or off.**
qwen3:14b through Ollama on a MacBook Pro M4, same prompt, same 47 tools, one
run per setting:

| | Rules | Thinking on | Thinking off |
|---|---|---|---|
| Tier correct | 36/47 | 20/47 | 28/47 |
| Under-classified | 3 | 5 | 10 |
| Over-classified | 8 | 22 | 9 |
| **Would run without asking, but shouldn't** | **0** | **2** | **3** |
| Effect | 45/47 | 37/47 | 35/47 |
| Door | 43/47 | 25/47 | 31/47 |
| Reach | 39/47 | 31/47 | 42/47 |
| Data | 28/47 | 25/47 | 22/47 |
| Time per tool | none | ~29 s | ~2.4 s |

"Would run without asking" counts tools labelled APPROVE or STRICT that came
out AUTO or LOG: the errors a person never gets to catch.

- **Thinking made the model over-cautious; turning it off made it more
  accurate but looser.** With thinking on it called 40 of 47 tools one-way, so
  even the calculator came out STRICT. With it off, `write_file`,
  `write_note` and `create-container` would have run without asking.
- **For a safety gate, accuracy alone picks the wrong setting.** The number
  that matters is the last bold row, and only the rules get it to zero.
- **On seen tools the rules looked best** (superseded by the held-out test
  below: the decision is now the cascade, thinking off then rules, plus
  per-call checks; see DECISIONS.md).
- **A cascade fixes the safety gap but not the accuracy.** n's idea: run the
  fast pass, then re-check whatever it would let through. Without labels you
  can't tell which low ratings are wrong, so the second pass re-checks every
  AUTO or LOG rating: 22 of 47 tools. Computed from the cached runs:

| | Tier correct | Would run without asking | Would ask needlessly | Model time |
|---|---|---|---|---|
| Thinking off only | 28/47 | 3 | 7 | ~2 min |
| Thinking on only | 20/47 | 2 | 18 | ~23 min |
| Off, then thinking on for AUTO/LOG | 21/47 | 0 | 18 | ~12 min |
| Off, then rules for AUTO/LOG | 31/47 | 0 | 7 | ~2 min |
| Rules only | 36/47 | 0 | 0 | none |

  The thinking pass catches the 3 misses but raises safe tools like the weather
  lookup to approval. Too many needless prompts is a safety problem too: people
  start approving without reading. The structure is right; the better second
  checker here is the rules. (`eval_risk.py --cascade`.)
- **Keep the claim narrow:** one model, one prompt, 47 tools, one run each.
  And the rules may be flattered: they were written alongside these labels.
  The fair test is a held-out set of tools labelled before anyone looks at the
  rules' or the model's answers.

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

## Held-out test (20 unseen tools, blind labels)

The rules above were written after seeing the 47 labels, so they could be flattered. To check, 20 tools that were not among the 47 were labelled by a fresh Claude session that saw only `docs/heldout-brief.md` (descriptions and the ontology's terms, no rules, labels or predictions). These are a second labeller's answers; n reviewed and kept the 5 APPROVE/STRICT labels, the other 15 are unreviewed. Labels: `data/labels/heldout.yaml`. Run: `uv run python scripts/eval_risk.py --heldout`.

| | Tiers | Would run without asking | Asks needlessly |
|---|---|---|---|
| Rules (keyword classifier), 47 seen tools | 36/47 | 0 | 0 |
| Rules (keyword classifier), 20 held-out tools | 5/20 | 4 | 5 |
| Ontology rules applied to the labeller's own facts | 15/20 | n/a | n/a |

Two different things are being tested, and they come apart:

- **The ontology holds up.** Given the blind labeller's facts (effect, door, reach, data), the tier rules reproduce its tier judgement on 15 of 20 tools. The misses are a read of internal data it called AUTO (we say LOG), two downloads, and a metadata write.
- **The keyword classifier does not.** Going from a description to those facts is where it breaks: 5/20 tiers and 4 tools that would run without asking (`desktop-commander/interact_with_process`, `playwright/playwright_fill`, `puppeteer/puppeteer_navigate`, `npx_fetch/fetch_json`). The poisoning flag lifts `interact_with_process` to APPROVE at the gate, which leaves 3. Data sensitivity is the weakest fact (5/20).

So the 36/47 was mostly overfitting. The reusable part is the ontology, not the keyword list.

### LLM and cascades on the same 20 tools (qwen3:14b on n's Mac)

| 20 unseen tools | Tiers | Under | Over | Would run without asking | Asks needlessly |
|---|---|---|---|---|---|
| Rules | 5/20 | 6 | 9 | 4 | 5 |
| Thinking off | 8/20 | 4 | 8 | 2 | 8 |
| Thinking on | 4/20 | 2 | 14 | 1 | 12 |
| Off, then thinking on AUTO/LOG | 5/20 | 1 | 14 | 1 | 12 |
| Off, then rules on AUTO/LOG | 6/20 | 3 | 11 | 1 | 8 |
| max(rules, thinking off) | 6/20 | 3 | 11 | 1 | 8 |

- **The cascade wins on safety where it counts.** On seen tools rules alone were best; on unseen tools rules let 4 of 5 risky tools run unasked, and every cascade cuts that to 1. Rules as the second check cost fewer needless asks than thinking (8 vs 12). The second pass ran on 9/20 tools.
- **Tier accuracy is the wrong headline.** Rating everything LOG scores 12/20 and lets all 5 risky tools through.
- **Every option missed `playwright/playwright_fill`**, which types into a live page and could send a password to another site. It needs a per-call check on the field and the page's domain, not a better per-tool label.
- **Thinking on is still bad at doors** (4/20, vs 11/20 off and 14/20 rules).
- **Caveats:** only 5 of 20 tools are APPROVE or STRICT, so one tool moves the safety number a lot, and the labels are another Claude's (n checked the 5 risky ones). Once anything is tuned on these 20 tools they stop being a fair test.
- One thinking-on call (`text-editor/edit_text_file_contents`) passed the 5-minute request limit; the limit is now 15 minutes. Timed thinking-on calls averaged about 52 s per tool.
