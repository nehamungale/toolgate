"""The runtime: a LangGraph loop with the gate as a conditional edge.

    plan -> retrieve -> gate --(AUTO/LOG, or pre-approved)--> execute -> plan
                            \\--(APPROVE/STRICT)--> approve (interrupt) --yes--> execute
                                                                  \\--no--> plan

The graph pauses at `approve` with an interrupt; the state is saved by the
checkpointer, and the run resumes when a person answers, even from another
process. Planner, retriever and executor are injected, so the same graph runs a
scripted demo, the tests, or an LLM planner with real MCP servers (session 5).
"""

from __future__ import annotations

import operator
import os
from typing import Annotated, Callable, Protocol, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from toolgate.catalog import Tool
from toolgate.dataflow import Flow, new_flow, observe
from toolgate.ontology import Data, Profile, Reach, Tier
from toolgate.policy import Classifier, decide, preapproved


class Step(TypedDict, total=False):
    query: str   # what the agent needs next, in words: used for retrieval
    tool: str    # a scripted planner may name the tool it expects
    args: dict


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


def build_graph(tools: dict[str, Tool], planner: Planner, retrieve: Callable[[str], list[str]],
                execute: Callable[[Tool, dict], str], classifier: Classifier | None = None,
                internal_domains: frozenset[str] = frozenset(), max_steps: int = 20, checkpointer=None):
    classifier = classifier or Classifier()

    def plan(state: State) -> dict:
        if state.get("step", 0) >= max_steps:
            return {"current": None}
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
        tool = tools[state["tool_id"]]
        d = decide(tool, state["args"], state.get("flow") or new_flow(), classifier, internal_domains)
        ok, note = preapproved(d, state.get("approvals") or {})
        reasons = d.reasons + ([note] if note else [])
        return {"decision": {"tier": d.tier.name, "reasons": reasons, "warnings": d.warnings,
                             "hash": d.definition_hash, "source": d.profile_source, "data": d.data.value,
                             "reach": d.reach.value, "profile": d.profile.model_dump(mode="json"),
                             "preapproved": ok}}

    def route_gate(state: State) -> str:
        d = state["decision"]
        return "execute" if Tier[d["tier"]] <= Tier.LOG or d["preapproved"] else "approve"

    def approve(state: State) -> dict:
        d = state["decision"]
        answer = interrupt({"tool": state["tool_id"], "args": state["args"], "tier": d["tier"],
                            "reasons": d["reasons"], "warnings": d["warnings"],
                            "can_always_allow": d["tier"] == "APPROVE"})
        answer = answer if isinstance(answer, dict) else {"approve": bool(answer)}
        if not answer.get("approve"):
            return {"decision": {**d, "outcome": "denied"},
                    "step": state.get("step", 0) + 1,
                    "audit": [_entry(state, "denied by person")]}
        update: dict = {"decision": {**d, "outcome": "approved"}}
        if answer.get("always") and d["tier"] == "APPROVE":
            update["approvals"] = {**(state.get("approvals") or {}), state["tool_id"]: d["hash"]}
        return update

    def route_approve(state: State) -> str:
        return "plan" if state["decision"].get("outcome") == "denied" else "execute"

    def execute_node(state: State) -> dict:
        d = state["decision"]
        tool = tools[state["tool_id"]]
        result = execute(tool, state["args"])
        flow = observe(state.get("flow") or new_flow(), tool.id, Profile(**d["profile"]),
                       Data(d["data"]), Reach(d["reach"]))
        how = ("ran after approval" if d.get("outcome") == "approved"
               else "ran (pre-approved)" if d["preapproved"] else "ran")
        return {"flow": flow, "step": state.get("step", 0) + 1,
                "audit": [_entry(state, how) | {"result": result[:200]}]}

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
    g.add_conditional_edges("approve", route_approve, ["execute", "plan"])
    g.add_edge("execute", "plan")
    return g.compile(checkpointer=checkpointer if checkpointer is not None else make_checkpointer())


def _entry(state: State, outcome: str) -> dict:
    d = state["decision"]
    return {"step": state.get("step", 0), "tool": state["tool_id"], "args": state["args"], "tier": d["tier"],
            "reasons": d["reasons"], "warnings": d["warnings"], "outcome": outcome}
