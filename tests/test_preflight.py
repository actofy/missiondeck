import json

import pytest

from cc import config, connections, db, missions, openai_api, phase, preflight, tplset

REAL_CAN_CALL = openai_api.can_call  # taken before conftest's machine_is_ready says OpenAI can answer


@pytest.fixture(autouse=True)
def machine(monkeypatch):
    """ffmpeg and the Postiz key are there; nothing else is promised."""
    monkeypatch.setattr(connections, "ollama_tags", lambda: [])
    monkeypatch.setattr(connections, "_which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(connections, "_has_key", lambda name: True)


def card(template="reels.daily", **kw):
    return {"result": "r", "lane": "reels", "why": "w", "template": template, "steps": [{"type": "reels.write"}, {"type": "reels.book", "publishes": True}], **kw}


def make(conn, c=None, status="waiting"):
    return missions.create(conn, app="demo", lane="reels", title="t", card=c or card(), status=status)


def sig(conn, mid):
    return missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"]))


def names(pf):
    return {i["name"]: i for i in pf["items"]}


def test_a_ready_card_passes_with_every_item_listed(conn):
    pf = preflight.check(conn, card())
    assert pf["ok"] is True and all(i["ok"] and i["fix"] == "" for i in pf["items"])
    assert {"Stop switch is off", "ffmpeg", "POSTIZ_API_KEY", "claude-sonnet-5-5", "Claude money left this month", "Room to run"} <= set(names(pf))
    assert preflight.why_not(pf) is None


def test_a_question_has_no_requirements_even_with_everything_off(conn, monkeypatch):
    monkeypatch.setattr(connections, "_has_key", lambda name: False)
    db.set_setting(conn, "stop", "1")
    q = {"result": "r", "lane": "decision", "why": "w", "steps": [], "question": "ok?", "template": "decision"}
    assert preflight.check(conn, q) == {"ok": True, "items": []}
    mid = make(conn, q)
    assert phase.of(conn, conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone())["need"] == "answer"
    assert missions.decide(conn, mid, "yes", sig(conn, mid)) == "approved"


def test_a_missing_tool_names_the_fix(conn, monkeypatch):
    monkeypatch.setattr(connections, "_which", lambda name: None if name == "ffmpeg" else f"/bin/{name}")
    pf = preflight.check(conn, card())
    assert pf["ok"] is False and names(pf)["ffmpeg"] == {"name": "ffmpeg", "ok": False, "fix": "Install it: brew install ffmpeg."}
    assert preflight.why_not(pf) == "ffmpeg: Install it: brew install ffmpeg."


def test_a_missing_key_and_no_other_voice_stands_in(conn, monkeypatch):
    monkeypatch.setattr(connections, "_has_key", lambda name: name not in ("POSTIZ_API_KEY", "CARTESIA_API_KEY"))  # ElevenLabs' key is there
    pf = preflight.check(conn, card("studio.reel"))
    assert names(pf)["POSTIZ_API_KEY"]["ok"] is False and names(pf)["CARTESIA_API_KEY"]["ok"] is False


def test_a_local_model_that_is_off_or_gone_fails(conn, monkeypatch):
    run = {**tplset.defaults("reels.daily"), "models": {"worker": "local:gemma4:31b"}}
    monkeypatch.setattr(connections, "ollama_tags", lambda: ["gemma4:31b"])
    monkeypatch.setitem(config.cfg()["local"], "enabled", False)
    pf = preflight.check(conn, card(run=run))
    assert names(pf)["gemma4:31b"]["ok"] is False and "local.enabled" in names(pf)["gemma4:31b"]["fix"]
    monkeypatch.setitem(config.cfg()["local"], "enabled", True)
    assert preflight.check(conn, card(run=run))["ok"] is True
    monkeypatch.setattr(connections, "ollama_tags", lambda: None)
    pf = preflight.check(conn, card(run=run))
    assert names(pf)["gemma4:31b"]["ok"] is False and pf["ok"] is False
    assert "claude-sonnet-5-5" not in names(pf)  # the card runs on the local model, so it needs no Claude model


def test_the_stop_switch_the_claude_room_and_the_running_room(conn, monkeypatch):
    db.set_setting(conn, "stop", "1")
    assert names(preflight.check(conn, card()))["Stop switch is off"]["ok"] is False
    db.set_setting(conn, "stop", "0")
    run = {**tplset.defaults("reels.daily"), "claude_max_usd": 5}
    db.add_spend(conn, "anthropic", 57)  # the test cap is $60
    pf = preflight.check(conn, card(run=run))
    assert names(pf)["Claude money left this month"]["ok"] is False and "$3.00 is left" in names(pf)["Claude money left this month"]["fix"]
    run["claude_max_usd"] = 2
    assert names(preflight.check(conn, card(run=run)))["Claude money left this month"]["ok"] is True
    monkeypatch.setitem(config.cfg()["limits"], "running_missions", 1)
    make(conn, status="running")
    pf = preflight.check(conn, card())  # a full limit is information, never a failing item
    assert names(pf)["Room to run"]["ok"] is True and "1 of 1" in names(pf)["Room to run"]["info"] and pf["ok"] is True
    no_model = preflight.check(conn, card("reels.pull", steps=[{"type": "reels.pull"}]))
    assert "Claude money left this month" not in names(no_model)  # a template that calls no model needs no Claude room


def test_decide_refuses_a_yes_while_preflight_fails_and_the_queue_says_blocked(conn, monkeypatch):
    monkeypatch.setattr(connections, "_which", lambda name: None)
    mid = make(conn)
    row = conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    ph = phase.of(conn, row)
    assert (ph["phase"], ph["need"]) == ("blocked", None) and ph["why"] == "ffmpeg: Install it: brew install ffmpeg."
    with pytest.raises(ValueError, match="It cannot run yet. ffmpeg: Install it"):
        missions.decide(conn, mid, "yes", sig(conn, mid))
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "waiting"
    assert missions.decide(conn, mid, "no", sig(conn, mid)) == "declined"  # a no is always possible
    monkeypatch.setattr(connections, "_which", lambda name: f"/bin/{name}")
    mid = make(conn)
    assert phase.of(conn, conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone())["need"] == "yes"
    assert missions.decide(conn, mid, "yes", sig(conn, mid)) == "approved"


def test_a_card_that_waits_in_the_queue_carries_its_preflight(conn, monkeypatch):
    from cc import api
    monkeypatch.setattr(connections, "_which", lambda name: None)
    make(conn)
    [w] = api.queue(conn, "demo")["waiting"]
    assert w["phase"] == "blocked" and w["preflight"]["ok"] is False and w["phase_why"].startswith("ffmpeg:")
    assert w["preflight"]["items"][0]["name"] == "Stop switch is off"


def test_a_card_whose_picture_model_the_openai_project_refuses_cannot_be_approved(conn, monkeypatch):
    """The gate before each paid call refuses a model the key's project does not allow; preflight asks the same before the yes, so the card does not
    spend on its script and stop at its first picture."""
    monkeypatch.setattr(openai_api, "can_call", REAL_CAN_CALL)
    monkeypatch.setattr(openai_api, "cap_usd", lambda conn=None: 10.0)
    draw = {"unit": "draw_picture", "model": {"provider": "openai", "model": "gpt-image-2.6-sunburst"}, "params": {"quality": "medium", "size": "1024x1536"}}
    c = card("reels.still", steps=[{"type": "unit.draw_picture", "input": {"step": draw}}, {"type": "reels.book", "publishes": True}])
    item = names(preflight.check(conn, c, "demo"))["OpenAI gpt-image-2.6-sunburst"]
    assert not item["ok"] and "not allowed by the OpenAI project" in item["fix"]
    mid = make(conn, c)
    with pytest.raises(ValueError, match="It cannot run yet. OpenAI gpt-image-2.6-sunburst"):
        missions.decide(conn, mid, "yes", sig(conn, mid))
    monkeypatch.setattr(openai_api, "allowed_models", lambda client=None, refresh=False: ["gpt-image-2.6-sunburst"])
    assert names(preflight.check(conn, c, "demo"))["OpenAI gpt-image-2.6-sunburst"]["ok"]
