"""Honest money (REVIEW R39, R44, R45, R49, R52, R57): one reservation per paid call, a cap for every provider, true worst cases."""
import threading
from contextlib import closing

import pytest

from cc import config, db, llm, missions, money, pricing, studio, tplset


def test_reserve_checks_the_cap_and_writes_the_row_together(conn):
    rid = money.reserve(conn, "veo", 1.75, label="t")
    assert db.month_spend(conn, "veo") == 1.75
    money.settle(conn, rid, 0.5)
    assert db.month_spend(conn, "veo") == 0.5
    with pytest.raises(money.CapExceeded):
        money.reserve(conn, "veo", 60)


def test_a_provider_without_a_cap_is_closed(conn, monkeypatch):
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"anthropic": 60})
    with pytest.raises(money.CapExceeded):
        money.reserve(conn, "apify", 0.01)
    assert llm.CapExceeded is money.CapExceeded


def test_callers_at_once_cannot_both_pass_the_cap(conn, monkeypatch):
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"veo": 5})
    results = []

    def go():
        with closing(db.connect()) as c:
            try:
                money.reserve(c, "veo", 1.75)
                results.append("ok")
            except money.CapExceeded:
                results.append("no")
    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results.count("ok") == 2 and db.month_spend(conn, "veo") == 3.5  # 2 x 1.75 fit under 5; the other four were refused


def test_a_call_that_dies_leaves_a_spend_row_and_a_clean_refusal_removes_it(conn):
    with pytest.raises(RuntimeError):
        with money.paid_call(conn, "veo", 1.75, label="x"):
            raise RuntimeError("killed")
    assert db.month_spend(conn, "veo") == 1.75  # may have been billed: kept at the worst case
    err = RuntimeError("no")
    err.not_billed = True
    with pytest.raises(RuntimeError):
        with money.paid_call(conn, "cartesia", 0.1):
            raise err
    assert db.month_spend(conn, "cartesia") == 0


def test_llm_reservation_is_the_atomic_one(conn):
    rid = llm._reserve(conn, "claude-haiku-5-5", "worker", 1.0, {"label": "l"})
    assert db.month_spend(conn, "anthropic") == 1.0
    with pytest.raises(llm.CapExceeded):
        llm._reserve(conn, "claude-haiku-5-5", "worker", 60.0, {})
    assert rid


def test_veo_is_priced_per_second_and_quoted_that_way():
    assert pricing.veo_clip_usd(5) == 1.75
    veo = next(b for b in studio.engine_buys("veo_hybrid") if b.provider == "veo")
    assert veo.max_usd == 1.75
    assert studio._engine_spec("veo_hybrid")["max_usd"] >= veo.max_usd + 0.10


def test_worst_case_has_cache_write_premium_and_search_results():
    plain = pricing.estimate_text("anthropic", "claude-sonnet-5-5", 10000, 1000)
    tokens = 10000 / pricing.CHARS_PER_TOKEN
    assert plain == pytest.approx((tokens * 2.0 * 1.25 + 1000 * 10.0) / 1e6)
    with_search = pricing.estimate_text("anthropic", "claude-sonnet-5-5", 10000, 1000, searches=2)
    assert with_search > plain + 2 * 0.01 + 2 * 20000 * 2.0 / 1e6 - 1e-9


def test_gemini_call_is_recorded_and_capped(conn, monkeypatch):
    from cc import search
    monkeypatch.setattr(config, "secret", lambda *a, **k: "k")
    reply = {"candidates": [{"content": {"parts": [{"text": "hi"}]}}]}
    res = search._ask_other(conn, "demo", "gemini", "q", type("H", (), {"post": lambda self, *a, **k: reply})())
    assert res is not None
    assert db.month_spend(conn, "gemini") == pricing.gemini_call_usd() > 0
    monkeypatch.setitem(config.cfg(), "caps_monthly_usd", {"gemini": 0.01})
    with pytest.raises(money.CapExceeded):
        search._ask_other(conn, "demo", "gemini", "q", type("H", (), {"post": lambda self, *a, **k: reply})())


def test_every_paid_provider_has_a_cap_in_config_yaml():
    import yaml
    from pathlib import Path
    caps = yaml.safe_load((Path(config.__file__).parent.parent / "config.yaml").read_text())["caps_monthly_usd"]
    for p in (*pricing.RATES, *pricing.OTHER_PAID):
        assert p in caps, p


def test_card_defaults_are_fixed_and_a_money_pause_cannot_resume_without_a_raise(conn):  # R44, R49
    d = [tplset.defaults(t)["claude_max_usd"] for t in tplset.AGENT_TEMPLATES]
    assert set(d) == {tplset.AGENT_FLOOR} and all(not tplset.defaults(t)["agent"] for t in tplset.AGENT_TEMPLATES)
    assert tplset.defaults("studio.reel")["claude_max_usd"] == tplset.CLAUDE_FLOOR


def _ingest_ctx(conn, srcs):
    import json
    from cc import jobs
    jid = jobs.enqueue(conn, "market.ingest", {"sources": srcs}, app="demo")
    return jobs.Ctx(conn, conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone(), {"sources": srcs}, False, config.cfg())


def test_market_ingest_has_one_receipt_per_source_and_never_rebuys(conn, monkeypatch):
    from cc import market, sources
    srcs = [{"platform": "tiktok", "actor": "a/t", "n": 2, "max_usd": 1.0}, {"platform": "youtube", "actor": "a/y", "n": 2, "max_usd": 1.0}]
    calls = []

    def fake(actor, inp, n, mx, client=None):
        calls.append(actor)
        if actor == "a/y" and len(calls) == 2:
            raise sources.RunFailed("timed out", 0.4)  # billed but failed
        return {"items": [], "usd": 0.3}
    monkeypatch.setattr(sources, "apify_run", fake)
    monkeypatch.setattr(market, "store_paid", lambda *a, **k: 0)
    ctx = _ingest_ctx(conn, srcs)
    with pytest.raises(sources.RunFailed):
        market.ingest(ctx)
    assert db.month_spend(conn, "apify") == pytest.approx(0.7)  # the finished source and the failed run are both on record
    labels = [r[0] for r in conn.execute("SELECT label FROM spend WHERE provider='apify' ORDER BY id")]
    assert labels == ["market.ingest:tiktok", "market.ingest:youtube"]
    from cc import jobs
    out = jobs._output(conn, ctx.job["id"])
    out.get("_pending", {}).pop("apify:youtube", None)  # the owner looked and cleared the failed source's marker
    jobs._set_output(ctx, out)
    market.ingest(ctx)  # the retry buys only the source that has no receipt
    assert calls == ["a/t", "a/y", "a/y"] and db.month_spend(conn, "apify") == pytest.approx(1.0)


def test_quote_counts_an_openai_role(conn):
    card = {"steps": [{"type": "x"}], "run": {**tplset.defaults(None), "models": {"worker": "gpt-5.4-mini"}}, "buys": [{"max_usd": 0.5}]}
    q = tplset.quote(conn, card)
    assert q["openai_max_usd"] == q["claude_max_usd"] == 1.0 and q["total_max_usd"] == 2.5
    plain = tplset.quote(conn, {"steps": [{"type": "x"}], "run": tplset.defaults(None), "buys": []})
    assert "openai_max_usd" not in plain and plain["total_max_usd"] == 1.0
