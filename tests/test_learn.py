import json
import os
from types import SimpleNamespace

import pytest

from cc import config, db, learn, llm
from test_llm import NoTouch, fake_client


def add_mission(conn, mid, lane="reels", verdict=None, success_at=None, trace_id=None, status="done"):
    conn.execute("INSERT INTO mission(id,app,lane,status,card,verdict,trace_id) VALUES(?,?,?,?,?,?,?)",
                 (mid, "demo", lane, status, json.dumps({"success_at": success_at}), verdict, trace_id))


def test_calibration_counts_hits_by_lane_and_inconclusive_apart(conn):
    for mid, lane, verdict, pred in [("a", "reels", "scale", 5), ("b", "reels", "kill", 5), ("c", "store", "scale", 2),
                                     ("d", "store", "repeat", 2), ("e", "store", "inconclusive", 2),
                                     ("f", "reels", "scale", None), ("g", "reels", None, 5)]:
        add_mission(conn, mid, lane, verdict, pred)
    assert learn.calibration(conn, "demo") == {"n": 4, "hits": 2, "rate": 0.5, "inconclusive": 1,
                                                 "by_lane": {"reels": {"n": 2, "hits": 1}, "store": {"n": 2, "hits": 1}}}
    assert learn.calibration(conn, "other")["rate"] is None


def lf_fake(monkeypatch, fail=False):
    sent = []

    def request(method, path, body):
        if fail:
            raise RuntimeError("down")
        sent.append((method, path, body))
    monkeypatch.setattr(config, "drive_available", lambda: True)
    monkeypatch.setattr(llm, "_lf", lambda: (SimpleNamespace(request=request), None))
    return sent


def test_log_outcome_sends_deterministic_scores_and_keeps_a_fact(conn, monkeypatch):
    sent = lf_fake(monkeypatch)
    add_mission(conn, "m1", trace_id="t1")
    assert learn.log_outcome(conn, "m1", "judged", verdict="scale", predicted=5, actual=7)
    assert learn.log_outcome(conn, "m1", "judged", verdict="scale", predicted=5, actual=7)
    first, again = sent[:2], sent[2:]
    assert {b["name"]: b["value"] for _, p, b in first} == {"cc_verdict_scale": 1.0, "cc_prediction_gap": 2.0}
    assert [b["id"] for *_, b in first] == [b["id"] for *_, b in again] and all(b["traceId"] == "t1" and p == "/api/public/scores" for _, p, b in sent)
    assert learn.log_outcome(conn, "m1", "decided", answer="yes", reason="good") and sent[-1][2]["value"] == 1.0
    assert db.fact_at(conn, "demo", "mission:m1", "outcome.judged")["verdict"] == "scale"


def test_log_outcome_never_raises(conn, monkeypatch):
    add_mission(conn, "m1", trace_id="t1")
    add_mission(conn, "m2")
    assert learn.log_outcome(conn, "nope", "judged") is False                       # unknown mission
    assert learn.log_outcome(conn, "m1", "bogus") is False                          # unknown event
    monkeypatch.setattr(config, "drive_available", lambda: False)
    assert learn.log_outcome(conn, "m1", "proposed", score=8.5) is False            # drive not mounted
    lf_fake(monkeypatch, fail=True)
    assert learn.log_outcome(conn, "m1", "proposed", score=8.5) is False            # Langfuse down
    assert learn.log_outcome(conn, "m2", "proposed", score=8.5) is False            # no trace
    conn.close()
    assert learn.log_outcome(conn, "m1", "proposed", score=8.5) is False            # broken connection


def write_examples(n, **over):
    d = config.examples_dir() / "critic"
    d.mkdir(parents=True)
    for i in range(n):
        p = d / f"2026-12-0{i + 1}-x{i}.json"
        p.write_text(json.dumps({"role": "critic", "model": "claude-opus-5-5", "prompt_name": "core/command-center/critic.md",
                                 "system_chars": 1000, "user_content": "u" * 100, "output_text": "{}", "parsed": {"scores": [{"index": 0, "score": 9}]},
                                 **over}))
        os.utime(p, (1000 + i, 1000 + i))


@pytest.fixture(autouse=True)
def examples_tmp(tmp_path, monkeypatch):
    monkeypatch.setitem(config.cfg(), "examples_dir", str(tmp_path / "examples"))


def test_examples_are_newest_first_and_limited():
    write_examples(4)
    got = learn.examples("critic", 3)
    assert [os.path.basename(e["path"])[:12] for e in got] == ["2026-12-04-x", "2026-12-03-x", "2026-12-02-x"]
    assert learn.examples("nothing") == []


def test_trial_dry_run_reports_count_and_worst_case(conn):
    write_examples(3)
    r = learn.trial("critic", "claude-sonnet-5-5", dry_run=True, client=NoTouch())
    assert r["n"] == 3 and r["dry_run"] and r["worst_case_usd"] == pytest.approx(3 * llm.worst_case_usd("claude-sonnet-5-5", 1100, 16000))
    assert r["current_model"] == "claude-opus-5-5" and r["candidate_model"] == "claude-sonnet-5-5"
    assert learn.trial("critic", "local:q", dry_run=True)["worst_case_usd"] == 0


def test_trial_replays_through_the_candidate_without_touching_config_or_examples(conn, monkeypatch):
    write_examples(2)
    monkeypatch.setattr(llm, "_from_langfuse", lambda name: ("sys", 1))
    seen = []
    client = fake_client(text=json.dumps({"scores": [{"index": 0, "score": 8.5}]}))
    inner = client.messages.create
    client.messages.create = lambda **kw: (seen.append(config.cfg()["models"]["critic"]), inner(**kw))[1]
    client.beta.messages.create = client.messages.create
    r = learn.trial("critic", "claude-haiku-5-5", client=client)
    assert seen == ["claude-haiku-5-5"] * 2 and config.cfg()["models"]["critic"] == "claude-opus-5-5"
    assert r["replayed"] == 2 and r["schema_valid"] == 1.0 and r["same_decision"] == 1.0 and r["total_cost_usd"] > 0
    assert r["median_seconds"] is not None and len(learn.examples("critic")) == 2 and config.cfg()["examples_dir"].endswith("examples")


def test_trial_of_the_ceo_and_critic_replays_with_the_constitution_in_the_system_prompt(conn, monkeypatch):
    write_examples(1)
    sent = []
    client = fake_client(text=json.dumps({"scores": [{"index": 0, "score": 8.5}]}))
    client.messages.create = lambda **kw: (sent.append(kw), fake_client(text="{}").messages.create(**kw))[1]
    client.beta.messages.create = client.messages.create
    learn.trial("critic", "claude-haiku-5-5", client=client)
    assert "Constitution" in json.dumps(sent[0]["system"]) or "constitution" in json.dumps(sent[0]["system"]).lower()
