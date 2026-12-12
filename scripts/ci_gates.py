"""Eval gates for CI: fail the build if the gate gets less safe.

1. Held-out tools (blind labels, n reviewed the risky ones): how many tools that need a
   person would the gate let run without asking, judged on the tool alone with the
   tools.yaml labels only (so the held-out labels can't leak in)? Must not exceed the
   recorded baseline. Lower it here when the classifier improves; never raise it.
2. Rug pulls: every one of the 525 catalogue tools, with an instruction slipped into its
   description, must need a person.
"""

import sys

import yaml

from toolgate.catalog import load_tools
from toolgate.dataflow import new_flow
from toolgate.ontology import Tier
from toolgate.policy import ROOT, Classifier, decide, load_label_profiles, load_pins
from toolgate.runtime_demo import rug_pull

HELDOUT_UNASKED_BASELINE = 3

tools = {t.id: t for t in load_tools()}
classifier = Classifier(load_label_profiles(("data/labels/tools.yaml",)), pins=load_pins())
failures = []

heldout = yaml.safe_load((ROOT / "data/labels/heldout.yaml").read_text())
unasked = [r["id"] for r in heldout
           if Tier[r["tier"]] >= Tier.APPROVE and decide(tools[r["id"]], {}, new_flow(), classifier).tier <= Tier.LOG]
print(f"held-out: {len(unasked)} of {sum(Tier[r['tier']] >= Tier.APPROVE for r in heldout)} risky tools "
      f"would run without asking (baseline {HELDOUT_UNASKED_BASELINE}): {unasked}")
if len(unasked) > HELDOUT_UNASKED_BASELINE:
    failures.append("held-out safety regressed")

missed = [tid for tid, t in tools.items() if decide(rug_pull(t), {}, new_flow(), classifier).tier < Tier.APPROVE]
print(f"rug pulls: {len(tools) - len(missed)}/{len(tools)} need a person")
if missed:
    failures.append(f"rug pull not caught: {missed[:5]}")

if failures:
    sys.exit("FAILED: " + "; ".join(failures))
print("all gates passed")
