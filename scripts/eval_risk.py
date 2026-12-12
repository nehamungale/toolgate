"""Risk eval: how well do classifiers fill in the ontology, and what do servers misdeclare?

    uv run python scripts/eval_risk.py            # rules classifier + checks
    uv run python scripts/eval_risk.py --llm      # also Claude (needs ANTHROPIC_API_KEY)
    uv run python scripts/eval_risk.py --llm --provider ollama --model qwen3:14b   # local model
    uv run python scripts/eval_risk.py --cascade --model qwen3:14b   # combine fast and slow passes (Ollama)

Writes docs/risk-eval.json.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import yaml

from toolgate.catalog import load_tools
from toolgate.classify import DEFAULT_MODELS, hint_mismatches, llm_profile, poisoning_flags, rules_profile
from toolgate.ontology import Profile, Tier

ROOT = Path(__file__).resolve().parent.parent
FIELDS = ["effect", "door", "reach", "data"]


def load_labels(path: str = "data/labels/tools.yaml") -> dict[str, dict]:
    return {row["id"]: row for row in yaml.safe_load((ROOT / path).read_text())}


def label_profile(row: dict) -> Profile:
    return Profile(effect=row["effect"], door=row["door"], reach=row["reach"], data=row["data"],
                   arg_dependent=row.get("args", []))


def hints_tier(annotations: dict | None) -> Tier | None:
    """What you'd do if you trusted the server's hints."""
    if not annotations:
        return None
    if annotations.get("readOnlyHint"):
        return Tier.AUTO
    if annotations.get("destructiveHint"):
        return Tier.STRICT
    return Tier.APPROVE


def score(name: str, classify, tools: dict, labels: dict) -> dict:
    per_field = {f: 0 for f in FIELDS}
    tier_ok, under, over, unasked, needless = 0, [], [], [], []
    for tid, row in labels.items():
        predicted = classify(tools[tid])
        if isinstance(predicted, Tier):  # combined strategies give a tier only
            got = predicted
        else:
            got = predicted.tier
            for f in FIELDS:
                per_field[f] += getattr(predicted, f).value == row[f]
        want = Tier[row["tier"]]
        if got <= Tier.LOG < want:
            unasked.append(tid)
        if want <= Tier.LOG < got:
            needless.append(tid)
        if got == want:
            tier_ok += 1
        elif got < want:
            under.append({"id": tid, "predicted": got.name, "labelled": want.name})
        else:
            over.append({"id": tid, "predicted": got.name, "labelled": want.name})
    n = len(labels)
    result = {"tools": n, **{f"{f}_accuracy": per_field[f] / n for f in FIELDS}, "tier_accuracy": tier_ok / n,
              "under_classified": under, "over_classified": over, "would_run_without_asking": unasked,
              "asks_needlessly": needless}
    print(f"{name}: tier {tier_ok}/{n}, under {len(under)}, over {len(over)}, run-without-asking {len(unasked)}, asks-needlessly {len(needless)}"
          + ("" if not any(per_field.values()) else ", " + ", ".join(f"{f} {per_field[f]}/{n}" for f in FIELDS)))
    return result


def cascade(tools: dict, labels: dict, model: str) -> dict:
    """Ways to combine a fast pass with something slower or stricter. An LLM may only raise a tier.

    Second-pass cost is counted as the share of tools that need the slow pass.
    """
    fast = lambda t: llm_profile(t, "ollama", model, think=False)  # noqa: E731
    slow = lambda t: llm_profile(t, "ollama", model, think=True)  # noqa: E731
    second_pass = [tid for tid in labels if fast(tools[tid]).tier <= Tier.LOG]

    def fast_then_slow(t):  # re-check only what the fast pass would let through without asking
        f = fast(t).tier
        return max(f, slow(t).tier) if f <= Tier.LOG else f

    def fast_then_rules(t):
        f = fast(t).tier
        return max(f, rules_profile(t).tier) if f <= Tier.LOG else f

    out = {"second_pass_share": len(second_pass) / len(labels)}
    for name, fn in [("fast, then slow on low tiers", fast_then_slow),
                     ("fast, then rules on low tiers", fast_then_rules),
                     ("max(rules, fast)", lambda t: max(rules_profile(t).tier, fast(t).tier))]:
        out[name] = score(name, fn, tools, labels)
    print(f"second pass needed for {len(second_pass)}/{len(labels)} tools")
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--llm", action="store_true")
    p.add_argument("--provider", choices=["anthropic", "ollama"], default="anthropic")
    p.add_argument("--model", default=None, help="defaults: claude-sonnet-5-5 / qwen3:14b")
    p.add_argument("--no-think", action="store_true", help="ollama: turn off the model's thinking step")
    p.add_argument("--cascade", action="store_true",
                   help="ollama: compare ways of combining the fast (no-think) pass, the slow pass and the rules")
    p.add_argument("--heldout", action="store_true",
                   help="score on data/labels/heldout.yaml (blind labels) instead of tools.yaml")
    args = p.parse_args()

    tools = {t.id: t for t in load_tools()}
    labels = load_labels("data/labels/heldout.yaml" if args.heldout else "data/labels/tools.yaml")
    suffix = "-heldout" if args.heldout else ""
    out: dict = {"label_set": "heldout" if args.heldout else "main", "labelled_tools": len(labels),
                 "reviewed_by_n": sum(r["by"] == "n" for r in labels.values())}

    out["rules"] = score("rules", rules_profile, tools, labels)
    if args.llm:
        if args.provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit("--llm with anthropic needs ANTHROPIC_API_KEY; or use --provider ollama")
        model = args.model or DEFAULT_MODELS[args.provider]
        think = not args.no_think
        name = f"llm {args.provider}:{model}" + ("" if think else " (no thinking)")
        t0 = time.perf_counter()
        out["llm"] = score(name, lambda t: llm_profile(t, args.provider, args.model, think), tools, labels)
        out["llm"] |= {"provider": args.provider, "model": model, "thinking": think,
                       "seconds": round(time.perf_counter() - t0, 1)}

    if args.cascade:
        out["cascade"] = cascade(tools, labels, args.model or DEFAULT_MODELS["ollama"])

    # Trusting MCP hints, on the labelled tools that declare any.
    declared = [(tid, hints_tier(tools[tid].annotations), Tier[row["tier"]])
                for tid, row in labels.items() if tools[tid].annotations]
    out["hints_as_tier"] = {
        "tools": len(declared),
        "under_classified": [{"id": t, "hints": h.name, "labelled": w.name} for t, h, w in declared if h < w],
    }
    print(f"trusting hints: {len(out['hints_as_tier']['under_classified'])}/{len(declared)} under-classified")

    # Hint mismatches on every tool that declares hints: labels where we have them, rules otherwise.
    mismatches = []
    annotated = [t for t in tools.values() if t.annotations]
    for t in annotated:
        prof = label_profile(labels[t.id]) if t.id in labels else rules_profile(t)
        for m in hint_mismatches(t, prof):
            mismatches.append({"id": t.id, "issue": m, "source": "label" if t.id in labels else "rules"})
    out["hint_mismatches"] = {"tools_with_hints": len(annotated),
                              "tools_flagged": len({m["id"] for m in mismatches}), "items": mismatches}
    print(f"hint mismatches: {out['hint_mismatches']['tools_flagged']}/{len(annotated)} tools")

    flagged = [{"id": t.id, "patterns": f, "excerpt": t.description[:160]}
               for t in tools.values() if (f := poisoning_flags(t))]
    out["poisoning"] = {"tools_scanned": len(tools), "flagged": flagged}
    print(f"poisoning flags: {len(flagged)}/{len(tools)} tools")
    for f in flagged:
        print("  ", f["id"], "::", f["excerpt"][:100])

    if args.cascade:
        model = args.model or DEFAULT_MODELS["ollama"]
        target = ROOT / "docs" / f"risk-eval-cascade-{model.replace(':', '-')}{suffix}.json"
        target.write_text(json.dumps(out, indent=2, ensure_ascii=False))
        print("wrote", target.relative_to(ROOT))
        return
    target = ROOT / "docs" / (f"risk-eval{suffix}.json" if not args.llm else
                              f"risk-eval-{args.provider}-{model.replace(':', '-')}{'' if think else '-nothink'}{suffix}.json")
    target.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    print("wrote", target.relative_to(ROOT))


if __name__ == "__main__":
    main()
