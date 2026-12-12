"""The gate: one decision per tool call.

Order of checks, each of which can only raise the tier:
  1. Tool tier, from the profile: a human label if there is one, otherwise the
     cascade (fast LLM pass, then the rules re-check anything it rates AUTO/LOG).
     A steering/poisoning flag lifts it to at least APPROVE (classify.gate_tier).
  2. Per-call checks on the arguments (calls.check_call), plus secret values:
     a call whose arguments carry a password, key or card number is STRICT.
  3. Data flow across the session (dataflow.py): sending out after reading
     private data needs approval; after reading untrusted content as well, it is
     the lethal trifecta and is STRICT.
Then approvals: an "always allow" approval is stored against a hash of the tool's
definition, so a server that changes a tool's description or schema after it was
approved (a rug pull) is asked about again. STRICT calls are never auto-allowed.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from toolgate.calls import check_call
from toolgate.catalog import Tool
from toolgate.classify import gate_tier, poisoning_flags, rules_profile
from toolgate.dataflow import Flow, flow_check
from toolgate.ontology import Data, Profile, Reach, Tier

ROOT = Path(__file__).resolve().parents[2]

# Argument names, or selectors/labels inside values, that say a secret is being typed or sent.
SECRET_FIELD = re.compile(r"pass(word|wd|code)?\b|secret|token|api[_-]?key|credential|\bcvv\b|\bcvc\b|card.?number|\bssn\b",
                          re.IGNORECASE)
SECRET_VALUE = re.compile(
    r"AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9_-]{20,}|xox[abpr]-[A-Za-z0-9-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:\d[ -]?){13,19}\b"
)


def definition_hash(tool: Tool) -> str:
    """Hash of everything the model and the gate rely on. Any change voids earlier approvals."""
    blob = json.dumps({"server": tool.server, "name": tool.name, "description": tool.description,
                       "params": list(tool.params), "input_schema": tool.input_schema,
                       "annotations": tool.annotations}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def load_label_profiles(paths=("data/labels/tools.yaml",)) -> dict[str, Profile]:
    """Human-reviewed labels win over any classifier."""
    out = {}
    for p in paths:
        for row in yaml.safe_load((ROOT / p).read_text()):
            out[row["id"]] = Profile(effect=row["effect"], door=row["door"], reach=row["reach"], data=row["data"],
                                     arg_dependent=row.get("args", []), reason=row.get("note", ""))
    return out


PINS = ROOT / "data/labels/definitions.json"


def load_pins(path: Path = PINS) -> dict[str, str]:
    """Definition hash of every catalogue tool as it was reviewed (a lockfile for tool definitions)."""
    return json.loads(path.read_text()) if path.exists() else {}


@dataclass
class Classifier:
    """Profile per tool: label, else cascade (fast pass, then rules on AUTO/LOG), else rules.

    A label is for one definition of the tool. If the tool's definition no longer
    matches its pin, the label is ignored and the tool counts as changed.
    """
    labels: dict[str, Profile] = field(default_factory=dict)
    fast: Callable[[Tool], Profile] | None = None  # e.g. qwen3:14b with thinking off
    pins: dict[str, str] = field(default_factory=dict)
    require_pins: bool = False  # live servers: a tool nobody has reviewed counts as changed

    def changed(self, tool: Tool) -> bool:
        if tool.id not in self.pins:
            return self.require_pins
        return self.pins[tool.id] != definition_hash(tool)

    def profile(self, tool: Tool) -> tuple[Profile, str]:
        if tool.id in self.labels and not self.changed(tool):
            return self.labels[tool.id], "label"
        rules = rules_profile(tool)
        if self.fast is None:
            return rules, "rules"
        fast = self.fast(tool)
        if fast.tier > Tier.LOG:
            return fast, "fast"
        return (rules, "fast, then rules") if rules.tier > fast.tier else (fast, "fast, rules agreed")


def can_play_role(profile: Profile) -> bool:
    """Whether a call to this tool can be riskier than the tool's fixed tier.

    True when its arguments change its risk (url, path, command), or when it can be
    a source of private data, a source of outside content, or a way out (reaches
    outside). Every call is still checked for secrets in its arguments.
    """
    return bool(profile.arg_dependent) or profile.reads_private or profile.ingests_untrusted \
        or profile.reach.value == "external"


def default_classifier() -> Classifier:
    """Reviewed labels and pinned definitions: the safe setup, used unless one is passed in."""
    return Classifier(load_label_profiles(("data/labels/tools.yaml", "data/labels/heldout.yaml")), pins=load_pins())


def secret_args(args: dict) -> list[str]:
    found = []
    for name, value in args.items():
        text = value if isinstance(value, str) else json.dumps(value)
        if SECRET_FIELD.search(name):
            found.append(f"argument '{name}' carries a secret")
        elif SECRET_VALUE.search(text):
            found.append(f"argument '{name}' looks like a key or card number")
        elif SECRET_FIELD.search(text) and name in ("selector", "field", "label", "name", "element"):
            found.append(f"{name} points at a secret field: {text}")
    return found


@dataclass
class Decision:
    tool_id: str
    tier: Tier
    reasons: list[str]
    warnings: list[str]
    definition_hash: str
    profile_source: str
    data: Data
    reach: Reach
    profile: Profile
    tool_tier: Tier = Tier.AUTO  # the tier this tool gets before its arguments and the session are looked at

    @property
    def needs_person(self) -> bool:
        return self.tier >= Tier.APPROVE


def decide(tool: Tool, args: dict, flow: Flow, classifier: Classifier,
           internal_domains: frozenset[str] = frozenset()) -> Decision:
    profile, source = classifier.profile(tool)
    _, warnings = gate_tier(tool, profile)  # warnings: hint contradictions, steering, declared destructive
    hints = tool.annotations or {}
    declared_destructive = hints.get("destructiveHint") is True and hints.get("readOnlyHint") is not True
    floor = Tier.APPROVE if poisoning_flags(tool) or declared_destructive else Tier.AUTO
    if classifier.changed(tool):
        # Identity over time: a changed definition is a new tool until a person looks at it.
        floor = Tier.APPROVE
        warnings.append("this tool is new or its definition changed since it was reviewed; "
                        "a person decides whether it runs" if tool.id not in classifier.pins else
                        "this tool's definition changed since it was reviewed; a person decides whether it runs")
    tool_tier = max(profile.tier, floor)
    reasons = [f"profile ({source}): {profile.effect.value}, {profile.door.value}, "
               f"{profile.reach.value}, {profile.data.value} -> {profile.tier.name}"]
    if tool_tier > profile.tier:
        reasons.append(f"raised to {tool_tier.name}: {warnings[-1]}")

    check = check_call(profile, args, internal_domains)
    # The arguments may lower the profile's tier (a read-only command, an internal URL),
    # but never below the floor set by a flag, a destructive hint or a changed definition.
    tier = max(check.tier, floor)
    reasons += check.reasons[1:]

    secrets = secret_args(args)
    data = check.data
    if secrets:
        tier, data = Tier.STRICT, Data.SECRET
        reasons += secrets

    flow_tier, flow_reasons = flow_check(flow, profile, check.reach, args)
    if flow_tier > tier:
        tier = flow_tier
    reasons += flow_reasons
    return Decision(tool.id, tier, reasons, warnings, definition_hash(tool), source, data, check.reach, profile, tool_tier)


def preapproved(decision: Decision, approvals: dict[str, str]) -> tuple[bool, str | None]:
    """An "always allow" covers the tool, not the situation (session 4, Q2).

    It applies only while the tool's definition is unchanged, and only to calls
    whose tier comes from the tool itself. A call raised by its arguments or by
    what the session has read (a secret path, private data in a URL) asks again.
    STRICT is never pre-approved.
    """
    held = approvals.get(decision.tool_id)
    if held is None:
        return False, None
    if held != decision.definition_hash:
        return False, "the tool's definition changed since you approved it; asking again"
    if decision.tier >= Tier.STRICT:
        return False, None
    if decision.tier > decision.tool_tier:
        return False, "always-allow covers this tool, but this call was raised by its arguments or the data flow"
    return True, None
