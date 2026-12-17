import json
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from cc import api, config, db, llm, openai_api, pricing
from cc.web import create_app


def test_month_counts_only_ai_providers_and_current_utc_month(conn, monkeypatch):
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic":100, "openai":100})
    for provider, amount, app in [("anthropic",2.5,"one"),("openai",4.25,"two"),("apify",99,"one")]:
        db.add_spend(conn,provider,amount,app=app)
    conn.execute("INSERT INTO spend(at,provider,usd) VALUES('2000-01-01','openai',70)")
    monkeypatch.setattr(openai_api, "allowed_models", lambda *a: pytest.fail("Must not contact a provider for the top bar"))
    status = api.status(conn)
    assert status["spend"] == {"month":db.iso()[:7],"spent_usd":6.75,"cap_usd":200}
    assert {p:r["month_usd"] for p,r in status["spend_by_provider"].items()} == {"anthropic":2.5,"openai":4.25}


def test_budget_endpoint_validates_and_workers_see_the_same_caps(conn, monkeypatch):
    client=TestClient(create_app(),base_url="http://127.0.0.1:3440")
    token=(config.db_path().parent/"web.token").read_text().strip()
    headers={"X-CC-Token":token}
    url="/api/pricing/openai/budget"
    assert client.post(url,json={"cap_usd":20}).status_code==403
    for bad in [-2,0.001,"",False,"NaN",None]:
        assert client.post(url,json={"cap_usd":bad},headers=headers).status_code==422
    assert client.post("/api/pricing/other/budget",json={"cap_usd":20},headers=headers).status_code==404
    baseline=api.fingerprint("demo")
    monkeypatch.setitem(config.cfg(),"caps_monthly_usd",{"anthropic":60,"openai":100})
    r=client.post(url,json={"cap_usd":100.01},headers=headers)  # REVIEW R41: a cap never goes above config.yaml
    assert r.status_code==409 and "config.yaml" in r.json()["detail"]
    assert client.post("/api/pricing/anthropic/budget",json={"cap_usd":61},headers=headers).status_code==409
    assert pricing.cap_usd("openai",conn)==100 and pricing.cap_usd("anthropic",conn)==60
    assert client.post(url,json={"cap_usd":12.34},headers=headers).json()["cap_usd"]==12.34
    for app in ("demo","outreach"):
        assert api.settings(conn,app)["caps_monthly_usd"]["openai"]==12.34
    with closing(db.connect()) as worker:
        assert pricing.cap_usd("openai",worker)==12.34 and pricing.cap_usd("anthropic",worker)==60
        db.add_spend(worker,"openai",12)
        monkeypatch.setattr(openai_api, "allowed_models", lambda *a: ["gpt-5.4-mini"])
        with pytest.raises(llm.CapExceeded):
            openai_api.gate(worker,"text","gpt-5.4-mini",0.35)
        assert client.post(url,json={"cap_usd":0},headers=headers).status_code==200
        with pytest.raises(llm.CapExceeded):
            openai_api.gate(worker,"text","gpt-5.4-mini",0)
        assert llm._gate(worker,"claude-haiku-5-5",2,1)>0
        assert api.status(worker)["spend"]["spent_usd"]==12
        assert client.post("/api/pricing/anthropic/budget",json={"cap_usd":0},headers=headers).status_code==200
        with pytest.raises(llm.CapExceeded):
            llm._gate(worker,"claude-haiku-5-5",2,1)
    current=api.fingerprint("demo")
    assert all(baseline[k]!=current[k] for k in ("status","settings","schedules","connections","queue","templates"))


def test_catalog_matches_both_billing_adapters_and_context_tier(conn):
    rates=pricing.catalog()
    assert rates["anthropic"]["key_saved"] and "sk-ant-" not in json.dumps(rates)
    for n, unit in [(100000,.1),(100001,.5)]:
        usage=dict(input_tokens=n, output_tokens=0, cache_creation_input_tokens=0, cache_read_input_tokens=0)
        assert llm.cost_of("claude-haiku-5-5",usage)==pytest.approx(n*unit/1e6)
    model="gpt-5.4-mini"
    assert openai_api.text_cost(model,{"input_tokens":1000000,"input_tokens_details":{"cached_tokens":1000000}},1)==pytest.approx(
        rates["openai"]["text"][model][1]+rates["openai"]["search_usd"])


def test_monthly_provider_report_retains_subcent_usage(conn):
    db.add_spend(conn, "openai", 0.00001)
    total, providers = pricing.monthly(conn)
    assert total["spent_usd"] == providers["openai"]["month_usd"] == 0.00001


def test_a_stored_cap_above_config_is_ignored_and_the_claude_figure_is_pinned(conn,monkeypatch):
    """The Claude cap is the owner's $60 (2026-12-03, confirmed 2026-12-07). Neither a stored setting nor a route can lift any cap above config.yaml."""
    import yaml
    shipped=yaml.safe_load((config.ROOT/"config.yaml").read_text())["caps_monthly_usd"]
    assert shipped["anthropic"]==60
    monkeypatch.setitem(config.cfg(),"caps_monthly_usd",shipped)
    db.set_setting(conn,"pricing.cap.anthropic","900")  # an old stored figure from before the route could only lower
    assert pricing.cap_usd("anthropic",conn)==60 and pricing.caps(conn)["anthropic"]==60
    with pytest.raises(ValueError,match="config.yaml"):
        pricing.set_cap(conn,"anthropic",75)
    assert pricing.set_cap(conn,"anthropic",40)==40 and pricing.cap_usd("anthropic",conn)==40
    assert pricing.set_cap(conn,"anthropic",40)==40  # the same figure is fine
    assert pricing.set_cap(conn,"anthropic",60)==60 and pricing.cap_usd("anthropic",conn)==60  # lowered in the app, raised back up to config.yaml
    monkeypatch.setitem(config.cfg(),"caps_monthly_usd",{"anthropic":60})  # no figure for a provider: it stays off
    assert pricing.cap_usd("openai",conn)==0
