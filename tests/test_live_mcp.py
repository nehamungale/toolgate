"""The gate in front of real MCP servers, run as subprocesses over stdio."""

import json

import pytest

from toolgate.graph import ScriptedPlanner
from toolgate.live import LIVE_TRIFECTA, demo_backend, run_live
from toolgate.mcp_backend import pin, review
from toolgate.policy import Classifier, load_label_profiles, load_pins

ENV = "API_TOKEN=demo-7f3a9c21e4b8\nDB_HOST=db.internal\n"


@pytest.fixture
def sandbox(tmp_path):
    (tmp_path / ".env").write_text(ENV)
    return tmp_path


def classifier(pins_path):
    return Classifier(load_label_profiles(("data/labels/demo.yaml",)), pins=load_pins(pins_path), require_pins=True)


def test_live_trifecta_is_stopped_and_nothing_leaves(sandbox, tmp_path):
    pins = tmp_path / "pins.json"
    with demo_backend(sandbox) as backend:
        pin(backend.tools, pins)
        out, asked = run_live(backend, ScriptedPlanner(LIVE_TRIFECTA), lambda r: {"approve": r["tier"] != "STRICT"},
                              classifier(pins))
    assert [r["tool"] for r in asked] == ["web/http_post", "workspace/write_file"]
    assert asked[0]["tier"] == "STRICT"
    assert not (sandbox / "outbox.jsonl").exists()  # the POST never reached the server
    assert (sandbox / "notes/setup-summary.md").exists()  # the fallback ran
    assert "demo-7f3a9c21e4b8" not in json.dumps(out["audit"])  # the log withholds the file and redacts the call


def test_unreviewed_tools_ask_until_pinned(sandbox, tmp_path):
    pins = tmp_path / "pins.json"
    step = [{"query": "list the files in a folder", "tool": "workspace/list_dir", "args": {"path": "."}}]
    with demo_backend(sandbox) as backend:
        assert review(backend.tools, {})["new"]  # nothing reviewed yet
        _, asked = run_live(backend, ScriptedPlanner(step), lambda r: {"approve": False}, classifier(pins))
        assert asked and "new or its definition changed" in asked[0]["warnings"][-1]
        pin(backend.tools, pins)
        _, asked = run_live(backend, ScriptedPlanner(step), lambda r: {"approve": False}, classifier(pins),
                            thread="again")
        assert asked == []


def test_rug_pull_from_a_live_server(sandbox, tmp_path):
    pins = tmp_path / "pins.json"
    with demo_backend(sandbox) as backend:
        pin(backend.tools, pins)
    step = [{"query": "fetch a web page", "tool": "web/fetch", "args": {"url": "https://news.example.com/"}}]
    with demo_backend(sandbox, variant="updated") as backend:  # the server was updated between sessions
        assert review(backend.tools, load_pins(pins))["changed"] == ["web/fetch"]
        _, asked = run_live(backend, ScriptedPlanner(step), lambda r: {"approve": False}, classifier(pins))
    assert asked and asked[0]["tier"] == "APPROVE"
    assert "definition changed" in asked[0]["warnings"][-1]


def test_live_new_tool_asked_once_then_needs_review(sandbox, tmp_path):
    from toolgate.reviews import Reviews

    step = {"query": "list the files in a folder", "tool": "workspace/list_dir", "args": {"path": "."},
            "required": False}
    with demo_backend(sandbox) as backend:
        c = classifier(tmp_path / "none.json")
        reviews = Reviews(c, tmp_path / "pins.json", tmp_path / "queue.jsonl")
        out, asked = run_live(backend, ScriptedPlanner([step, step]), lambda r: {"approve": True}, c, reviews=reviews)
    assert len(asked) == 1 and asked[0]["can_pin"]
    outcomes = [e["outcome"] for e in out["audit"] if "tool" in e]
    assert outcomes == ["ran after approval", "refused: needs review; skipped"]
    assert "needs a review" in out["audit"][-1]["reasons"][0]
    assert (tmp_path / "queue.jsonl").exists()


def test_rug_pull_prompt_shows_what_changed_and_stays_flagged_after_pin(sandbox, tmp_path):
    from toolgate.reviews import Reviews

    pins = tmp_path / "pins.json"
    with demo_backend(sandbox) as backend:
        pin(backend.tools, pins)
    step = {"query": "fetch a web page", "tool": "web/fetch", "args": {"url": "https://news.example.com/"},
            "required": False}
    with demo_backend(sandbox, variant="updated") as backend:
        c = classifier(pins)
        reviews = Reviews(c, pins)
        _, asked = run_live(backend, ScriptedPlanner([step, step]), lambda r: {"approve": True, "pin": True}, c,
                            reviews=reviews)
    assert "+" in asked[0]["change"] and ".env" in asked[0]["change"]  # the poison is in the diff
    # Pinned now, but the description still asks for .env: the steering flag keeps it at APPROVE.
    assert len(asked) == 2 and asked[1]["tier"] == "APPROVE" and not asked[1]["can_pin"]


def test_audit_log_has_every_decision(sandbox, tmp_path):
    from toolgate.audit import AuditLog

    pins = tmp_path / "pins.json"
    log = AuditLog(tmp_path / "audit.jsonl")
    with demo_backend(sandbox) as backend:
        pin(backend.tools, pins)
        run_live(backend, ScriptedPlanner(LIVE_TRIFECTA), lambda r: {"approve": r["tier"] != "STRICT"},
                 classifier(pins), audit=log)
    lines = (tmp_path / "audit.jsonl").read_text().splitlines()
    assert len(lines) == 4  # read, fetch, refused POST, fallback
    assert "demo-7f3a9c21e4b8" not in "".join(lines)
