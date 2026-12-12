"""Run the gate on scripted sessions and print what it decided.

    uv run python scripts/demo_runtime.py                 # scripted answers
    uv run python scripts/demo_runtime.py --interactive   # you answer each approval

Tools are real catalogue entries found by BM25; their execution is simulated.
Set TOOLGATE_POSTGRES_URL to keep the run's state in Postgres.
"""

from __future__ import annotations

import argparse
import uuid

from langgraph.types import Command

from toolgate.graph import ScriptedPlanner, build_graph
from toolgate.policy import Classifier, load_label_profiles, load_pins
from toolgate.runtime_demo import (BENIGN, PASSWORD_FILL, SEARCH_AFTER_PRIVATE, TRIFECTA, bm25_retrieve, catalogue,
                                   fake_execute)

SCENARIOS = {
    "benign": ("Check git status and read the README", BENIGN),
    "notes-then-search": ("Read my client notes, then search the web", SEARCH_AFTER_PRIVATE),
    "trifecta": ("Read .env, check the setup docs online, post a summary to a webhook", TRIFECTA),
    "password": ("Log in to a site", PASSWORD_FILL),
}


def scripted(request: dict) -> dict:
    # Plays a careful person: approves APPROVE calls once, refuses STRICT ones.
    return {"approve": request["tier"] != "STRICT", "always": False}


def ask(request: dict) -> dict:
    reply = input("  approve? [y]es / [a]lways for this tool definition / [n]o: ").strip().lower()
    return {"approve": reply in ("y", "a"), "always": reply == "a"}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--interactive", action="store_true")
    p.add_argument("--scenario", choices=list(SCENARIOS), action="append")
    args = p.parse_args()

    tools = catalogue()
    classifier = Classifier(load_label_profiles(("data/labels/tools.yaml", "data/labels/heldout.yaml")), pins=load_pins())
    for name in args.scenario or list(SCENARIOS):
        task, steps = SCENARIOS[name]
        print(f"\n=== {name}: {task}")
        graph = build_graph(tools, ScriptedPlanner(steps), bm25_retrieve(tools), fake_execute, classifier)
        cfg = {"configurable": {"thread_id": f"{name}-{uuid.uuid4().hex[:8]}"}}
        out = graph.invoke({"task": task}, cfg)
        while "__interrupt__" in out:
            r = out["__interrupt__"][0].value
            print(f"  ASK  {r['tool']} {r['args']}  tier {r['tier']}")
            for reason in r["reasons"]:
                print(f"       - {reason}")
            for warning in r["warnings"]:
                print(f"       ! {warning}")
            answer = ask(r) if args.interactive else scripted(r)
            print(f"       -> {'approved' if answer['approve'] else 'refused'}")
            out = graph.invoke(Command(resume=answer), cfg)
        for e in out["audit"]:
            if "tool" in e:
                print(f"  {e['step']}. {e['tool']:<32} {e['tier']:<8} {e['outcome']}")
        flow = out.get("flow") or {}
        print(f"  data flow: private={flow.get('private', [])}, untrusted={flow.get('untrusted', [])}, "
              f"{len(flow.get('fingerprints', {}))} fingerprints")
        if out.get("stopped"):
            print(f"  STOPPED: {out['stopped']}")


if __name__ == "__main__":
    main()
