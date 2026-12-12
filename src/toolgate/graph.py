"""The runtime: a LangGraph loop with the gate as a conditional edge.

    plan -> retrieve -> gate --(AUTO/LOG, or pre-approved)--> execute -> plan
                            \\--(APPROVE/STRICT)--> approve (interrupt) --yes--> execute
                                                                  \\--no--> fallback, skip, or stop

The graph pauses at `approve` with an interrupt; the state is saved by the
checkpointer, and the run resumes when a person answers, even from another
process. Planner, retriever and executor are injected, so the same graph runs a
scripted demo, the tests, or an LLM planner with real MCP servers (session 5).
"""

from __future__ import annotations

import operator
import os
from typing import TYPE_CHECKING, Annotated, Callable, Protocol, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from toolgate.catalog import Tool

if TYPE_CHECKING:
    from toolgate.mcp_backend import Backend
    from toolgate.reviews import Reviews
from toolgate.dataflow import Flow, new_flow, observe, redact
from toolgate.ontology import Data, Profile, Reach, Tier
from toolgate.policy import SECRET_FIELD, Classifier, decide, default_classifier, preapproved, secret_args


class Step(TypedDict, total=False):
    query: str   # what the agent needs next, in words: used for retrieval
    tool: str    # a scripted planner may name the tool it expects
    args: dict
    required: bool    # if refused and there's no fallback, stop the run (default True)
    fallback: "Step"  # what to do instead if a person refuses this call


class State(TypedDict, total=False):
    task: str
    step: int
    current: Step | None
    candidates: list[str]
    tool_id: str
    args: dict
    decision: dict
    flow: Flow
    approvals: dict[str, str]             # tool id -> definition hash approved with "always"
    audit: Annotated[list[dict], operator.add]
    stopped: str                          # why the run stopped early, if it did


class Planner(Protocol):
    def next_step(self, state: State) -> Step | None: ...
    def choose(self, step: Step, candidates: list[str]) -> tuple[str, dict]: ...


class ScriptedPlanner:
    """Plays a fixed list of steps. Picks the named tool if retrieval found it, else the top hit."""

    def __init__(self, steps: list[Step]):
        self.steps = steps

    def next_step(self, state: State) -> Step | None:
        i = state.get("step", 0)
        return self.steps[i] if i < len(self.steps) else None

    def choose(self, step: Step, candidates: list[str]) -> tuple[str, dict]:
        tool = step.get("tool")
        return (tool if tool in candidates else candidates[0]), step.get("args", {})


def make_checkpointer():
    """Postgres when TOOLGATE_POSTGRES_URL is set (pip extra 'postgres'), otherwise in memory."""
    url = os.environ.get("TOOLGATE_POSTGRES_URL")
    if not url:
        return InMemorySaver()
    from langgraph.checkpoint.postgres import PostgresSaver  # optional dependency

    cm = PostgresSaver.from_conn_string(url)
    saver = cm.__enter__()
    saver.setup()
    return saver


def build_graph(tools: "dict[str, Tool] | Backend", planner: Planner, retrieve: Callable[[str], list[str]],
                execute: Callable[[Tool, dict], str], classifier: Classifier | None = None,
                internal_domains: frozenset[str] = frozenset(), max_steps: int = 20, checkpointer=None,
                reviews: "Reviews | None" = None):
    classifier = classifier or default_classifier()

    def plan(state: State) -> dict:
        if state.get("step", 0) >= max_steps:
            return {"current": None, "stopped": f"reached max_steps={max_steps}"}
        return {"current": planner.next_step(state)}

    def retrieve_node(state: State) -> dict:
        step = state["current"]
        candidates = retrieve(step["query"])
        tool_id, args = planner.choose(step, candidates)
        notes = []
        if step.get("tool") and step["tool"] not in candidates:
            notes.append({"step": state.get("step", 0), "event": "retrieval_miss",
                          "wanted": step["tool"], "used": tool_id})
        return {"candidates": candidates, "tool_id": tool_id, "args": args, "audit": notes}

    def gate(state: State) -> dict:
        if hasattr(tools, "refresh"):
            tools.refresh()  # live servers: check the definition as it is now, not as first listed
        tool = tools[state["tool_id"]]
        if reviews is not None:
            reviews.seen([tool])
            if reviews.blocked(tool):
                return {"decision": {"tier": "STRICT", "preapproved": False, "blocked": True, "warnings": [],
                                     "reasons": [f"{tool.id} is new or changed and was already asked about once "
                                                 "without being pinned; it needs a review first"]}}
        d = decide(tool, state["args"], state.get("flow") or new_flow(), classifier, internal_domains)
        ok, note = preapproved(d, state.get("approvals") or {})
        reasons = d.reasons + ([note] if note else [])
        return {"decision": {"tier": d.tier.name, "reasons": reasons, "warnings": d.warnings,
                             "hash": d.definition_hash, "source": d.profile_source, "data": d.data.value,
                             "reach": d.reach.value, "profile": d.profile.model_dump(mode="json"),
                             "tool_tier": d.tool_tier.name,
                             "preapproved": ok}}

    def route_gate(state: State) -> str:
        d = state["decision"]
        return "execute" if Tier[d["tier"]] <= Tier.LOG or d["preapproved"] else "approve"

    def approve(state: State) -> dict:
        d = state["decision"]
        if d.get("blocked"):
            answer = {"approve": False}
        else:
            answer = interrupt({"tool": state["tool_id"], "args": state["args"], "tier": d["tier"],
                            "reasons": d["reasons"], "warnings": d["warnings"],
                            "can_always_allow": _can_always_allow(d),
                            "can_pin": reviews is not None and reviews.status(tools[state["tool_id"]]) != "pinned",
                            "change": reviews.describe_change(tools[state["tool_id"]]) if reviews else ""})
        answer = answer if isinstance(answer, dict) else {"approve": bool(answer)}
        if reviews is not None and not d.get("blocked"):
            tool = tools[state["tool_id"]]
            reviews.note_asked(tool)
            if answer.get("approve") and answer.get("pin"):
                reviews.pin(tool)
        if not answer.get("approve"):
            # Session 4, Q3: if the plan has an alternative, do that instead; if this
            # call is needed for the rest, stop; otherwise skip it and carry on.
            step = state["current"]
            who = "refused: needs review" if d.get("blocked") else "denied by person"
            if step.get("fallback"):
                return {"decision": {**d, "outcome": "denied: fallback"}, "current": step["fallback"],
                        "audit": [_entry(state, f"{who}; trying the fallback")]}
            if step.get("required", True):
                return {"decision": {**d, "outcome": "denied: stop"},
                        "stopped": f"{state['tool_id']} was refused and the rest of the task needs it",
                        "audit": [_entry(state, f"{who}; run stopped")]}
            return {"decision": {**d, "outcome": "denied: skip"}, "step": state.get("step", 0) + 1,
                    "audit": [_entry(state, f"{who}; skipped")]}
        update: dict = {"decision": {**d, "outcome": "approved"}}
        if answer.get("always") and _can_always_allow(d):
            update["approvals"] = {**(state.get("approvals") or {}), state["tool_id"]: d["hash"]}
        return update

    def route_approve(state: State) -> str:
        return {"denied: fallback": "retrieve", "denied: stop": END,
                "denied: skip": "plan"}.get(state["decision"].get("outcome"), "execute")

    def execute_node(state: State) -> dict:
        d = state["decision"]
        tool = tools[state["tool_id"]]
        result = execute(tool, state["args"])
        if hasattr(planner, "observe"):
            planner.observe(tool.id, state["args"], result)  # in memory only: never in the checkpoint or log
        flow = observe(state.get("flow") or new_flow(), tool.id, Profile(**d["profile"]),
                       Data(d["data"]), Reach(d["reach"]), result)
        how = ("ran after approval" if d.get("outcome") == "approved"
               else "ran (pre-approved)" if d["preapproved"] else "ran")
        if result.startswith("ERROR:"):
            how += " (the tool returned an error)"
        return {"flow": flow, "step": state.get("step", 0) + 1,
                "audit": [_entry(state, how) | {"result": _loggable(result, Data(d["data"]))}]}

    g = StateGraph(State)
    g.add_node("plan", plan)
    g.add_node("retrieve", retrieve_node)
    g.add_node("gate", gate)
    g.add_node("approve", approve)
    g.add_node("execute", execute_node)
    g.add_edge(START, "plan")
    g.add_conditional_edges("plan", lambda s: "retrieve" if s.get("current") else END, ["retrieve", END])
    g.add_edge("retrieve", "gate")
    g.add_conditional_edges("gate", route_gate, ["execute", "approve"])
    g.add_conditional_edges("approve", route_approve, ["execute", "plan", "retrieve", END])
    g.add_edge("execute", "plan")
    return g.compile(checkpointer=checkpointer if checkpointer is not None else make_checkpointer())


def _loggable(result: str, data: Data) -> str:
    """The audit log (and the checkpoint) never keeps the content of a private read."""
    if data in (Data.PERSONAL, Data.SECRET):
        return f"(withheld: {len(result)} characters of {data.value} data)"
    return result[:200]


def _can_always_allow(d: dict) -> bool:
    """Only an APPROVE that comes from the tool itself, not from this call's arguments or the data flow."""
    return d["tier"] == "APPROVE" and d.get("tool_tier") == "APPROVE"


def _entry(state: State, outcome: str) -> dict:
    d = state["decision"]
    args = redact(state["args"], state.get("flow") or new_flow())
    if secret_args(args):
        args = {k: ("[secret]" if SECRET_FIELD.search(k) or k == "value" else v) for k, v in args.items()}
    return {"step": state.get("step", 0), "tool": state["tool_id"], "args": args, "tier": d["tier"],
            "reasons": d["reasons"], "warnings": d["warnings"], "outcome": outcome}
