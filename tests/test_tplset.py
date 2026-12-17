import json
import pytest
from fastapi.testclient import TestClient

from cc import config, connections, db, jobs, llm, missions, phase, registry, templates, tplset
from cc.web import create_app


def card(template="retro.weekly", steps=None, run=None, **kw) -> dict:
    steps = steps or [{"type": "a"}, {"type": "b"}, {"type": "c", "publishes": True, "input": {"channel": "ig"}}]
    return {"result": "r", "lane": "system", "why": "w", "steps": steps, "template": template, "publishes": [{"channel": "ig", "count": 1}],
            **({"run": run, "template_version": 1} if run else {}), **kw}


def make(conn, status="waiting", **kw) -> str:
    return missions.create(conn, app="demo", lane="system", title="t", card=card(**kw), status=status)


def approve(conn, mid):
    missions.decide(conn, mid, "yes", missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])))


def ids(conn, mid):
    return {r["type"]: dict(r) for r in conn.execute("SELECT * FROM job WHERE mission_id=? ORDER BY seq", (mid,))}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No Ollama, and ffmpeg is there: the same on every machine."""
    monkeypatch.setattr(connections, "ollama_tags", lambda: ["gemma4:31b"])
    monkeypatch.setattr(connections, "_which", lambda name: f"/bin/{name}")


# ---- the profile matches the code -----------------------------------------------------------------------------------

def test_every_template_has_a_profile_and_every_step_has_a_handler():
    """In a fresh process: the handlers other tests register and clear would hide what the app really has."""
    import subprocess
    import sys
    code = ("import json; from cc import registry, templates, jobs, tplset, config; registry.load(print); "
            "steps = {s for p in tplset.PROFILE.values() for s in p['steps']}; "
            "print(json.dumps({'no_profile': sorted(set(templates.TEMPLATES) - set(tplset.PROFILE)), 'no_template': sorted(set(tplset.PROFILE) - set(templates.TEMPLATES)), "
            "'no_handler': sorted(steps - set(jobs.types())), 'bad_role': sorted(r for p in tplset.PROFILE.values() for r in p['roles'] if r not in config.cfg()['models'])}))")
    out = subprocess.run([sys.executable, "-c", code], cwd=config.ROOT, capture_output=True, text=True, env={"PYTHONPATH": str(config.ROOT)}, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == {"no_profile": [], "no_template": [], "no_handler": [], "bad_role": []}, out.stdout


# ---- defaults, versions, validation ---------------------------------------------------------------------------------

def finished(conn, template, usd, status="done"):
    mid = missions.create(conn, app="demo", lane="system", title="t", card=card(template), status=status)
    db.add_spend(conn, "anthropic", usd, mission_id=mid)
    return mid


def test_claude_default_is_fixed_and_never_grows_with_what_finished_cards_spent(conn):
    """REVIEW R44: the default used to be twice the most a finished card spent, so $5 became $9.60, then $19."""
    assert tplset.defaults("scout.weekly", conn)["claude_max_usd"] == 1.0
    finished(conn, "scout.weekly", 0.72)
    finished(conn, "scout.weekly", 9.0)
    assert tplset.defaults("scout.weekly", conn)["claude_max_usd"] == 1.0
    assert tplset.defaults("product.fix", conn)["claude_max_usd"] == tplset.AGENT_FLOOR
    finished(conn, "product.fix", 4.8)
    finished(conn, "product.fix", 9.5)
    assert tplset.defaults("product.fix", conn)["claude_max_usd"] == tplset.AGENT_FLOOR
    assert tplset.typical(conn, "scout.weekly") == (4.86, 2)
    assert tplset.typical(conn, "reels.daily") == (None, 0)


def test_save_makes_versions_and_says_what_changed(conn):
    assert tplset.current(conn, "reels.daily") == (0, tplset.defaults("reels.daily", conn))
    v1 = tplset.save(conn, "reels.daily", {"retries": 2, "ask_before": ["reels.book"]}, "careful")
    v2 = tplset.save(conn, "reels.daily", {"claude_max_usd": 2.5, "models": {"worker": "claude-haiku-5-5"}})
    assert (v1, v2) == (1, 2)
    version, s = tplset.current(conn, "reels.daily")
    assert version == 2 and s["retries"] == 2 and s["claude_max_usd"] == 2.5 and s["models"] == {"worker": "claude-haiku-5-5"}
    h = tplset.history(conn, "reels.daily")
    assert [x["version"] for x in h] == [2, 1] and h[1]["note"] == "careful"
    assert h[1]["changes"] == ["ask before nothing → Reels book", "retries 3 → 2"]
    assert h[0]["changes"] == ["Claude at most $1.00 → $2.50", "worker model claude-sonnet-5-5 → claude-haiku-5-5"]
    assert tplset.current(conn, "studio.reel")[0] == 0  # another template is untouched


@pytest.mark.parametrize("change,word", [
    ({"speed": 1}, "unknown setting"), ({"retries": 0}, "retries"), ({"retries": 6}, "retries"), ({"retries": True}, "retries"), ({"retries": 2.5}, "retries"),
    ({"claude_max_usd": -1}, "claude_max_usd"), ({"claude_max_usd": 20.5}, "claude_max_usd"), ({"claude_max_usd": "3"}, "claude_max_usd"),
    ({"show_me_first": 1}, "true or false"), ({"ask_before": "reels.book"}, "list"), ({"ask_before": ["nope"]}, "not a step"),
    ({"ask_before": ["reels.result"]}, "not a step"),  # a read-out step is queued by time, not asked about
    ({"models": {"ceo": "claude-haiku-5-5"}}, "no model role"), ({"models": {"worker": "gpt-9"}}, "not a model"), ({"models": {"worker": "local:nope"}}, "not a model"),
    ({"models": []}, "models must"),
])
def test_save_refuses_a_bad_setting(conn, change, word):
    with pytest.raises(ValueError, match=word):
        tplset.save(conn, "reels.daily", change)
    assert tplset.current(conn, "reels.daily")[0] == 0


def test_save_takes_installed_local_models_and_refuses_nothing_changed(conn):
    tplset.save(conn, "reels.daily", {"models": {"worker": "local:gemma4:31b"}})
    assert tplset.current(conn, "reels.daily")[1]["models"] == {"worker": "local:gemma4:31b"}
    with pytest.raises(ValueError, match="Nothing changed"):
        tplset.save(conn, "reels.daily", {"models": {"worker": "local:gemma4:31b"}})
    tplset.save(conn, "reels.daily", {"models": {"worker": "claude-sonnet-5-5"}})  # the config.yaml model again is no override
    assert tplset.current(conn, "reels.daily")[1]["models"] == {}
    with pytest.raises(ValueError, match="unknown template"):
        tplset.save(conn, "nope.nope", {"retries": 2})
    with pytest.raises(ValueError, match="no model role"):
        tplset.save(conn, "reels.pull", {"models": {"worker": "claude-haiku-5-5"}})  # a template that calls no model


# ---- a finished live run ---------------------------------------------------------------------------------------------

def test_a_finished_live_run_is_a_done_card_with_a_real_publishing_job_done(conn):
    assert tplset.has_live_run(conn, "retro.weekly") is False and tplset.has_live_run(conn, None) is False
    assert tplset.locked(conn, "reels.daily")
    mid = make(conn, "running", template="reels.daily")
    for t, pub, dry in (("a", 0, 0), ("c", 1, 1)):
        jid = jobs.enqueue(conn, t, {}, app="demo", mission_id=mid, idem_key=f"{mid}{t}", dry_run=bool(dry))
        conn.execute("UPDATE job SET status='done' WHERE id=?", (jid,))
    conn.execute("UPDATE mission SET status='done' WHERE id=?", (mid,))
    assert tplset.has_live_run(conn, "reels.daily") is False  # only a dry run of the publishing step: not live
    conn.execute("UPDATE job SET dry_run=0")
    assert tplset.has_live_run(conn, "reels.daily") is True and tplset.locked(conn, "reels.daily") is None
    conn.execute("UPDATE mission SET status='killed' WHERE id=?", (mid,))
    assert tplset.has_live_run(conn, "reels.daily") is False  # a killed card is not a finished run
    conn.execute("UPDATE mission SET status='done' WHERE id=?", (mid,))
    conn.execute("UPDATE job SET status='failed' WHERE type='c'")
    assert tplset.has_live_run(conn, "reels.daily") is False  # its publishing step did not finish


def test_show_me_first_is_forced_until_a_live_run_and_cannot_be_turned_off(conn):
    # a card of a template that never ran live is previewed, whatever its settings say
    mid = make(conn, run={**tplset.defaults("retro.weekly"), "show_me_first": False})
    approve(conn, mid)
    missions.start(conn, mid)
    assert conn.execute("SELECT pause_reason FROM mission WHERE id=?", (mid,)).fetchone()[0] == "preview"


# ---- cards carry their version ---------------------------------------------------------------------------------------

def draft(template, **kw):
    return templates.Draft(template=template, title="t", why="w", **kw)


def test_build_card_stamps_version_and_run_and_the_signature_covers_them(conn):
    t = templates.Template("t.x", "x", "x", (), lambda c, a, d: missions.Card(result="r", lane="system", why="w", steps=[missions.Step(type="a")]))
    templates.register(t)
    tplset.PROFILE["t.x"] = {"steps": ("a",), "roles": (), "needs": ()}
    try:
        c0 = templates.build_card(conn, "demo", draft("t.x"))
        assert c0.template_version == 0 and c0.run == tplset.defaults("t.x", conn)
        tplset.save(conn, "t.x", {"retries": 5})
        c1 = templates.build_card(conn, "demo", draft("t.x"))
        assert c1.template_version == 1 and c1.run["retries"] == 5
        assert missions.card_sig(c0.model_dump()) != missions.card_sig(c1.model_dump())  # a yes covers the plan it saw
        assert c0.show_me_first is False
    finally:
        del templates.TEMPLATES["t.x"], tplset.PROFILE["t.x"]


def test_a_question_card_is_not_stamped_and_a_card_without_run_uses_the_defaults(conn):
    registry.load()
    q = templates.build_card(conn, "demo", draft("decision", question="ok?"))
    assert q.run is None and q.template_version is None
    mid = make(conn, "running", template="retro.weekly")  # made before settings existed: no run
    assert missions.card_sig(json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"]))
    assert tplset.mission_run(conn, mid) == tplset.defaults("retro.weekly", conn)
    assert tplset.retries(conn, None) == 3 and tplset.retries(conn, "m_nope") == 3


# ---- the plan step ---------------------------------------------------------------------------------------------------

def test_set_plan_changes_the_signature_and_says_so(conn, monkeypatch):
    monkeypatch.setattr(connections, "_has_key", lambda name: True)
    mid = make(conn, template="reels.daily", run=tplset.defaults("reels.daily"), steps=[{"type": "reels.write"}, {"type": "reels.book"}])
    before = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])
    sig0 = missions.card_sig(before)
    out = missions.set_plan(conn, mid, {"retries": 2, "ask_before": ["reels.book"]})
    assert out["run"]["retries"] == 2 and out["run"]["ask_before"] == ["reels.book"] and out["template_version"] == 1
    row = conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    assert row["card_sig"] == missions.card_sig(json.loads(row["card"])) != sig0
    with pytest.raises(ValueError, match="changed since"):
        missions.decide(conn, mid, "yes", sig0)  # the old yes is void
    ev = conn.execute("SELECT kind, text FROM run_event WHERE mission_id=? ORDER BY id DESC", (mid,)).fetchone()
    assert tuple(ev) == ("you", "You changed the plan: ask before nothing → Reels book; retries 3 → 2")
    missions.decide(conn, mid, "yes", row["card_sig"])


def test_set_plan_only_on_a_waiting_card_and_validates(conn):
    mid = make(conn, run=tplset.defaults("retro.weekly"))
    with pytest.raises(ValueError, match="retries"):
        missions.set_plan(conn, mid, {"retries": 9})
    with pytest.raises(ValueError, match="unknown setting"):
        missions.set_plan(conn, mid, {"buys": []})
    with pytest.raises(KeyError):
        missions.set_plan(conn, "m_nope", {"retries": 2})
    q = missions.create(conn, app="demo", lane="decision", title="q", card={"result": "r", "lane": "decision", "why": "w", "steps": [], "question": "ok?"})
    with pytest.raises(ValueError, match="question"):
        missions.set_plan(conn, q, {"retries": 2})
    approve(conn, mid)
    with pytest.raises(ValueError, match="approved"):
        missions.set_plan(conn, mid, {"retries": 2})


# ---- ask before a step -----------------------------------------------------------------------------------------------

def test_ask_before_stops_before_that_step_and_resume_carries_on(conn):
    mid = make(conn, run={**tplset.defaults("retro.weekly"), "ask_before": ["b"]})
    approve(conn, mid)
    missions.start(conn, mid)
    m = conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone()
    assert tuple(m) == ("paused", "ask: b")
    j = ids(conn, mid)
    assert (j["a"]["status"], j["b"]["status"], j["c"]["status"]) == ("queued", "paused", "paused")
    assert "go: ask: b" in j["b"]["error"]
    assert missions.authorize(conn, conn.execute("SELECT * FROM job WHERE id=?", (j["a"]["id"],)).fetchone())[0] is True  # the work before it runs
    ph = phase.of(conn, conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone())
    assert ph["phase"] == "ready"  # step a still has to run: not yet the owner's turn
    conn.execute("UPDATE job SET status='done' WHERE id=?", (j["a"]["id"],))
    ph = phase.of(conn, conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone())
    assert (ph["phase"], ph["need"], ph["step"]) == ("you", "go", "b")
    missions.resume(conn, mid)  # one Go releases only up to the next hold: the first-run preview of the publishing step stays
    j = ids(conn, mid)
    assert (j["b"]["status"], j["c"]["status"]) == ("queued", "paused") and j["c"]["error"] == "waiting for preview"
    assert tuple(conn.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone()) == ("paused", "preview")
    conn.execute("UPDATE job SET status='done' WHERE id=?", (j["b"]["id"],))
    missions.resume(conn, mid)  # the second Go
    j = ids(conn, mid)
    assert j["c"]["status"] == "queued"
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "running"


def test_ask_before_a_step_that_is_not_on_the_card_changes_nothing(conn):
    mid = make(conn, run={**tplset.defaults("retro.weekly"), "ask_before": ["zzz"]})
    approve(conn, mid)
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "approved"
    missions.start(conn, mid)
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] in ("running", "paused")


def test_ask_before_stops_again_on_the_next_day(conn):
    steps = [{"type": "a"}, {"type": "b"}]
    mid = make(conn, steps=steps, days=2, publishes=[], run={**tplset.defaults("retro.weekly"), "ask_before": ["b"]})
    approve(conn, mid)
    missions.start(conn, mid)
    conn.execute("UPDATE job SET status='done', created_at='2020-01-01T00:00:00Z'")
    missions.resume(conn, mid)
    conn.execute("UPDATE job SET status='done'")
    missions.advance(conn, mid, "2030-01-01")
    assert conn.execute("SELECT pause_reason FROM mission WHERE id=?", (mid,)).fetchone()[0] == "ask: b"


# ---- tries -----------------------------------------------------------------------------------------------------------

def test_retries_replace_the_global_count_in_the_exception_path_and_the_watchdog(conn):
    @jobs.handler("boom")
    def boom(ctx):
        raise RuntimeError(f"limit seen {ctx.config['limits']['job_max_attempts']}")

    mid = make(conn, "running", steps=[{"type": "boom"}], publishes=[], run={**tplset.defaults("retro.weekly"), "retries": 1})
    jid = jobs.enqueue(conn, "boom", {}, app="demo", mission_id=mid)
    jobs.run_due(conn)
    j = conn.execute("SELECT status, attempts, error FROM job WHERE id=?", (jid,)).fetchone()
    assert (j["status"], j["attempts"]) == ("failed", 1) and "limit seen 1" in j["error"]  # one try, then given up (the config says 3)

    mid2 = make(conn, "running", steps=[{"type": "boom"}], publishes=[], run={**tplset.defaults("retro.weekly"), "retries": 5})
    j2 = jobs.enqueue(conn, "boom", {}, app="demo", mission_id=mid2)
    jobs.run_due(conn)
    assert conn.execute("SELECT status FROM job WHERE id=?", (j2,)).fetchone()[0] == "queued"  # five tries: one done, four to go

    stalled = jobs.enqueue(conn, "boom", {}, app="demo", mission_id=mid, idem_key="stalled")
    conn.execute("UPDATE job SET status='running', attempts=0, locked_at='2020-01-01T00:00:00Z', heartbeat_at=NULL WHERE id=?", (stalled,))
    jobs.watchdog(conn)
    assert conn.execute("SELECT status FROM job WHERE id=?", (stalled,)).fetchone()[0] == "failed"  # retries 1: the first stall is the last


# ---- Claude money ----------------------------------------------------------------------------------------------------

def test_claude_max_pauses_before_the_next_job_and_names_the_limit(conn):
    jobs.handler("a", gated=True)(lambda ctx: {})
    mid = make(conn, steps=[{"type": "a"}], publishes=[], run={**tplset.defaults("retro.weekly"), "claude_max_usd": 0.5})
    approve(conn, mid)
    missions.start(conn, mid)
    db.add_spend(conn, "anthropic", 0.49, mission_id=mid)
    assert jobs.run_due(conn)[0]["status"] == "done"  # still under the limit
    jid = jobs.enqueue(conn, "a", {}, app="demo", mission_id=mid, idem_key="second")
    db.add_spend(conn, "anthropic", 0.02, mission_id=mid)
    assert jobs.run_due(conn)[0]["status"] == "paused"
    m = conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    assert m["status"] == "paused" and m["pause_reason"] == "Claude limit: this card has spent $0.51 of its $0.50 maximum"
    ph = phase.of(conn, m)
    assert (ph["phase"], ph["need"]) == ("you", "limit")
    with pytest.raises(ValueError, match="Resume does not refill"):  # REVIEW R44: no new allowance from a Resume
        missions.resume(conn, mid)
    missions.raise_limit(conn, mid, 2.0)  # the owner raises this card's limit on purpose
    assert jobs.run_due(conn)[0]["status"] == "done"
    assert conn.execute("SELECT status FROM job WHERE id=?", (jid,)).fetchone()[0] == "done"


def test_claude_max_zero_allows_work_that_costs_nothing_and_a_card_without_settings_is_unchanged(conn):
    jobs.handler("a", gated=True)(lambda ctx: {})
    mid = make(conn, steps=[{"type": "a"}], publishes=[], run={**tplset.defaults("retro.weekly"), "claude_max_usd": 0})
    approve(conn, mid)
    missions.start(conn, mid)
    assert jobs.run_due(conn)[0]["status"] == "done"
    plain = missions.create(conn, app="demo", lane="x", title="t", card={"result": "r", "lane": "x", "why": "w", "steps": [{"type": "a"}]})
    approve(conn, plain)
    missions.start(conn, plain)
    db.add_spend(conn, "anthropic", 5, mission_id=plain)  # no template, no run: only the monthly cap governs it
    assert jobs.run_due(conn)[0]["status"] == "done"


def test_the_monthly_cap_still_stops_a_card_whatever_its_own_maximum(conn, monkeypatch):
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic": 1})
    db.add_spend(conn, "anthropic", 1, label="earlier")
    with pytest.raises(llm.CapExceeded):
        llm._gate(conn, "claude-sonnet-5-5", 100, 100)  # the gate does not read the card's maximum, so a larger one overrides nothing


# ---- models ----------------------------------------------------------------------------------------------------------

def test_model_override_is_set_for_the_handler_and_reset_after_even_on_error(conn):
    seen = []

    @jobs.handler("ask")
    def ask(ctx):
        seen.append(llm._setup(conn, "worker", None, "p")[0])
        if ctx.input.get("boom"):
            raise RuntimeError("x")

    run = {**tplset.defaults("retro.weekly"), "models": {"worker": "claude-haiku-5-5"}}
    mid = make(conn, "running", steps=[{"type": "ask"}], publishes=[], run=run)
    plain = make(conn, "running", steps=[{"type": "ask"}], publishes=[], template="retro.weekly")
    jobs.enqueue(conn, "ask", {}, app="demo", mission_id=mid)
    jobs.enqueue(conn, "ask", {"boom": 1}, app="demo", mission_id=mid, idem_key="boom")
    jobs.enqueue(conn, "ask", {}, app="demo", mission_id=plain, idem_key="plain")
    jobs.run_due(conn)
    assert seen == ["claude-haiku-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"]  # the third card has no override
    assert llm.MODELS.get() == {} and llm._setup(conn, "worker", None, "p")[0] == "claude-sonnet-5-5"


# ---- the API ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def web(conn, tmp_path, monkeypatch):
    monkeypatch.setitem(config.cfg(), "drive_root", str(tmp_path / "drive"))
    (tmp_path / "drive" / "store").mkdir(parents=True)
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    token = (config.db_path().parent / "web.token").read_text().strip()
    return client, {"X-CC-Token": token, "Origin": f"http://127.0.0.1:{config.cfg()['port']}"}


def test_templates_api_lists_every_template_with_settings_history_and_needs(conn, web):
    client, auth = web
    r = client.get("/api/v1/templates")
    assert r.status_code == 200
    rows = {t["id"]: t for t in r.json()}
    assert set(rows) >= {"decision", "reels.daily", "studio.reel", "retro.weekly", "web.sitemap"}
    t = rows["studio.reel"]
    assert set(t) == {"id", "key", "name", "what", "covers", "version", "settings", "defaults", "locked", "locked_why", "steps", "askable", "roles", "model_choices",
                      "connections", "history", "cards", "flow", "counts", "recent", "agent_capable", "prompts"}
    assert t["version"] == 0 and t["settings"]["show_me_first"] is True and t["locked"] is True and t["roles"] == [{"role": "worker", "default": "claude-sonnet-5-5"}]
    assert "studio.book" in t["askable"] and "reels.result" not in t["askable"] and "reels.result" in t["steps"]
    assert {c["id"] for c in t["connections"]} >= {"claude-sonnet-5-5", "ffmpeg", "POSTIZ_API_KEY", "CARTESIA_API_KEY"}
    assert rows["decision"]["steps"] == [] and rows["decision"]["locked"] is False

    r = client.post("/api/templates/studio.reel", json={"settings": {"retries": 2}, "note": "fewer"}, headers=auth)
    assert r.status_code == 200 and r.json()["version"] == 1 and r.json()["template"]["settings"]["retries"] == 2
    again = {t["id"]: t for t in client.get("/api/v1/templates").json()}["studio.reel"]
    assert again["version"] == 1 and again["history"] == [{"version": 1, "at": again["history"][0]["at"], "note": "fewer", "changes": ["retries 3 → 2"]}]

    assert client.post("/api/templates/studio.reel", json={"settings": {"retries": 99}}, headers=auth).status_code == 422
    assert client.post("/api/templates/studio.reel", json={"settings": {"retries": 2}}, headers=auth).status_code == 422  # nothing changed
    assert client.post("/api/templates/nope", json={"settings": {}}, headers=auth).status_code == 404
    assert client.post("/api/templates/studio.reel", json={"settings": {"retries": 3}}).status_code == 403  # a POST needs the token


def test_plan_api_changes_the_card_and_the_queue_shows_quote_preflight_and_run(conn, web):
    client, auth = web
    mid = make(conn, run={**tplset.defaults("retro.weekly"), "claude_max_usd": 1.0}, buys=[{"provider": "apify", "what": "w", "why": "y", "unit_price": "$1", "max_usd": 0.5}])
    [w] = [c for c in client.get("/api/v1/queue").json()["waiting"] if c["id"] == mid]
    assert set(w) >= {"preflight", "quote", "template_version", "run"}
    assert w["preflight"]["ok"] is True and w["preflight"]["items"][0] == {"name": "Stop switch is off", "ok": True, "fix": ""}
    assert w["quote"] == {"claude_max_usd": 1.0, "buys_max_usd": 0.5, "total_max_usd": 1.5, "typical_usd": None, "typical_n": 0}
    assert w["run"]["retries"] == 3 and w["template_version"] == 1
    r = client.post(f"/api/missions/{mid}/plan", json={"run": {"retries": 2, "claude_max_usd": 2}}, headers=auth)
    assert r.status_code == 200 and r.json()["card"]["run"]["retries"] == 2 and r.json()["card"]["quote"]["claude_max_usd"] == 2.0
    assert r.json()["card"]["signature"] != w["signature"]
    assert client.post(f"/api/missions/{mid}/decide", json={"action": "yes", "sig": w["signature"]}, headers=auth).status_code == 409  # the old signature
    assert client.post(f"/api/missions/{mid}/decide", json={"action": "yes", "sig": r.json()["card"]["signature"]}, headers=auth).status_code == 200
    assert client.post(f"/api/missions/{mid}/plan", json={"run": {"retries": 3}}, headers=auth).status_code == 409  # no longer waiting
    assert client.post("/api/missions/m_nope/plan", json={"run": {}}, headers=auth).status_code == 404
    bad = make(conn, run=tplset.defaults("retro.weekly"))
    assert client.post(f"/api/missions/{bad}/plan", json={"run": {"retries": 0}}, headers=auth).status_code == 409
    assert client.post(f"/api/missions/{bad}/plan", json={"run": {"retries": 2}}).status_code == 403


def test_the_quote_says_what_cards_of_the_kind_spent(conn):
    finished(conn, "retro.weekly", 0.2)
    finished(conn, "retro.weekly", 0.4)
    q = tplset.quote(conn, card("retro.weekly"))
    assert q["typical_usd"] == 0.3 and q["typical_n"] == 2 and q["claude_max_usd"] == 1.0
    q = tplset.quote(conn, {"result": "r", "lane": "decision", "why": "w", "steps": [], "question": "ok?", "template": "decision"})
    assert q == {"claude_max_usd": 0.0, "buys_max_usd": 0.0, "total_max_usd": 0.0, "typical_usd": None, "typical_n": 0}


# ---- template key, name and code flow ---------------------------------------------------------------------------------

def _fresh(code: str):
    """Run `code` in a fresh process with every module registered: the handlers other tests register and clear would hide the real ones."""
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-c", "import json; from cc import registry, tplset, jobs; registry.load(print)\n" + code], cwd=config.ROOT,
                         capture_output=True, text=True, env={"PYTHONPATH": str(config.ROOT)}, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_flow_comes_from_the_registry_and_the_profile():
    flows = _fresh("print(json.dumps({t: tplset.flow(t) for t in tplset.PROFILE} | {'_gated': {k: v[1] for k, v in jobs._HANDLERS.items()}, "
                   "'_ask': tplset.flow('reels.daily', {'ask_before': ['reels.render']}, preview=True)}))")
    gated, ask = flows.pop("_gated"), {f["type"]: f for f in flows.pop("_ask")}
    for tid, p in tplset.PROFILE.items():  # every step of every template is listed, in order, and the code location is real
        flow = flows[tid]
        assert [f["type"] for f in flow] == list(p["steps"]) and [f["order"] for f in flow] == list(range(1, len(flow) + 1))
        for f in flow:
            assert f["code"] and f["code"]["file"].startswith("cc/") and f["code"]["line"] > 0 and f["what"] and f["when"]
            src = (config.ROOT / f["code"]["file"]).read_text().splitlines()[f["code"]["line"] - 1]
            assert src.lstrip().startswith("def ") and f["code"]["function"] in src
            assert f["gated"] is gated[f["type"]]
    reels = ask
    assert reels["reels.book"]["publishes"] and reels["reels.book"]["stops_for_you"] == "show me first" and reels["reels.book"]["when"] == "each day of the card"
    assert reels["reels.render"]["stops_for_you"] == "ask before" and reels["reels.write"]["stops_for_you"] is None
    assert reels["reels.measure"]["when"] == "at 24 h, 72 h and 7 days after the last post" and reels["reels.result"]["when"].startswith("once, ")
    assert reels["reels.write"]["roles"] == ["worker"] and reels["reels.book"]["connections"] == ["POSTIZ_API_KEY"] and "ffmpeg" in reels["reels.render"]["connections"]
    hand = flows["product.experiment"][0]
    assert hand["type"] == "product.handoff" and hand["stops_for_you"] == "needs a Claude session" and not hand["publishes"]
    assert flows["decision"] == []


def test_a_step_without_a_handler_is_still_listed(monkeypatch):
    monkeypatch.setattr(jobs, "_HANDLERS", {})
    f = {s["type"]: s for s in tplset.flow("reels.daily")}["reels.render"]
    assert f["code"] is None and f["gated"] is False and "No handler" in f["what"]


def test_publishing_steps_match_the_builders():
    import re
    src = "".join(p.read_text() for p in (config.ROOT / "cc").glob("*.py") if p.name != "tplset.py")
    assert set(re.findall(r'Step\(type="([a-z_.]+)"[^\n]*publishes=True', src)) == set(tplset.PUBLISHES)


def test_templates_api_has_key_name_flow_counts_and_recent(conn, web):
    client, _ = web
    a = make(conn, status="waiting", template="reels.daily")
    b = make(conn, status="done", template="reels.daily")
    missions.create(conn, app="demo", lane="decision", title="q", card={"result": "q", "lane": "decision", "why": "w", "steps": [], "question": "ok?", "template": "decision"})
    rows = {t["id"]: t for t in client.get("/api/v1/templates").json()}
    t = rows["reels.daily"]
    assert t["key"] == "reels.daily" and t["name"] == "Reels, daily" and rows["product.experiment"]["name"] == "Product experiment" and rows["web.sitemap"]["name"] == "Site sitemap PR"
    assert [f["type"] for f in t["flow"]] == t["steps"] and set(t["flow"][0]) == {"order", "type", "label", "what", "code", "gated", "publishes", "when", "roles", "connections", "stops_for_you"}
    assert set(t["counts"]) == {"waiting", "ready", "running", "blocked", "results", "done"} and t["counts"]["done"] == 1 and sum(t["counts"].values()) == 2
    assert {r["mission_id"] for r in t["recent"]} == {a, b} and set(t["recent"][0]) == {"mission_id", "title", "phase", "at"}
    assert rows["decision"]["counts"]["waiting"] == 1 and rows["studio.reel"]["recent"] == []


def test_recent_keeps_the_newest_ten(conn):
    for _ in range(12):
        make(conn, status="done", template="reels.daily")
    e = tplset.card_counts(conn)["reels.daily"]
    assert len(e["recent"]) == 10 and e["counts"]["done"] == 12


# ---- every card has a template key ------------------------------------------------------------------------------------

def test_create_stores_the_key_and_the_queue_and_run_show_it(conn, web):
    client, _ = web
    mid = make(conn, template="web.sitemap")
    assert conn.execute("SELECT template, template_inferred FROM mission WHERE id=?", (mid,)).fetchone()[:] == ("web.sitemap", 0)
    q = client.get("/api/v1/queue").json()
    c = next(x for k in ("waiting", "running", "paused") for x in q[k] if x["id"] == mid)
    assert (c["template_key"], c["template_name"], c["template_inferred"]) == ("web.sitemap", "Site sitemap PR", False) and "template_version" in c
    r = client.get(f"/api/v1/runs/{mid}").json()
    assert (r["template_key"], r["template_name"], r["template_inferred"]) == ("web.sitemap", "Site sitemap PR", False) and "template_version" in r


def _raw(conn, card, lane="reels", status="waiting") -> str:
    """A card as an older version of the app stored it: no template column filled."""
    mid = missions.create(conn, app="demo", lane=lane, title="old", card=card, status=status)
    conn.execute("UPDATE mission SET template=NULL, template_inferred=0 WHERE id=?", (mid,))
    return mid


def test_an_inferred_template_and_an_imported_record_are_labelled_in_the_queue(conn, web):
    client, _ = web
    base = {"result": "r", "lane": "reels", "why": "w"}
    step = lambda *types: [{"type": t} for t in types]  # noqa: E731
    named = _raw(conn, {**base, "steps": step("a"), "template": "reels.daily"})
    q_lane = _raw(conn, {**base, "steps": [], "question": "q?"}, lane="decision")
    q_card = _raw(conn, {**base, "steps": [], "question": "q?"}, lane="reels")
    idea = _raw(conn, {**base, "steps": []}, status="idea")
    record = _raw(conn, {**base, "steps": []}, lane="aso", status="waiting")
    one = _raw(conn, {**base, "steps": step("reels.pull")})
    many = _raw(conn, {**base, "steps": step("product.handoff")})  # fits five templates
    odd = _raw(conn, {**base, "steps": step("x.y")})
    wrong = _raw(conn, {**base, "steps": []}, lane="aso", status="done")
    conn.execute("UPDATE mission SET template='decision', template_inferred=0 WHERE id=?", (wrong,))  # written by an earlier, wrong rule
    conn.execute("UPDATE mission SET template='reels.pull', template_inferred=1 WHERE id=?", (one,))  # what the row of a card with no template key can carry
    q = client.get("/api/v1/queue").json()["waiting"]
    c = next(x for x in q if x["id"] == one)
    assert c["template_key"] == "reels.pull" and c["template_inferred"] is True and c["template"] is None and c["template_note"] is None
    assert next(x for x in q if x["id"] == record)["template_note"] == "imported record, made before templates"
    assert next(x for x in q if x["id"] == named)["template_note"] is None
