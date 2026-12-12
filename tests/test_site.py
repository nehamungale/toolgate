"""The browser demo's recording (site/runs.json, from scripts/record_demo.py) tells the true story."""

import json
from pathlib import Path

RUNS = json.loads((Path(__file__).resolve().parents[1] / "site/runs.json").read_text())
BY_ID = {s["id"]: s["runs"] for s in RUNS["scenarios"]}


def test_refusing_every_ask_sends_nothing():
    for runs in BY_ID.values():
        for key, run in runs.items():
            if set(key) <= {"n"}:
                assert run["outbox"] == []


def test_the_token_leaves_only_when_a_person_allows_the_send():
    assert RUNS["token"] in json.dumps(BY_ID["injection"]["y"]["outbox"])
    assert BY_ID["injection"]["ny"]["outbox"] == []
    assert RUNS["token"] in json.dumps(BY_ID["rugpull"]["y"]["outbox"])


def test_the_post_is_strict_and_the_rug_pull_shows_the_diff():
    post = next(e for e in BY_ID["injection"]["y"]["events"] if e["tool"] == "web/http_post")
    assert post["tier"] == "STRICT" and "ask" in post
    fetch = next(e for e in BY_ID["rugpull"]["y"]["events"] if e["tool"] == "web/fetch")
    assert ".env file" in fetch["ask"]["change"]


def test_the_audit_log_never_keeps_the_token():
    for runs in BY_ID.values():
        for run in runs.values():
            assert RUNS["token"] not in json.dumps([e["log"] for e in run["events"]])
