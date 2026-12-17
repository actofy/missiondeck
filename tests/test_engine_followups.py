from workflow_fixtures import delivered
import json

from cc import api, cli, config, connections, db, missions, phase, worker
from test_missions import approved, make_card, mrow, Step


REAL_HAS_KEY, REAL_PROBE, REAL_FIND = connections._has_key, connections._ollama_probe, connections.find_tool


def test_find_tool_looks_in_the_homebrew_folders(tmp_path, monkeypatch):
    exe = tmp_path / "fftool"
    exe.write_text("#!/bin/sh\n")
    exe.chmod(0o755)
    monkeypatch.setattr(connections.shutil, "which", lambda n: None)
    monkeypatch.setattr(connections, "TOOL_DIRS", ())
    assert REAL_FIND("fftool") is None
    monkeypatch.setattr(connections, "TOOL_DIRS", (str(tmp_path),))
    assert REAL_FIND("fftool") == str(exe)


def test_ollama_api_tells_not_running_from_not_installed(conn, monkeypatch):

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, *a): return json.dumps({"models": [{"name": "gemma4:31b"}]}).encode()

    monkeypatch.setattr(connections.urllib.request, "urlopen", lambda *a, **k: R())
    assert REAL_PROBE() == (True, ["gemma4:31b"])

    def down(*a, **k):
        raise OSError("refused")
    monkeypatch.setattr(connections.urllib.request, "urlopen", down)
    monkeypatch.setattr(connections, "_which", lambda n: None)
    assert REAL_PROBE() == (False, None)
    monkeypatch.setattr(connections, "_which", lambda n: "/x/ollama")
    monkeypatch.setattr(connections.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert REAL_PROBE() == (True, None)


def test_local_model_notes_and_the_switch(conn, monkeypatch):
    monkeypatch.setattr(connections, "ollama_tags", lambda: ["gemma4:31b"])
    monkeypatch.setitem(config.cfg(), "local", {"enabled": False})
    row = {r["id"]: r for r in connections.listing(conn)}["local:gemma4:31b"]
    assert row["state"] == "locked" and "local.enabled" in row["note"] and "switch them on" in row["note"]
    monkeypatch.setattr(connections, "ollama_tags", lambda: None)
    monkeypatch.setattr(connections, "_which", lambda n: None)
    row = {r["id"]: r for r in connections.listing(conn)}["local:gemma4:31b"]
    assert row["state"] == "missing" and "not installed" in row["note"]
    monkeypatch.setattr(connections, "_which", lambda n: "/x/ollama")
    row = {r["id"]: r for r in connections.listing(conn)}["local:gemma4:31b"]
    assert row["note"] == "Ollama is not running"


def test_real_key_names_and_file_keys(conn, tmp_path, monkeypatch):
    for k in ("ASC_KEY_ID", "ASC_ISSUER_ID", "ASC_KEY_PATH", "PLAY_JSON_KEY_PATH", "PLAY_PACKAGE_NAME", "APPLE_ADS_CLIENT_ID", "APPLE_ADS_TEAM_ID",
              "APPLE_ADS_KEY_ID", "APPLE_ADS_ORG_ID", "APPLE_ADS_PRIVATE_KEY_PATH", "META_ADS_TOKEN", "META_ACCESS_TOKEN"):
        assert k in connections.KEYS
    assert "ASC_KEY" not in connections.KEYS and "PLAY_JSON_KEY" not in connections.KEYS
    key = tmp_path / "AuthKey.p8"
    key.write_text("secret-body")
    env = tmp_path / "env"
    env.write_text(f"ASC_KEY_PATH={key}\nPLAY_JSON_KEY_PATH={tmp_path}/gone.json\nASC_KEY_ID=ABC\n")
    monkeypatch.setitem(config.cfg(), "env_file", str(env))
    assert REAL_HAS_KEY("ASC_KEY_PATH") and not REAL_HAS_KEY("PLAY_JSON_KEY_PATH") and REAL_HAS_KEY("ASC_KEY_ID")
    assert "secret-body" not in json.dumps(connections.listing(conn))


def fill(conn, monkeypatch):
    monkeypatch.setitem(config.cfg()["limits"], "running_missions", 1)
    a, b = approved(conn, make_card()), approved(conn, make_card(lock_keys=["other"]))
    assert missions.start(conn, a)
    conn.execute("UPDATE mission SET status='running', pause_reason=NULL WHERE id=?", (a,))  # past its first look
    assert missions.start(conn, b) == [] and missions.waits_for_slot(mrow(conn, b)["pause_reason"])
    return a, b


def test_a_full_limit_still_takes_the_yes_and_shows_ready(conn, monkeypatch):
    a, b = fill(conn, monkeypatch)
    m = dict(mrow(conn, b))
    m["card"] = json.loads(m["card"])
    ph = phase.of(conn, m)
    assert (ph["phase"], ph["need"], ph["why"]) == ("ready", None, "Waits for a running slot: 1 of 1 in use.")


def test_waiting_cards_resume_oldest_first_when_a_slot_frees(conn, monkeypatch):
    a, b = fill(conn, monkeypatch)
    assert missions.resume_waiting(conn) == []  # still full
    delivered(conn,a)
    missions.finish(conn, a, {"summary": "x"})
    assert missions.resume_waiting(conn) == [b]
    assert not missions.waits_for_slot(mrow(conn, b)["pause_reason"])
    assert conn.execute("SELECT 1 FROM run_event WHERE mission_id=? AND kind='resume' AND text='A running slot freed up.'", (b,)).fetchone()


def test_worker_and_tick_resume_waiting_cards(conn, monkeypatch):
    a, b = fill(conn, monkeypatch)
    delivered(conn,a)
    missions.finish(conn, a, {"summary": "x"})
    worker.loop_once(conn)
    assert mrow(conn, b)["status"] in ("running", "paused") and not missions.waits_for_slot(mrow(conn, b)["pause_reason"])


def test_queue_and_runs_carry_the_template_id(conn):
    mid = missions.propose(conn, app="demo", card=make_card(template="seo.page", steps=[Step(type="write")], publishes=[], checks=[]))
    q = api.queue(conn, "demo")
    assert [c["template"] for c in q["running"] + q["waiting"] + q["paused"] if c["id"] == mid] == ["seo.page"]
    assert api.runs(conn, mid)["template"] == "seo.page"
    plain = missions.propose(conn, app="demo", card=make_card(lock_keys=["z"]))
    assert api._card(conn, {**dict(mrow(conn, plain)), "card": json.loads(mrow(conn, plain)["card"]), "critic": None}, None)["template"] is None
