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
