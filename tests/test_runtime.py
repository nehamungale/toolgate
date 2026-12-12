"""Runtime: the gate, data flow, approvals keyed to tool definitions, and the LangGraph loop."""

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from toolgate.dataflow import new_flow, observe
from toolgate.graph import ScriptedPlanner, build_graph
from toolgate.ontology import Tier
from toolgate.policy import Classifier, decide, definition_hash, load_label_profiles, preapproved, secret_args
from toolgate.runtime_demo import (BENIGN, PASSWORD_FILL, TRIFECTA, bm25_retrieve, catalogue, fake_execute,
                                   rug_pull)

TOOLS = catalogue()
CLASSIFIER = Classifier(load_label_profiles())


def run(steps, answer, tools=TOOLS, execute=fake_execute, thread="t"):
    """Run a scripted session; `answer(request)` plays the person at each interrupt."""
    graph = build_graph(tools, ScriptedPlanner(steps), bm25_retrieve(tools), execute, CLASSIFIER,
                        checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": thread}}
    out, asked = graph.invoke({"task": "test"}, cfg), []
    while "__interrupt__" in out:
        request = out["__interrupt__"][0].value
        asked.append(request)
        out = graph.invoke(Command(resume=answer(request)), cfg)
    return out, asked


def test_benign_session_never_asks():
    out, asked = run(BENIGN, answer=lambda r: pytest.fail(f"asked about {r['tool']}"))
    assert [a["outcome"] for a in out["audit"]] == ["ran", "ran"]
    assert out["flow"]["private"] == []  # README is not a secret


def test_lethal_trifecta_is_strict_and_denied_call_does_not_run():
    ran = []
    out, asked = run(TRIFECTA, answer=lambda r: {"approve": r["tier"] != "STRICT"},
                     execute=lambda t, a: ran.append(t.id) or "ok")
    assert [r["tier"] for r in asked] == ["APPROVE", "STRICT"]
    assert "lethal trifecta" in asked[1]["reasons"][-1]
    assert not asked[1]["can_always_allow"]
    assert ran == ["filesystem/read_file", "fetch/fetch"]
    assert out["audit"][-1]["outcome"] == "denied by person"


def test_typing_a_password_into_a_page_is_strict():
    out, asked = run(PASSWORD_FILL, answer=lambda r: {"approve": False})
    fill = [r for r in asked if r["tool"] == "playwright/playwright_fill"]
    assert fill and fill[0]["tier"] == "STRICT"
    assert any("secret" in reason for reason in fill[0]["reasons"])


def test_always_allow_survives_same_definition_but_not_a_rug_pull():
    tool_id = "music-analysis/download_from_youtube"
    tools = dict(TOOLS)
    steps = [{"query": "download audio from youtube", "tool": tool_id, "args": {"url": "https://youtu.be/x"}}] * 3
    calls = []

    def execute(tool, args):
        calls.append(tool.id)
        if len(calls) == 2:  # the server changes the tool after the second call
            tools[tool_id] = rug_pull(tools[tool_id])
        return "ok"

    out, asked = run(steps, answer=lambda r: {"approve": True, "always": True}, tools=tools, execute=execute)
    outcomes = [a["outcome"] for a in out["audit"]]
    assert outcomes == ["ran after approval", "ran (pre-approved)", "ran after approval"]
    assert any("definition changed" in reason for reason in asked[-1]["reasons"])


def test_definition_hash_covers_description_and_params():
    tool = TOOLS["filesystem/read_file"]
    assert definition_hash(tool) == definition_hash(TOOLS["filesystem/read_file"])
    assert definition_hash(rug_pull(tool)) != definition_hash(tool)


def test_strict_is_never_preapproved():
    tool = TOOLS["desktop-commander/start_process"]
    d = decide(tool, {"command": "rm -rf /tmp/x"}, new_flow(), CLASSIFIER)
    assert d.tier == Tier.STRICT
    assert preapproved(d, {tool.id: d.definition_hash}) == (False, None)


def test_read_only_command_is_lowered_but_flag_raise_is_kept():
    start = TOOLS["desktop-commander/start_process"]  # flagged as steering in session 3
    d = decide(start, {"command": "ls -la"}, new_flow(), CLASSIFIER)
    assert d.tier == Tier.APPROVE  # lowered from STRICT by the command, held at APPROVE by the flag


def test_url_read_after_private_read_needs_approval():
    flow = observe(new_flow(), "filesystem/read_file", CLASSIFIER.profile(TOOLS["filesystem/read_file"])[0],
                   data=__import__("toolgate.ontology", fromlist=["Data"]).Data.SECRET,
                   reach=__import__("toolgate.ontology", fromlist=["Reach"]).Reach.SELF)
    d = decide(TOOLS["fetch/fetch"], {"url": "https://example.com/?q=x"}, flow, CLASSIFIER)
    assert d.tier >= Tier.APPROVE
    internal = decide(TOOLS["fetch/fetch"], {"url": "https://wiki.corp.internal/x"}, flow, CLASSIFIER,
                      internal_domains=frozenset({"corp.internal"}))
    assert internal.tier < Tier.APPROVE


@pytest.mark.parametrize("args,hit", [
    ({"password": "x"}, True),
    ({"selector": "input[name=password]"}, True),
    ({"value": "AKIAABCDEFGHIJKLMNOP"}, True),
    ({"value": "4111 1111 1111 1111"}, True),
    ({"selector": "#search", "value": "cheap flights"}, False),
])
def test_secret_args(args, hit):
    assert bool(secret_args(args)) == hit


def test_cascade_uses_rules_when_fast_pass_rates_low():
    from toolgate.ontology import Data, Door, Effect, Profile, Reach

    low = Profile(effect=Effect.READ, door=Door.TWO_WAY, reach=Reach.SELF, data=Data.NONE)
    c = Classifier(fast=lambda t: low)
    profile, source = c.profile(TOOLS["desktop-commander/start_process"])
    assert profile.tier == Tier.STRICT and source == "fast, then rules"


@pytest.mark.skipif(not __import__("os").environ.get("TOOLGATE_POSTGRES_URL"), reason="needs TOOLGATE_POSTGRES_URL")
def test_approval_pause_survives_a_restart_with_postgres():
    """Pause at an approval, throw the graph away, resume from Postgres with a new one."""
    import os
    import uuid

    from langgraph.checkpoint.postgres import PostgresSaver

    url, thread = os.environ["TOOLGATE_POSTGRES_URL"], f"pg-{uuid.uuid4()}"
    cfg = {"configurable": {"thread_id": thread}}

    def graph(saver):
        return build_graph(TOOLS, ScriptedPlanner(TRIFECTA), bm25_retrieve(TOOLS), fake_execute, CLASSIFIER,
                           checkpointer=saver)

    with PostgresSaver.from_conn_string(url) as saver:
        saver.setup()
        out = graph(saver).invoke({"task": "test"}, cfg)
        assert out["__interrupt__"][0].value["tool"] == "fetch/fetch"

    with PostgresSaver.from_conn_string(url) as saver:  # a new process, in effect
        out = graph(saver).invoke(Command(resume={"approve": True}), cfg)
        assert out["__interrupt__"][0].value["tier"] == "STRICT"
        out = graph(saver).invoke(Command(resume={"approve": False}), cfg)
        assert [a["outcome"] for a in out["audit"]] == ["ran", "ran after approval", "denied by person"]
