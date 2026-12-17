import json
from types import SimpleNamespace

import pytest
from test_market import KEY, NOW, add_item, dna, fixed, key, youtube  # noqa: F401  (fixed is autouse, key a fixture)
from test_web import auth, web  # noqa: F401  (web is a fixture)

from cc import brain, config, db, market, market_lanes, migrate

LANES = [{"id": "one", "name": "Lane one", "source": "youtube", "phrases": ["a"]},
         {"id": "two", "name": "Lane two", "source": "youtube", "phrases": ["b"]},
         {"id": "insta", "name": "Instagram", "source": "instagram"}]


@pytest.fixture
def cfg(monkeypatch):
    """The market settings with three lanes and no top-level phrases: a full sweep searches every YouTube lane's phrases."""
    base = {k: v for k, v in market.mcfg("demo").items() if k != "phrases"}
    c = {**base, "lanes": LANES, "lane_run": {"max_usd": 0.4}, "suggest": {"role": "worker", "max_usd": 0.15, "max_tokens": 3000}}
    monkeypatch.setattr(market, "mcfg", lambda app: c)
    return c


@pytest.fixture
def fake_yt(monkeypatch):
    """Every sweep goes to the fake YouTube; pictures are never fetched; decoding is a fixed answer; grouping is skipped and costs nothing."""
    calls: list = []
    sweep = market.sweep
    monkeypatch.setattr(market, "sweep", lambda c, app, client=None, only=None: sweep(c, app, client=youtube(calls), only=only))
    monkeypatch.setattr(market, "_picture", lambda c, url: None)

    def fake_call(role, dry_run=False, **kw):
        assert kw["schema"] is market.Dna
        return SimpleNamespace(cost_usd=0.002) if dry_run else SimpleNamespace(cost_usd=0.001, parsed=market.Dna(**dna()))
    monkeypatch.setattr(market.llm, "call", fake_call)
    monkeypatch.setattr(market, "patterns", lambda c, app, client=None, max_usd=None: {"spent_usd": 0.0, "stopped": None, "stop_kind": None, "max": max_usd})
    return calls


def cards(conn, lane=None):
    return conn.execute("SELECT * FROM market_lane_card" + (" WHERE lane=?" if lane else "") + " ORDER BY created_at, ref", (lane,) if lane else ()).fetchall()


def run_live(conn, lane):
    out = market_lanes.start_run(conn, "demo", lane)
    assert out["ok"] and out["state"] == "running" and out["max_usd"] == 0.4
    job = conn.execute("SELECT type, input FROM job WHERE id=?", (out["job"],)).fetchone()
    assert job["type"] == "button.market_lane_run" and json.loads(job["input"])["run_id"] == out["run_id"]
    return market_lanes.run("demo", lane, out["run_id"]), out["run_id"]


# ---- the lanes ------------------------------------------------------------------------------------------------------------

def test_with_no_lanes_in_the_settings_there_is_one_lane_per_source(monkeypatch):
    plain = {k: v for k, v in market.mcfg("demo").items() if k != "lanes"}  # phrases a and b, the three paid sources configured
    monkeypatch.setattr(market, "mcfg", lambda app: plain)
    got = market_lanes.lanes("demo")
    assert [(ln["id"], ln["source"], ln["phrases"], ln["paid"]) for ln in got] == [
        ("youtube", "youtube", ["a", "b"], False), ("instagram", "instagram", [], True), ("tiktok", "tiktok", [], True), ("ad_library", "ad_library", [], True)]


def test_lanes_come_from_the_settings_and_wrong_ones_are_refused(cfg):
    assert [ln["id"] for ln in market_lanes.lanes("demo")] == ["one", "two", "insta"] and market.phrases(cfg) == ["a", "b"]
    for bad, said in (([{"id": "Bad Id", "phrases": ["a"]}], "an id of lower-case"), ([{"id": "x", "source": "myspace"}], "the source is one of"),
                      ([{"id": "x", "source": "youtube"}], "needs its search phrases"), ([{"id": "x", "phrases": ["a"]}, {"id": "x", "phrases": ["b"]}], "different from the others")):
        cfg["lanes"] = bad
        with pytest.raises(ValueError, match=said):
            market_lanes.lanes("demo")


def test_the_real_settings_split_the_twelve_phrases_into_three_youtube_lanes():
    import yaml
    real = yaml.safe_load((config.ROOT / "apps/demo.market.yaml").read_text())
    youtube_lanes = [ln for ln in real["lanes"] if ln.get("source", "youtube") == "youtube"]
    assert len(youtube_lanes) == 3 and sum(len(ln["phrases"]) for ln in youtube_lanes) == 12 == len(set(market.phrases(real)))
    assert {ln["source"] for ln in real["lanes"]} == {"youtube", "instagram", "tiktok", "ad_library"}


# ---- live runs: cards build up --------------------------------------------------------------------------------------------

def test_a_live_run_searches_only_its_lane_and_its_kept_reels_become_cards(conn, key, cfg, fake_yt):
    out, rid = run_live(conn, "one")
    assert {q["q"] for p, q, _ in fake_yt if p == "search"} == {"a"}  # lane two's phrase was not searched
    assert out == {"state": "idle", "found": 2, "added": 1, "spent_usd": 0.001}  # v1 is kept (5x its usual), v2 is not
    got = cards(conn)
    assert [(c["lane"], c["kind"], c["ref"], c["run_id"]) for c in got] == [("one", "find", market.item_id("youtube", "v1"), rid)]
    r = conn.execute("SELECT * FROM market_lane_run WHERE id=?", (rid,)).fetchone()
    assert (r["state"], r["kind"], r["found"], r["added"], r["spent_usd"]) == ("done", "live", 2, 1, 0.001) and r["finished_at"]
    assert market.run_state(conn, "demo")["state"] == "idle"  # the market's single flight is free again


def test_a_later_run_adds_new_cards_and_never_replaces_or_repeats_old_ones(conn, key, cfg, fake_yt, monkeypatch):
    run_live(conn, "one")
    first = cards(conn, "one")
    out, rid2 = run_live(conn, "one")
    assert out["added"] == 0 and [dict(c) for c in cards(conn, "one")] == [dict(c) for c in first]  # the same reel is not carded twice
    monkeypatch.setattr(db, "utcnow", lambda: NOW.replace(hour=13))
    import test_market
    monkeypatch.setitem(test_market.SEARCH, "a", ["v1", "v2", "v5"])
    monkeypatch.setitem(test_market.VIDEOS, "v5", ("c1", 3_000_000, "PT20S"))
    out, rid3 = run_live(conn, "one")
    got = cards(conn, "one")
    assert out["added"] == 1 and len(got) == 2 and got[0]["ref"] == first[0]["ref"] and got[1]["run_id"] == rid3
    assert conn.execute("SELECT COUNT(*) FROM market_lane_run WHERE lane='one' AND kind='live'").fetchone()[0] == 3


def test_a_run_is_refused_while_another_market_run_is_going_and_with_the_stop_switch(conn, key, cfg):
    market.claim(conn, "demo")
    with pytest.raises(market.Declined, match="already going"):
        market_lanes.start_run(conn, "demo", "two")
    market.runstate.patch(conn, market.RUN_KEY, "demo", state="idle")
    db.set_setting(conn, "stop", "1")
    with pytest.raises(market.Declined, match="stop switch"):
        market_lanes.start_run(conn, "demo", "two")
    assert conn.execute("SELECT COUNT(*) FROM market_lane_run WHERE kind='live'").fetchone()[0] == 0
    with pytest.raises(market.Declined, match="no such lane"):
        market_lanes.start_run(conn, "demo", "nope")


def test_a_youtube_lane_without_a_key_is_locked(conn, cfg):
    with pytest.raises(market.Declined, match="GOOGLE_API_KEY"):
        market_lanes.start_run(conn, "demo", "one")


def test_a_run_that_fails_ends_its_row_as_stopped(conn, key, cfg, fake_yt, monkeypatch):
    def boom(c, app):
        raise RuntimeError("YouTube is down")
    monkeypatch.setattr(market, "gate", boom)
    out, rid = run_live(conn, "one")
    r = conn.execute("SELECT state, note FROM market_lane_run WHERE id=?", (rid,)).fetchone()
    assert out["state"] == "stopped" and r["state"] == "stopped" and "YouTube is down" in r["note"]


def test_the_lane_cap_bounds_decode_and_grouping(conn, key, cfg, fake_yt, monkeypatch):
    seen = {}
    decode = market.decode

    def spy(c, app, max_usd=None, queries=None, **kw):
        seen["decode"] = (max_usd, queries)
        return decode(c, app, max_usd=max_usd, queries=queries, **kw)
    monkeypatch.setattr(market, "decode", spy)
    monkeypatch.setattr(market, "patterns", lambda c, app, client=None, max_usd=None: seen.setdefault("patterns", max_usd) and {"spent_usd": 0.0, "stopped": None, "stop_kind": None})
    add_item(conn, 9, query="b", dna=None)  # lane two's reel is not decoded by lane one's run
    run_live(conn, "one")
    assert seen["decode"] == (0.4, ["a"]) and seen["patterns"] == pytest.approx(0.399)
    assert conn.execute("SELECT dna FROM market_item WHERE id='mi_0000000009'").fetchone()[0] is None


# ---- stored reels and the migration ---------------------------------------------------------------------------------------

def test_the_migration_gives_each_lane_the_reels_already_kept_once(conn, cfg):
    add_item(conn, 1, query="a", outlier=9.0)
    add_item(conn, 2, query="a", kept=0)
    add_item(conn, 3, query="b")
    done = {r["version"]: r for r in migrate.apply(conn)}
    assert any("demo/one: 1 stored" in line for line in done["0005"]["lines"]) and any("demo/two: 1 stored" in line for line in done["0005"]["lines"])
    assert [(c["lane"], c["ref"]) for c in cards(conn)] == [("one", "mi_0000000001"), ("two", "mi_0000000003")]
    assert market_lanes.seed_all(conn) == [] and len(cards(conn)) == 2  # twice changes nothing
    r = conn.execute("SELECT kind, state, found, added, started_at FROM market_lane_run WHERE lane='one'").fetchone()
    assert (r["kind"], r["state"], r["found"], r["added"], r["started_at"]) == ("stored", "done", 1, 1, "2026-11-20T00:00:00Z")


def test_wrong_lane_settings_do_not_block_the_migration(conn, cfg):
    cfg["lanes"] = [{"id": "x", "source": "myspace"}]
    assert any("lanes not seeded" in line for line in market_lanes.seed_all(conn))


# ---- paid lanes -------------------------------------------------------------------------------------------------------------

def test_a_paid_lane_is_locked_without_an_apify_key(conn, cfg):
    with pytest.raises(market.Declined, match="APIFY_TOKEN"):
        market_lanes.start_run(conn, "demo", "insta")


def test_a_paid_lane_run_is_a_priced_card_for_that_source_and_its_records_become_cards(conn, cfg, monkeypatch):
    with open(config.cfg()["env_file"], "a") as f:
        f.write("APIFY_TOKEN=apify-test\n")
    asked = []
    monkeypatch.setattr(market, "propose_pull", lambda c, app, client=None, only=None: asked.append(only) or {"ok": True, "id": "m_pull", "max_usd": 0.11})
    out = market_lanes.start_run(conn, "demo", "insta")
    assert asked == ["instagram"] and out["state"] == "waiting" and out["mission_id"] == "m_pull"
    assert market_lanes.view(conn, "demo")["lanes"][2]["state"] == "waiting"
    since = db.iso()
    market.store_paid(conn, "demo", "instagram", [{"url": "https://ig/1", "caption": "one", "views": 10}, {"url": "https://ig/2", "caption": "two", "views": 20}])
    market_lanes.paid_found(conn, "demo", "instagram", since, "m_pull", 0.09)
    r = conn.execute("SELECT * FROM market_lane_run WHERE id=?", (out["run_id"],)).fetchone()
    assert (r["state"], r["found"], r["added"], r["spent_usd"]) == ("done", 2, 2, 0.09) and len(cards(conn, "insta")) == 2


def test_the_one_source_card_buys_only_that_source(conn):
    card = market.pull_card(conn, "demo", "tiktok")
    assert [b.what for b in card.buys] == ["40 tiktok records"] and card.result.startswith("Pull TikTok records") and card.lock_keys == ["market:pull:tiktok"]
    assert len(market.pull_card(conn, "demo").buys) == 3  # the Settings card still buys all three


# ---- suggest ----------------------------------------------------------------------------------------------------------------

def decoded_lane(conn):
    """Lane one with two decoded finds of one pattern, and a rejected pattern that is never offered."""
    conn.execute("INSERT INTO market_pattern(id,app,hook_type,format,template,status) VALUES('mp_aaaaaaaaaa','demo','promise','text on footage','I {did} so you do not have to','approved')")
    conn.execute("INSERT INTO market_pattern(id,app,hook_type,format,template,status) VALUES('mp_bbbbbbbbbb','demo','question','list','Why {x}?','rejected')")
    add_item(conn, 1, query="a", outlier=9.0, dna=json.dumps(dna(opening="first")), pattern_id="mp_aaaaaaaaaa", account_id="c1")
    add_item(conn, 2, query="a", outlier=6.0, dna=json.dumps(dna(opening="second")), pattern_id="mp_aaaaaaaaaa", account_id="c2")
    add_item(conn, 3, query="a", outlier=5.0, dna=json.dumps(dna(opening="third")), pattern_id="mp_bbbbbbbbbb", account_id="c3")
    market_lanes.seed(conn, "demo", market_lanes.lane("demo", "one"))


def brain_fake(monkeypatch, answer: dict, worst: float = 0.02, seen: list | None = None):
    def fake(role, name, content, schema, conn, *, dry_run=False, client=None, rules=False, max_tokens=None, label=None, app=None, **kw):
        if seen is not None:
            seen.append({"role": role, "name": name, "content": content, "rules": rules, "max_tokens": max_tokens, "dry_run": dry_run, "label": label})
        if dry_run:
            return SimpleNamespace(cost_usd=worst)
        return SimpleNamespace(cost_usd=0.012, parsed=schema.model_validate(answer))
    monkeypatch.setattr(brain, "_ask", fake)


ANSWER = {"ideas": [{"kind": "pattern", "ref": "mp_aaaaaaaaaa", "title": "The rule I kept for a year", "angle": "Open on the promise, turn on the cost.", "why": "Two accounts, 7.5x."},
                    {"kind": "reel", "ref": "mi_0000000001", "title": "One reel's shape", "angle": "a", "why": "9x its usual."},
                    {"kind": "pattern", "ref": "mp_madeupmade", "title": "Invented", "angle": "a", "why": "b"},
                    {"kind": "pattern", "ref": "mp_bbbbbbbbbb", "title": "Rejected", "angle": "a", "why": "b"}],
          "best": 1, "why_best": "One reel at 9x is the clearest shape to follow."}


def test_suggest_asks_the_prompt_brain_by_key_and_stores_the_picks_with_the_best_marked(conn, cfg, monkeypatch):
    decoded_lane(conn)
    seen: list = []
    brain_fake(monkeypatch, ANSWER, seen=seen)
    out = market_lanes.suggest(conn, "demo", "one")
    assert out["ok"] and out["best"] == 1 and out["usd"] == 0.012 and [i["ref"] for i in out["ideas"]] == ["mp_aaaaaaaaaa", "mi_0000000001"]  # invented and rejected refs dropped
    assert [s["dry_run"] for s in seen] == [True, False]  # priced before it is called
    call = seen[1]
    assert call["name"] == config.prompt_name("demo", market_lanes.KEY) == "projects/demo/command-center/market-lane-suggest.md"
    assert call["rules"] and call["role"] == "worker" and call["max_tokens"] == 3000 and call["label"] == market_lanes.LABEL
    sent = call["content"]
    assert [f["ref"] for f in sent["finds"]] == ["mi_0000000001", "mi_0000000002", "mi_0000000003"] and [p["ref"] for p in sent["patterns"]] == ["mp_aaaaaaaaaa"]
    assert sent["patterns"][0]["accounts"] == 2 and sent["lane"] == {"name": "Lane one", "source": "youtube", "phrases": ["a"]}
    ideas = conn.execute("SELECT * FROM market_lane_card WHERE kind='idea' ORDER BY id").fetchall()
    assert {(i["source_kind"], i["ref"], i["best"]) for i in ideas} == {("pattern", "mp_aaaaaaaaaa", 0), ("reel", "mi_0000000001", 1)}
    assert (config.ROOT / "prompts-draft" / call["name"]).is_file()


def test_a_second_suggest_adds_ideas_and_moves_the_best(conn, cfg, monkeypatch):
    decoded_lane(conn)
    brain_fake(monkeypatch, ANSWER)
    market_lanes.suggest(conn, "demo", "one")
    brain_fake(monkeypatch, {**ANSWER, "best": 0})
    market_lanes.suggest(conn, "demo", "one")
    ideas = conn.execute("SELECT * FROM market_lane_card WHERE kind='idea'").fetchall()
    assert len(ideas) == 4 and sum(i["best"] for i in ideas) == 1
    lane = market_lanes.view(conn, "demo")["lanes"][0]
    assert lane["cards"][0]["best"] and lane["cards"][0]["source_kind"] == "pattern" and lane["cards"][0]["make"] == {"kind": "pattern", "ref": "mp_aaaaaaaaaa"}
    assert lane["counts"] == {"cards": 7, "finds": 3, "ideas": 4, "decoded": 3} and lane["last_suggest"]["spent_usd"] == 0.012


def test_suggest_is_not_called_when_its_worst_case_passes_the_cap(conn, cfg, monkeypatch):
    decoded_lane(conn)
    seen: list = []
    brain_fake(monkeypatch, ANSWER, worst=0.30, seen=seen)
    with pytest.raises(market.Declined, match=r"up to \$0.30, over this lane's cap of \$0.15"):
        market_lanes.suggest(conn, "demo", "one")
    assert [s["dry_run"] for s in seen] == [True] and conn.execute("SELECT COUNT(*) FROM market_lane_card WHERE kind='idea'").fetchone()[0] == 0


def test_suggest_needs_decoded_finds_and_a_usable_answer(conn, cfg, monkeypatch):
    brain_fake(monkeypatch, ANSWER)
    with pytest.raises(market.Declined, match="no decoded reels yet"):
        market_lanes.suggest(conn, "demo", "two")
    decoded_lane(conn)
    brain_fake(monkeypatch, {**ANSWER, "ideas": [ANSWER["ideas"][2]]})
    with pytest.raises(market.Declined, match="picked nothing this lane holds"):
        market_lanes.suggest(conn, "demo", "one")


# ---- the screen and the routes ------------------------------------------------------------------------------------------------

def test_the_view_shows_each_lane_its_state_price_and_cards(conn, key, cfg):
    decoded_lane(conn)
    conn.execute("UPDATE market_item SET title=NULL, thumb=NULL WHERE id='mi_0000000002'")  # YouTube's fields blanked after 30 days
    v = market_lanes.view(conn, "demo")
    one, two, insta = v["lanes"]
    assert (one["state"], two["state"], insta["state"]) == ("ready", "ready", "locked") and "APIFY_TOKEN" in insta["note"]
    assert one["price"] == {"run_max_usd": 0.4, "run_free": True, "suggest_max_usd": 0.15}  # the search is free; the cap bounds decoding
    assert insta["price"]["run_max_usd"] == 0.11 and one["last_run"]["kind"] == "stored" and one["runs"] == 0
    first, second = one["cards"][0], one["cards"][1]
    assert first["ref"] == "mi_0000000001" and first["make"] == {"kind": "reel", "ref": "mi_0000000001"} and first["title"] == "Title 1"
    assert second["expired"] and second["title"] == "second" and second["thumb"] is None  # our own decode stands in for the blanked title


def test_the_lane_routes(web, conn, key, cfg, monkeypatch):
    client, token = web
    decoded_lane(conn)
    got = client.get("/api/v1/market/lanes?app=demo").json()
    assert [ln["id"] for ln in got["lanes"]] == ["one", "two", "insta"]
    brain_fake(monkeypatch, ANSWER)
    r = client.post("/api/market/lanes/one/suggest", json={"app": "demo"}, headers=auth(token)).json()
    assert r["ok"] and r["best"] == 1
    assert client.post("/api/market/lanes/nope/run", json={"app": "demo"}, headers=auth(token)).json() == {"ok": False, "reason": "There is no such lane in the market settings."}
    assert client.post("/api/market/lanes/one/run", json={"app": "demo"}).status_code in (401, 403)  # no token: refused
