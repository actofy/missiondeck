import base64
import json

import httpx
import pytest

from cc import api, config, connections, db, images, llm, openai_api, pricing, search, tplset

PRICES = {"text": {"gpt-5.4-mini": [0.75, 0.075, 4.5], "gpt-4o-mini": [0.15, 0.075, 0.6], "unlisted-ok": [1, 1, 1]},
          "web_search_per_call_usd": 0.01, "image": {"gpt-image-2": [5.0, 8.0, 30.0]}, "worst_output_tokens": {"low": 1000, "high": 8000}}
REAL_LIST = openai_api.allowed_models
KEY = "sk-proj-test-0123456789abcdef"


@pytest.fixture
def oa(conn, monkeypatch):
    cfg = config.cfg()
    monkeypatch.setitem(cfg, "caps_monthly_usd", {"anthropic": 60, "openai": 5})
    monkeypatch.setitem(pricing.RATES, "openai", {**pricing.RATES["openai"], **PRICES})
    with open(cfg["env_file"], "a") as f:
        f.write(f"OPENAI_API_KEY={KEY}\n")
    allowed = ["gpt-5.4-mini", "gpt-4o-mini", "gpt-image-2", "not-priced"]
    monkeypatch.setattr(openai_api, "allowed_models", lambda client=None, refresh=False: list(allowed))
    return allowed


def client(handler, calls=None):
    def h(r):
        if calls is not None:
            calls.append((r.method, r.url.path, r.headers.get("authorization")))
        return handler(r)
    return httpx.Client(transport=httpx.MockTransport(h))


def text_reply(text="Hello", search=0, usage=None):
    out = [{"type": "web_search_call"}] * search + [{"type": "message", "content": [{"type": "output_text", "text": text, "annotations": [{"url": "https://a.test/x", "title": "A"}]}]}]
    return httpx.Response(200, json={"status": "completed", "output": out, "usage": usage or {"input_tokens": 1000, "output_tokens": 500, "input_tokens_details": {"cached_tokens": 200}}})


def test_the_model_list_is_free_cached_and_empty_means_none(conn, monkeypatch):
    monkeypatch.setattr(openai_api, "allowed_models", REAL_LIST)  # the real list function; conftest stubs it
    openai_api.forget()
    with open(config.cfg()["env_file"], "a") as f:
        f.write(f"OPENAI_API_KEY={KEY}\n")
    calls = []
    c = client(lambda r: httpx.Response(200, json={"object": "list", "data": []}), calls)
    assert openai_api.allowed_models(c) == [] and openai_api.allowed_models(c) == [] and len(calls) == 1 and calls[0][:2] == ("GET", "/v1/models")
    openai_api.forget()
    c = client(lambda r: httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]}))
    assert openai_api.allowed_models(c) == ["a", "b"]
    openai_api.forget()
    assert openai_api.allowed_models(client(lambda r: httpx.Response(401, json={}))) == [] and "could not read" in openai_api.models_error()
    openai_api.forget()


def test_a_model_allowed_after_the_list_was_kept_counts_at_once(conn, monkeypatch):
    """The list is kept 10 minutes, but a model missing from it is asked about again: allowing it in the dashboard counts at once."""
    monkeypatch.setattr(openai_api, "allowed_models", REAL_LIST)
    monkeypatch.setitem(pricing.RATES, "openai", {**pricing.RATES["openai"], **PRICES})
    openai_api.forget()
    with open(config.cfg()["env_file"], "a") as f:
        f.write(f"OPENAI_API_KEY={KEY}\n")
    lists, calls = [[], [{"id": "gpt-image-2"}]], []
    c = client(lambda r: httpx.Response(200, json={"data": lists[min(len(calls) - 1, 1)]}), calls)
    assert openai_api.allowed_models(c) == [] and len(calls) == 1  # the project allowed nothing; the empty list is kept
    assert "not allowed" in openai_api.model_problem("image", "gpt-image-2", c) and len(calls) == 1  # asked again only after RECHECK_S
    monkeypatch.setattr(openai_api, "RECHECK_S", 0)
    assert openai_api.model_problem("image", "gpt-image-2", c) is None and len(calls) == 2  # the owner allowed it: asked again, and it counts
    openai_api.forget()


def test_text_call_is_billed_from_the_price_table_and_the_key_is_not_leaked(conn, oa):
    calls = []
    r = openai_api.respond(conn, "gpt-5.4-mini", user_content="q", web_search=True, app="demo", client=client(lambda r: text_reply(search=2), calls))
    expect = (800 * 0.75 + 200 * 0.075 + 500 * 4.5) / 1e6 + 0.02
    assert r["text"] == "Hello" and r["cited"] == [{"url": "https://a.test/x", "title": "A"}] and r["cost_usd"] == pytest.approx(expect)
    row = conn.execute("SELECT provider, usd, app FROM spend").fetchone()
    assert (row["provider"], row["app"]) == ("openai", "demo") and row["usd"] == pytest.approx(expect)
    assert calls[0][2] == f"Bearer {KEY}" and KEY not in json.dumps(dict(conn.execute("SELECT detail FROM spend").fetchone()))


def test_the_gate_refuses_unpriced_unallowed_over_cap_stopped_and_off(conn, oa, monkeypatch):
    boom = client(lambda r: pytest.fail("no call may be made"))
    with pytest.raises(openai_api.NotAllowed, match="no price"):
        openai_api.respond(conn, "not-priced", user_content="q", client=boom)
    with pytest.raises(openai_api.NotAllowed, match="not allowed by the OpenAI project"):
        openai_api.respond(conn, "unlisted-ok", user_content="q", client=boom)
    with pytest.raises(llm.CapExceeded):
        openai_api.respond(conn, "gpt-5.4-mini", user_content="q", max_tokens=2_000_000, client=boom)
    with pytest.raises(openai_api.RunMax):
        openai_api.respond(conn, "gpt-5.4-mini", user_content="q", max_tokens=1000, max_usd=0.0001, client=boom)
    db.add_spend(conn, "openai", 4.999)
    with pytest.raises(llm.CapExceeded):
        openai_api.respond(conn, "gpt-5.4-mini", user_content="q", client=boom)
    db.set_setting(conn, "stop", "1")
    with pytest.raises(llm.Stopped):
        openai_api.respond(conn, "gpt-5.4-mini", user_content="q", client=boom)
    db.set_setting(conn, "stop", "0")
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic": 60, "openai": 0})
    with pytest.raises(llm.CapExceeded, match="off"):
        openai_api.respond(conn, "gpt-5.4-mini", user_content="q", client=boom)


def test_a_role_named_openai_routes_there_and_bills_openai(conn, oa, monkeypatch):
    monkeypatch.setitem(config.cfg()["models"], "worker", "openai:gpt-4o-mini")
    res = llm.call("worker", user_content="hi", prompt_text="be brief", conn=conn, client=client(lambda r: text_reply()))
    assert res.text == "Hello" and res.model == "openai:gpt-4o-mini"
    assert [r["provider"] for r in conn.execute("SELECT provider FROM spend")] == ["openai"]
    dry = llm.call("worker", user_content="hi", prompt_text="be brief", conn=conn, dry_run=True, client=client(lambda r: pytest.fail("paid call")))
    assert dry.dry_run and dry.cost_usd > 0


def test_model_choices_add_allowed_priced_openai_models_only_while_the_cap_is_on(conn, oa, monkeypatch):
    assert "openai:gpt-5.4-mini" in tplset.model_choices(conn) and "openai:not-priced" not in tplset.model_choices(conn)
    assert not any("gpt-image" in m for m in tplset.model_choices(conn))
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic": 60, "openai": 0})
    assert not any(m.startswith("openai:") for m in tplset.model_choices(conn))


def test_connections_show_the_models_allowed_and_lock_at_zero(conn, monkeypatch):
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic": 60, "openai": 5})
    rows = {r["id"]: r for r in connections.listing(conn)}
    assert rows["OPENAI_API_KEY"]["state"] in ("live", "idle")
    m = rows["openai:models"]
    assert m["name"] == "OpenAI models allowed: 0" and m["state"] == "locked" and "Project → Limits → allow models" in m["note"]


def test_the_chatgpt_panel_runs_on_openai_with_search_or_says_why_it_is_locked(conn, oa, monkeypatch):
    res = search.ask_chatgpt(conn, "best book apps?", "demo", client(lambda r: text_reply("Answer")), room=1.0)
    assert res.text == "Answer" and res.model == "openai:gpt-5.4-mini" and res.parsed.cited[0].url == "https://a.test/x"
    with pytest.raises(openai_api.RunMax):
        search.ask_chatgpt(conn, "q", "demo", client(lambda r: pytest.fail("paid call")), room=0.0001)
    monkeypatch.setattr(openai_api, "allowed_models", lambda client=None, refresh=False: [])
    assert "allows no models" in openai_api.why_off() or openai_api.models_error()
    with pytest.raises(search.Declined):
        search.ask_chatgpt(conn, "q", "demo", client(lambda r: pytest.fail("paid call")))
    assert search._engine_state(conn, "chatgpt", "OPENAI_API_KEY") == "locked"


def test_an_image_is_drawn_inside_the_quote_with_owner_defaults(conn, oa, tmp_path):
    png = b"\x89PNG-test"
    seen = []

    def handler(r):
        seen.append(json.loads(r.content))
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(png).decode()}],
                                         "usage": {"input_tokens": 100, "input_tokens_details": {"text_tokens": 100, "image_tokens": 0}, "output_tokens": 272}})
    out = images.generate(conn, "a lighthouse", tmp_path / "a" / "x.png", mission_id="m1", max_usd=1.0, client=client(handler))
    assert (tmp_path / "a" / "x.png").read_bytes() == png and seen[0]["quality"] == "low" and seen[0]["size"] == "1024x1024" and seen[0]["model"] == "gpt-image-2"
    assert out["cost_usd"] == pytest.approx((100 * 5 + 272 * 30) / 1e6) and conn.execute("SELECT provider FROM spend").fetchone()[0] == "openai"
    with pytest.raises(openai_api.RunMax):
        images.generate(conn, "x", tmp_path / "y.png", mission_id="m1", max_usd=0.001, client=client(lambda r: pytest.fail("paid call")))
    assert not (tmp_path / "y.png").exists()


def test_status_reports_spend_by_provider(conn, oa):
    db.add_spend(conn, "openai", 1.5)
    s = api.status(conn)["spend_by_provider"]
    assert s["openai"] == {"name": "OpenAI", "month_usd": 1.5, "cap_usd": 5.0, "models_allowed": None} and s["anthropic"]["cap_usd"] == 60


def test_response_receipt_tracks_the_active_job_and_served_model(conn, oa):
    def reply(_):
        data = text_reply().json()
        data["model"] = "gpt-served-snapshot"
        return httpx.Response(200, json=data)
    token = llm.JOB_ID.set("job-context")
    try:
        result = openai_api.respond(conn, "gpt-5.4-mini", user_content="q", app="demo", client=client(reply))
    finally:
        llm.JOB_ID.reset(token)
    row = conn.execute("SELECT job_id,detail FROM spend").fetchone()
    assert row["job_id"] == "job-context" and json.loads(row["detail"])["model"] == result["model"] == "gpt-served-snapshot"
    assert json.loads(row["detail"])["priced_model"] == "gpt-5.4-mini"
