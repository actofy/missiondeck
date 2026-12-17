import json
from datetime import timedelta

from fastapi.testclient import TestClient

from cc import api, config, db, judge, learn_view
from cc.web import create_app


def mission(conn, mid, lane="reels", template="reels.daily", status="done", verdict=None, result=None, updated="2026-12-01T00:00:00Z", card=None):
    c = {"template": template, "steps": [], **(card or {})}
    conn.execute("INSERT INTO mission(id,app,lane,status,card,verdict,result,title,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                 (mid, "demo", lane, status, json.dumps(c), verdict, json.dumps(result) if result else None, f"T {mid}", updated))


def test_unknown_mission_is_none_and_404(conn):
    assert learn_view.view(conn, "nope") is None
    assert api.learn(conn, "nope") is None
    conn.commit()


def test_reels_card_has_every_field(conn):
    now = db.utcnow()
    mission(conn, "cur", status="running")
    mission(conn, "old", verdict="scale", result={"summary": "Good week"}, updated="2026-12-02T00:00:00Z")
    mission(conn, "nope", status="declined", updated="2026-12-03T00:00:00Z")
    mission(conn, "other", template="seo.page", verdict="scale")
    mission(conn, "waiting", status="waiting")
    conn.execute("INSERT INTO rule(id,app,n,text,applies_to,check_kind,active,created_at,updated_at) VALUES('r1','demo',1,'No fake numbers','reels','words',1,'2026-12-01T00:00:00Z','2026-12-01T00:00:00Z'),"
                 "('r2','demo',2,'Off','reels','words',0,'x','x'),('r3','demo',3,'Pages only','pages','words',1,'x','x')")
    db.set_fact(conn, "demo", "benchmark:watch_ratio", "max_s:30", 0.7, db.iso(), "Vendor X: a long note")
    conn.execute("INSERT INTO asset(id,app,kind,tags,status) VALUES('e1','demo','part','{\"part\":\"ending\",\"text\":\"Start free\"}','stored')")
    conn.execute("INSERT INTO asset(id,app,kind,tags,status) VALUES('a1','demo','reel',?,'posted')",
                 (json.dumps({"book": "014", "hook_type": "tension", "spec": {"ending_text": "Start free"}}),))
    conn.execute("INSERT INTO post(id,app,asset_id,channel,posted_at,status) VALUES('p1','demo','a1','instagram',?,'posted')", (db.iso(now - timedelta(days=2)),))
    conn.execute("INSERT INTO spend(at,provider,app,mission_id,label,usd,detail) VALUES(?,?,?,?,?,?,?)",
                 (db.iso(now), "anthropic", "demo", "old", "write", 0.25, json.dumps({"model": "claude-x", "role": "worker"})))
    conn.execute("INSERT INTO spend(at,provider,app,mission_id,label,usd,detail) VALUES(?,?,?,?,?,?,?)",
                 (db.iso(now - timedelta(days=60)), "anthropic", "demo", "old", "write", 9, json.dumps({"model": "claude-x", "role": "worker"})))
    conn.commit()
    out = learn_view.view(conn, "cur")
    assert (out["mission_id"], out["lane"], out["template"]) == ("cur", "reels", "reels.daily")
    kinds = {(r["kind"], r["text"][:12]) for r in out["rules"]}
    assert ("rule", "No fake numb") in kinds and not any("Off" in r["text"] or "Pages only" in r["text"] for r in out["rules"])
    assert any(r["kind"] == "fact" and "0.7" in r["text"] and r["source"] == "Vendor X" for r in out["rules"])
    owner = [r["text"] for r in out["rules"] if r["kind"] == "owner"]
    assert any("Start free" in t for t in owner) and any(f"{config.cfg()['limits']['same_book_gap_days']} days" in t for t in owner)
    assert [r["mission_id"] for r in out["results"]] == ["nope", "old"]
    assert out["results"][1] == {"mission_id": "old", "title": "T old", "verdict": "scale", "summary": "Good week", "at": "2026-12-02T00:00:00Z", "spent_usd": 9.25}
    assert out["results"][0]["verdict"] == "declined"
    assert out["models"] == [{"model": "claude-x", "role": "worker", "calls": 1, "spent_usd": 0.25, "last_at": out["models"][0]["last_at"]}]
    rot = out["rotation"]
    assert rot["books"][0]["book"] == "014" and rot["books"][0]["days_since"] == 2 and rot["books"][0]["rests_until"]
    assert rot["openings"] == [{"type": "tension", "uses_14d": 1}] and rot["endings"] == [{"text": "Start free", "uses_14d": 1}]
    assert out["judge"] is None or set(out["judge"]) == {"state", "correct_pct", "needed_pct", "steady_pct", "pairs", "note"}
    assert out["cadence"] == ["Your yes", "Run", "Deliver", "Read at 24 h", "Read at 72 h", "Read at 7 d", "Verdict", "Memory"]


def test_judge_comes_from_the_stored_exam(conn):
    mission(conn, "cur", status="running")
    exam = {"at": "x", "model": "m", "pairs": 150, "consistent": 0.8867, "correct": 0.5338, "pass_at": 0.6, "min_consistent": 0.7, "min_pairs": 100, "passed": False}
    from cc import market
    model = market.mcfg("demo")["judge"]["model"]
    db.set_setting(conn, judge.EXAM_KEY + model, json.dumps(exam))
    conn.commit()
    j = learn_view.view(conn, "cur")["judge"]
    assert (j["state"], j["correct_pct"], j["needed_pct"], j["steady_pct"], j["pairs"]) == ("off", 53, 60, 89, 150)
    assert "53%" in j["note"] and "60%" in j["note"]


def test_non_reel_card_has_no_rotation_or_judge_and_empty_lists(conn):
    mission(conn, "p", lane="product", template="product.experiment", status="paused",
            card={"steps": [{"type": "product.handoff", "input": {}}]})
    out = learn_view.view(conn, "p")
    assert out["rotation"] is None and out["judge"] is None and out["results"] == [] and out["models"] == []
    assert [r["kind"] for r in out["rules"]] == ["owner", "owner"]
    assert "Merging" in out["rules"][1]["text"] and "first" in out["rules"][0]["text"]
    assert out["cadence"] == ["Your yes", "Run", "Deliver", "Verdict", "Memory"]


def test_cadence_for_other_templates_reads_the_end_steps(conn):
    steps = [{"type": "web.write", "input": {}}, {"type": "web.result", "input": {"when": "end", "after_hours": 72}}]
    mission(conn, "w", lane="seo", template="seo.page", status="waiting", card={"steps": steps})
    assert learn_view.view(conn, "w")["cadence"] == ["Your yes", "Run", "Deliver", "Read after 72 h", "Verdict", "Memory"]


def test_untemplated_card_uses_the_lane(conn):
    mission(conn, "a", lane="decision", template=None, status="waiting")
    mission(conn, "b", lane="decision", template=None, status="rejected", verdict=None)
    mission(conn, "c", lane="decision", template="decision", status="done")
    out = learn_view.view(conn, "a")
    assert out["template"] is None and [r["mission_id"] for r in out["results"]] == ["b"]


def test_route(conn, monkeypatch):
    mission(conn, "cur", status="running")
    conn.commit()
    c = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    assert c.get("/api/v1/learn/none").status_code == 404
    r = c.get("/api/v1/learn/cur")
    assert r.status_code == 200 and set(r.json()) == {"mission_id", "lane", "template", "rules", "results", "models", "rotation", "judge", "cadence"}
