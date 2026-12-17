import json
import threading
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
import yaml
from test_api import add_post, home  # noqa: F401  (home is a fixture)
from test_lanes import lenv  # noqa: F401  (a fixture: the fake drive with two books)
from test_llm import NoTouch
from test_reels import env, reel  # noqa: F401  (lenv builds on it)

from cc import api, brain, config, db, jobs, llm, market, mix, parts, reels, sources

NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
KEY = "g-test-key-0123456789"
CFG = {**yaml.safe_load((config.ROOT / "apps/demo.market.yaml").read_text()), "phrases": ["a", "b"], "pages_per_phrase": 1, "min_views": 20000}


@pytest.fixture(autouse=True)
def fixed(monkeypatch, tmp_path):
    monkeypatch.setattr(db, "utcnow", lambda: NOW)
    monkeypatch.setattr(market, "mcfg", lambda app: CFG)
    monkeypatch.setattr("cc.youtube.token_path", lambda: tmp_path / "no-youtube-token.json")  # never this Mac's real sign-in


@pytest.fixture
def key(conn):
    with open(config.cfg()["env_file"], "a") as f:
        f.write(f"GOOGLE_API_KEY={KEY}\n")


def http(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---- a fake YouTube -----------------------------------------------------------------------------------------------------

VIDEOS = {  # id: (channel, views, duration)
    "v1": ("c1", 1_000_000, "PT45S"), "v2": ("c1", 400_000, "PT30S"), "v3": ("c2", 50_000, "PT5M"), "v4": ("c3", 90_000, "PT1M5S")}
CHANNELS = {"c1": (2_000_000, 10, 410_000), "c2": (900_000, 30, 1000), "c3": (100_000, 3, 50)}  # total views, videos, subscribers
SEARCH = {"a": ["v1", "v2", "v3"], "b": ["v2", "v4"]}


def youtube(calls: list | None = None, search=None, fail_on: str | None = None, paged: bool = False):
    def handler(r: httpx.Request) -> httpx.Response:
        path, q = r.url.path.rsplit("/", 1)[1], dict(r.url.params)
        if calls is not None:
            calls.append((path, q, r.headers.get("x-goog-api-key")))
        if fail_on and q.get("q") == fail_on:
            return httpx.Response(403, json={"error": {"errors": [{"reason": "quotaExceeded"}]}})
        if path == "search" and paged:  # two pages of one video each
            first = "pageToken" not in q
            return httpx.Response(200, json={"items": [{"id": {"videoId": "v1" if first else "v2"}}], **({"nextPageToken": "next"} if first else {})})
        if path == "search":
            return httpx.Response(200, json={"items": [{"id": {"videoId": v}} for v in (search or SEARCH)[q["q"]]]})
        if path == "videos":
            return httpx.Response(200, json={"items": [
                {"id": v, "snippet": {"title": f"Title {v}", "description": f"About {v}", "channelId": VIDEOS[v][0], "channelTitle": f"Channel {VIDEOS[v][0]}", "publishedAt": "2026-11-05T10:00:00Z",
                                      "thumbnails": {"high": {"url": f"https://img.test/{v}.jpg"}}},
                 "statistics": {"viewCount": str(VIDEOS[v][1]), "likeCount": "10", "commentCount": "2"}, "contentDetails": {"duration": VIDEOS[v][2]}}
                for v in q["id"].split(",")]})
        if path == "channels":
            return httpx.Response(200, json={"items": [{"id": c, "statistics": {"viewCount": str(CHANNELS[c][0]), "videoCount": str(CHANNELS[c][1]), "subscriberCount": str(CHANNELS[c][2])}}
                                                       for c in q["id"].split(",")]})
        raise AssertionError(path)
    return http(handler)


def items(conn, **where):
    return {r["video_id"]: r for r in conn.execute("SELECT * FROM market_item ORDER BY video_id")}


def test_sweep_stores_each_video_once_with_its_best_phrase_and_the_channel_numbers(conn, key):
    calls: list = []
    out = market.sweep(conn, "demo", client=youtube(calls))
    assert out["stored"] == 3 and out["duplicates"] == 1 and out["stopped"] is None  # v3 is 5 minutes: dropped; v2 turned up under both phrases
    got = items(conn)
    assert set(got) == {"v1", "v2", "v4"}
    assert got["v1"]["id"] == market.item_id("youtube", "v1") and got["v1"]["id"].startswith("mi_") and len(got["v1"]["id"]) == 13
    assert (got["v1"]["query"], got["v1"]["rank"], got["v1"]["of_n"]) == ("a", 1, 2)
    assert (got["v2"]["query"], got["v2"]["rank"], got["v2"]["of_n"]) == ("b", 1, 2)  # first of two in b beats second of two in a
    assert (got["v4"]["query"], got["v4"]["rank"]) == ("b", 2)
    assert got["v1"]["account_usual_views"] == 200_000 and got["v1"]["account_subs"] == 410_000 and got["v4"]["account_usual_views"] is None  # 3 videos: no usual
    assert (got["v1"]["length_s"], got["v4"]["length_s"], got["v1"]["kind"], got["v1"]["platform"]) == (45, 65, "organic", "youtube")
    assert got["v1"]["url"] == "https://www.youtube.com/shorts/v1" and got["v1"]["thumb"] == "https://img.test/v1.jpg" and got["v1"]["first_seen"] == got["v1"]["fetched_at"]
    search = [c for c in calls if c[0] == "search"][0]
    assert search[1]["videoDuration"] == "short" and search[1]["order"] == "viewCount" and search[1]["type"] == "video" and search[1]["maxResults"] == "50"
    assert search[1]["publishedAfter"] == "2026-09-06T12:00:00Z" and search[2] == KEY and KEY not in str(search[1])  # the key travels in a header
    assert [t for t, in conn.execute("SELECT title FROM market_event ORDER BY id")] == ["Sources checked", "Reels collected and deduplicated"]


def test_sweep_twice_changes_nothing_and_keeps_the_dna(conn, key):
    market.sweep(conn, "demo", client=youtube())
    conn.execute("UPDATE market_item SET dna='{}', kept=1, first_seen='2026-11-01T00:00:00Z'")
    market.sweep(conn, "demo", client=youtube())
    assert conn.execute("SELECT COUNT(*) FROM market_item").fetchone()[0] == 3
    assert {(r["dna"], r["kept"], r["first_seen"]) for r in items(conn).values()} == {("{}", 1, "2026-11-01T00:00:00Z")}


def test_our_own_reels_are_counted_but_not_copied(conn, key):
    conn.execute("INSERT INTO asset(id,app,kind,title,tags,status) VALUES('a1','demo','reel','t','{}','live')")
    conn.execute("INSERT INTO post(id,app,asset_id,channel,posted_at,status) VALUES('p1','demo','a1','instagram','2026-11-01T00:00:00Z','posted')")
    out = market.sweep(conn, "demo", client=youtube())
    assert out["own_results"] == 1 and conn.execute("SELECT COUNT(*) FROM market_item WHERE platform<>'youtube'").fetchone()[0] == 0
    assert "our own reels: 1 counted" in conn.execute("SELECT text FROM market_event WHERE title='Sources checked'").fetchone()[0]


def test_a_missing_key_stops_the_sweep_before_any_call(conn):
    out = market.sweep(conn, "demo", client=NoTouch())
    assert "no YouTube key" in out["stopped"] and out["stored"] == 0


def test_a_refused_key_falls_back_to_the_apps_own_youtube_sign_in(conn, key, monkeypatch, tmp_path):
    token = tmp_path / "youtube-token.json"
    token.write_text("{}")
    monkeypatch.setattr("cc.youtube.token_path", lambda: token)
    monkeypatch.setattr("cc.youtube.access_token", lambda conn, http: "signed-in")
    inner, seen = youtube().__dict__["_transport"].handler, []

    def handler(r: httpx.Request) -> httpx.Response:
        seen.append(r.headers.get("authorization") or "key")
        if r.headers.get("authorization") != "Bearer signed-in":  # the key's project has no YouTube API
            return httpx.Response(403, json={"error": {"errors": [{"reason": "forbidden"}]}})
        return inner(r)
    out = market.sweep(conn, "demo", client=http(handler))
    assert out["stopped"] is None and out["stored"] == 3
    assert seen[0] == "key" and set(seen[1:]) == {"Bearer signed-in"}  # one refusal, then the sign-in for the rest of the sweep


def test_a_quota_error_is_not_retried_with_the_sign_in(conn, key, monkeypatch, tmp_path):
    token = tmp_path / "youtube-token.json"
    token.write_text("{}")
    monkeypatch.setattr("cc.youtube.token_path", lambda: token)
    monkeypatch.setattr("cc.youtube.access_token", lambda conn, http: pytest.fail("a used-up quota is the project's, not the key's"))
    assert "daily quota is used up" in market.sweep(conn, "demo", client=youtube(fail_on="a"))["stopped"]


def test_a_quota_error_stops_the_sweep_and_keeps_what_was_stored(conn, key):
    out = market.sweep(conn, "demo", client=youtube(fail_on="b"))
    assert "daily quota is used up" in out["stopped"] and KEY not in out["stopped"]
    assert set(items(conn)) == {"v1", "v2"}  # phrase a was stored before b failed
    assert "quota" in conn.execute("SELECT text FROM market_event WHERE title='Sources checked'").fetchone()[0]


def test_a_refused_key_is_said_in_plain_words(conn, key):
    out = market.sweep(conn, "demo", client=http(lambda r: httpx.Response(400, json={"error": {"errors": [{"reason": "keyInvalid"}]}})))
    assert "refused the key" in out["stopped"] and KEY not in out["stopped"]


def test_a_second_page_is_read_when_the_first_gives_a_token(conn, key, monkeypatch):
    monkeypatch.setattr(market, "mcfg", lambda app: {**CFG, "phrases": ["a"], "pages_per_phrase": 2})
    calls: list = []
    market.sweep(conn, "demo", client=youtube(calls, paged=True))
    assert [c[1].get("pageToken") for c in calls if c[0] == "search"] == [None, "next"] and set(items(conn)) == {"v1", "v2"}


# ---- gate ----------------------------------------------------------------------------------------------------------------

def test_gate_keeps_outliers_with_enough_views(conn, key):
    market.sweep(conn, "demo", client=youtube())
    out = market.gate(conn, "demo")
    got = items(conn)
    assert out == {"total": 3, "kept": 1, "other_language": 0} and (got["v1"]["outlier"], got["v1"]["kept"]) == (5.0, 1)
    assert (got["v2"]["outlier"], got["v2"]["kept"]) == (2.0, 0) and (got["v4"]["outlier"], got["v4"]["kept"]) == (None, 0)  # no usual views, not kept
    assert conn.execute("SELECT title, text FROM market_event WHERE title='Outlier gate applied'").fetchone()["text"].startswith("1 kept of 3")


def test_gate_leaves_out_titles_mostly_in_another_script(conn, key):
    market.sweep(conn, "demo", client=youtube())
    conn.execute("UPDATE market_item SET title='[신간 도서 요약] 칩워 Chip' WHERE video_id='v1'")
    out = market.gate(conn, "demo")
    assert out == {"total": 3, "kept": 0, "other_language": 1} and items(conn)["v1"]["kept"] == 0
    assert market._latin("Atomic Habits in 60 seconds 🔥") and not market._latin("") and not market._latin(None)
    conn.execute("UPDATE market_item SET views=10000 WHERE video_id='v1'")
    market.gate(conn, "demo")
    assert items(conn)["v1"]["kept"] == 0  # a good outlier under min_views is not kept


# ---- expire --------------------------------------------------------------------------------------------------------------

def add_item(conn, n: int, **kw) -> str:
    row = dict(id=f"mi_{n:010d}", app="demo", platform="youtube", kind="organic", url=f"https://y/{n}", video_id=f"x{n}", account_id=f"c{n}", account=f"Channel {n}", title=f"Title {n}",
               caption=f"About {n}", thumb=f"https://img.test/{n}.jpg", query="a", views=100_000, likes=5, comments=1, posted_at="2026-11-05T10:00:00Z", length_s=30, outlier=4.0, rank=1, of_n=10,
               kept=1, first_seen="2026-11-20T00:00:00Z", fetched_at="2026-11-20T00:00:00Z")
    row.update(kw)
    conn.execute(f"INSERT INTO market_item({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
    return row["id"]


def dna(**kw) -> dict:
    return {"opening": "An opening", "opening_from": "title", "on_screen": None, "visual": None, "hook_type": "promise", "template": "I {did a big thing} so you do not have to", "format": "text on footage",
            "beats": ["claim"], "proof": None, "ask": None, "ask_type": None, "why": "It saves effort.", "basis": ["title", "description"], **kw}


def test_expire_blanks_the_api_fields_after_keep_days_and_keeps_our_own_work(conn):
    old = add_item(conn, 1, dna=json.dumps(dna()), pattern_id="mp_x")
    fresh = add_item(conn, 2)
    conn.execute("UPDATE market_item SET fetched_at='2026-12-04T00:00:00Z' WHERE id=?", (fresh,))  # 1 day old; the other is 15 days old
    assert market.expire(conn, "demo") == 0
    conn.execute("UPDATE market_item SET fetched_at='2026-10-20T00:00:00Z' WHERE id=?", (old,))
    assert market.expire(conn, "demo") == 1 and market.expire(conn, "demo") == 0
    r = conn.execute("SELECT * FROM market_item WHERE id=?", (old,)).fetchone()
    assert all(r[k] is None for k in ("title", "caption", "thumb", "views", "likes", "comments", "account_subs", "account_usual_views", "outlier"))
    assert json.loads(r["dna"])["opening"] == "An opening" and r["pattern_id"] == "mp_x" and r["kept"] == 1 and r["account"] == "Channel 1"
    assert conn.execute("SELECT title FROM market_item WHERE id=?", (fresh,)).fetchone()[0] == "Title 2"
    market.gate(conn, "demo")
    assert conn.execute("SELECT kept FROM market_item WHERE id=?", (old,)).fetchone()[0] == 1  # numbers gone: the gate leaves it alone


def test_a_sweep_expires_first_and_a_seen_video_is_refreshed(conn, key):
    market.sweep(conn, "demo", client=youtube())
    conn.execute("UPDATE market_item SET fetched_at='2026-10-01T00:00:00Z'")
    out = market.sweep(conn, "demo", client=youtube(search={"a": ["v1"], "b": []}))
    assert out["expired"] == 3 and items(conn)["v1"]["title"] == "Title v1" and items(conn)["v4"]["title"] is None


# ---- decode --------------------------------------------------------------------------------------------------------------

def model(*texts, seen: list | None = None):
    it = iter(texts)

    def create(**kw):
        if seen is not None:
            seen.append(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=next(it))], model="claude-haiku-5-5", stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=300, cache_read_input_tokens=0, cache_creation_input_tokens=0))
    api_ = SimpleNamespace(create=create, parse=create)
    return SimpleNamespace(messages=api_, beta=SimpleNamespace(messages=api_))


def picture(ok: bool = True):
    return http(lambda r: httpx.Response(200, content=b"\xff\xd8jpeg", headers={"content-type": "image/jpeg"}) if ok else httpx.Response(404))


def test_decode_reads_kept_items_best_outlier_first_with_the_picture(conn):
    a, b = add_item(conn, 1, outlier=3.5), add_item(conn, 2, outlier=9.0)
    add_item(conn, 3, kept=0)
    seen: list = []
    out = market.decode(conn, "demo", client=model(json.dumps(dna(opening="second")), json.dumps(dna(opening="first")), seen=seen), http=picture())
    assert (out["decoded"], out["pictures"], out["left"], out["stopped"]) == (2, 2, 0, None) and out["spent_usd"] > 0
    assert json.loads(conn.execute("SELECT dna FROM market_item WHERE id=?", (b,)).fetchone()[0])["opening"] == "second"  # outlier 9 went first
    assert json.loads(conn.execute("SELECT dna FROM market_item WHERE id=?", (a,)).fetchone()[0])["opening"] == "first"
    blocks = seen[0]["messages"][0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/jpeg"
    sent = json.loads(blocks[1]["text"])
    assert sent["title"] == "Title 2" and sent["picture"] is True and sent["formats"] == CFG["formats"]
    assert conn.execute("SELECT decoded_at FROM market_item WHERE id=?", (a,)).fetchone()[0] == "2026-12-05T12:00:00Z"
    assert {t for t, in conn.execute("SELECT title FROM market_event")} == {"Pictures and titles read", "Signals extracted"}
    assert market.decode(conn, "demo", client=NoTouch(), http=picture())["decoded"] == 0  # nothing left: no call


def test_decode_without_a_picture_leaves_picture_out_of_the_basis(conn):
    i = add_item(conn, 1)
    out = market.decode(conn, "demo", client=model(json.dumps(dna(basis=["title", "picture"], opening_from="picture", on_screen="BIG TEXT", visual="hands"))), http=picture(ok=False))
    d = json.loads(conn.execute("SELECT dna FROM market_item WHERE id=?", (i,)).fetchone()[0])
    assert out["pictures"] == 0 and d["basis"] == ["title"] and d["on_screen"] is None and d["visual"] is None and d["opening_from"] is None


def test_decode_blanks_a_template_that_copies_the_source_and_fixes_the_format(conn):
    i = add_item(conn, 1)
    conn.execute("UPDATE market_item SET title='I read one hundred books so you do not have to' WHERE id=?", (i,))
    market.decode(conn, "demo", client=model(json.dumps(dna(template="Why I read one hundred books so you do not have to {x}", format="hologram"))), http=picture())
    d = json.loads(conn.execute("SELECT dna FROM market_item WHERE id=?", (i,)).fetchone()[0])
    assert d["template"] is None and d["format"] == "other"


def test_a_transcript_basis_is_kept_only_when_the_words_were_stored_and_an_unknown_hook_type_is_skipped(conn):
    spoken, bare, bad = add_item(conn, 1, outlier=9.0), add_item(conn, 2, outlier=5.0), add_item(conn, 3, outlier=3.5)
    conn.execute("UPDATE market_item SET transcript=? WHERE id=?", ("The words that were spoken.", spoken))
    out = market.decode(conn, "demo", client=model(json.dumps(dna(basis=["title", "transcript"])), json.dumps(dna(basis=["transcript"])), json.dumps(dna(hook_type="nope"))), http=picture())
    assert (out["decoded"], out["failed"], out["left"]) == (2, 1, 1)
    kept = json.loads(conn.execute("SELECT dna FROM market_item WHERE id=?", (spoken,)).fetchone()[0])
    dropped = json.loads(conn.execute("SELECT dna FROM market_item WHERE id=?", (bare,)).fetchone()[0])
    assert kept["basis"] == ["title", "transcript"] and dropped["basis"] == [] and conn.execute("SELECT dna FROM market_item WHERE id=?", (bad,)).fetchone()[0] is None


def test_decode_stops_before_the_runs_spend_would_pass_the_maximum(conn, monkeypatch):
    for n in range(1, 6):
        add_item(conn, n, outlier=10 - n)
    calls = []

    def fake(role, dry_run=False, **kw):
        calls.append(dry_run)
        return SimpleNamespace(cost_usd=0.10) if dry_run else SimpleNamespace(cost_usd=0.06, parsed=market.Dna(**dna()))
    monkeypatch.setattr(llm, "call", fake)
    out = market.decode(conn, "demo", max_usd=0.20, http=picture())
    assert out["decoded"] == 2 and out["spent_usd"] == 0.12 and out["left"] == 3 and "maximum of $0.20" in out["stopped"] and out["stop_kind"] == "max"
    assert calls == [True, False, True, False, True]  # a worst-case check before every call; the third was never made


def test_decode_stops_cleanly_on_the_stop_switch_and_the_monthly_cap(conn, monkeypatch):
    add_item(conn, 1)
    db.set_setting(conn, "stop", "1")
    out = market.decode(conn, "demo", client=NoTouch(), http=picture())
    assert out["decoded"] == 0 and out["stop_kind"] == "stop" and "stop switch" in out["stopped"]
    db.set_setting(conn, "stop", "0")
    monkeypatch.setitem(config.cfg()["caps_monthly_usd"], "anthropic", 0)
    out = market.decode(conn, "demo", client=NoTouch(), http=picture())
    assert out["stop_kind"] == "cap" and "budget" in out["stopped"]


def test_decode_limit_and_max_items(conn):
    for n in range(1, 4):
        add_item(conn, n, outlier=n)
    out = market.decode(conn, "demo", client=model(json.dumps(dna())), http=picture(), limit=1)
    assert (out["decoded"], out["left"]) == (1, 2)


# ---- patterns ------------------------------------------------------------------------------------------------------------

def decoded(conn, n: int, **kw):
    return add_item(conn, n, dna=json.dumps(dna(**kw)))


def mid(n: int) -> str:
    return f"mi_{n:010d}"


def groups(*gs) -> str:
    """A model reply: each group is (existing pattern id or None, canonical template or None, member numbers)."""
    return json.dumps({"groups": [{"pattern_id": pid, "template": tpl, "why": "Because." if tpl else None, "items": [mid(n) if isinstance(n, int) else n for n in members]} for pid, tpl, members in gs]})


def pattern_of(conn, n: int):
    return conn.execute("SELECT pattern_id FROM market_item WHERE id=?", (mid(n),)).fetchone()[0]


def one_pattern(conn, n: int = 1, template: str = "I {did a big thing} so you do not have to") -> str:
    """Item n alone in a new pattern, as the model would group it."""
    market.patterns(conn, "demo", client=model(groups((None, template, [n]))))
    return pattern_of(conn, n)


def test_templates_worded_differently_are_grouped_across_accounts_into_shared_patterns(conn):
    for n, t in ((1, "{A hostile thing happened} in public. {They} did not {react}."), (2, "{Something awful happened} to {someone} and {they} stayed calm"),
                 (3, "Before {a milestone}, most {people} find out {a lesson} the hard way"), (4, "{Someone} lost {a thing} and {they} stayed calm anyway")):
        decoded(conn, n, template=t, format="list" if n == 4 else "text on footage")
    decoded(conn, 5, template=None)
    conn.execute("UPDATE market_item SET kept=0 WHERE id=?", (mid(5),))
    seen: list = []
    out = market.patterns(conn, "demo", client=model(groups((None, "{Something bad happened} to {someone} and {they} stayed calm", [1, 2, 4]), (None, "Before {a milestone}, people learn {a lesson} the costly way", [3])), seen=seen))
    assert (out["patterns"], out["new"], out["linked"], out["grouped"], out["left"], out["stopped"]) == (2, 2, 4, 4, 0, None) and out["spent_usd"] > 0
    assert len({pattern_of(conn, n) for n in (1, 2, 4)}) == 1 and pattern_of(conn, 3) != pattern_of(conn, 1) and pattern_of(conn, 5) is None
    row = conn.execute("SELECT * FROM market_pattern WHERE id=?", (pattern_of(conn, 1),)).fetchone()
    assert row["format"] == "text on footage" and row["hook_type"] == "promise" and row["status"] == "new" and row["why"] == "Because."  # the most common among its members
    assert row["id"] == market.pattern_id("promise", "text on footage", "{Something bad happened} to {someone} and {they} stayed calm")
    sent = json.loads(seen[0]["messages"][0]["content"])
    assert sent["existing_patterns"] == [] and [i["id"] for i in sent["items"]] == [mid(n) for n in (1, 2, 3, 4)] and "Title 1" not in json.dumps(sent)  # no source wording goes out
    assert [r[0] for r in conn.execute("SELECT title FROM market_event ORDER BY id")] == ["Pattern library refreshed", "Your pick is needed"]
    assert market.patterns(conn, "demo", client=NoTouch())["grouped"] == 0  # nothing left to group: no call


def test_a_new_reel_joins_an_existing_approved_pattern_and_the_tick_survives(conn):
    decoded(conn, 1)
    pid = one_pattern(conn)
    market.decide(conn, "demo", pid, "approve")
    decoded(conn, 2, template="{I tried a lot} and you can skip it")
    seen: list = []
    out = market.patterns(conn, "demo", client=model(groups((pid, None, [2])), seen=seen))
    assert pattern_of(conn, 2) == pid and out["patterns"] == 1 and conn.execute("SELECT status FROM market_pattern").fetchone()[0] == "approved"
    assert json.loads(seen[0]["messages"][0]["content"])["existing_patterns"] == [{"id": pid, "template": "I {did a big thing} so you do not have to", "hook_type": "promise"}]


def test_ids_the_model_drops_or_invents_are_ignored_and_the_dropped_item_is_sent_again(conn):
    decoded(conn, 1)
    decoded(conn, 2, template="{Another} move")
    out = market.patterns(conn, "demo", client=model(groups((None, "{A} move", [1, "mi_invented", 1]))))
    assert (pattern_of(conn, 1) is not None, pattern_of(conn, 2)) == (True, None) and (out["grouped"], out["left"]) == (1, 1)
    seen: list = []
    market.patterns(conn, "demo", client=model(groups((None, "{Another} move", [2])), seen=seen))
    assert [i["id"] for i in json.loads(seen[0]["messages"][0]["content"])["items"]] == [mid(2)] and pattern_of(conn, 2) is not None


def test_a_canonical_template_that_copies_the_sources_is_replaced_or_the_group_skipped(conn):
    decoded(conn, 1, template="{A short} promise")
    conn.execute("UPDATE market_item SET title='I tried every habit book so you do not have to' WHERE id=?", (mid(1),))
    market.patterns(conn, "demo", client=model(groups((None, "Why I tried every habit book so you do not have to {x}", [1]))))
    assert conn.execute("SELECT template FROM market_pattern").fetchone()[0] == "{A short} promise"  # the member's own, already checked, template stands in
    decoded(conn, 2, template="I tried every habit book so you do not have to {x}")
    conn.execute("UPDATE market_item SET title='I tried every habit book so you do not have to' WHERE id=?", (mid(2),))
    market.patterns(conn, "demo", client=model(groups((None, "I tried every habit book so you do not have to", [2]))))
    assert pattern_of(conn, 2) is None  # both copy: left ungrouped


def test_items_that_are_not_kept_lose_their_pattern(conn):
    decoded(conn, 1)
    pid = one_pattern(conn)
    conn.execute("UPDATE market_item SET kept=0")  # for example the language rule dropped it
    out = market.patterns(conn, "demo", client=NoTouch())
    assert pattern_of(conn, 1) is None and out["patterns"] == 0 and conn.execute("SELECT COUNT(*) FROM market_pattern WHERE id=?", (pid,)).fetchone()[0] == 0


def test_a_lone_reel_in_an_old_exact_template_pattern_is_regrouped_once(conn):
    decoded(conn, 1)
    decoded(conn, 2, template="{Other wording} entirely")
    for n in (1, 2):  # as the first version of the engine left them: one pattern per reel
        conn.execute("INSERT INTO market_pattern(id,app,hook_type,format,template,status,created_at,updated_at) VALUES(?,?,?,?,?,'new','x','x')", (f"mp_old{n}", "demo", "promise", "text on footage", "T"))
        conn.execute("UPDATE market_item SET pattern_id=? WHERE id=?", (f"mp_old{n}", mid(n)))
    out = market.patterns(conn, "demo", client=model(groups((None, "{One} move", [1, 2]))))
    assert pattern_of(conn, 1) == pattern_of(conn, 2) and out["patterns"] == 1 and not conn.execute("SELECT 1 FROM market_pattern WHERE id LIKE 'mp_old%'").fetchone()
    market.patterns(conn, "demo", client=NoTouch())  # the item has been through the grouping: no second call


def test_grouping_stops_before_its_spend_would_pass_the_ceiling_and_keeps_what_is_grouped(conn, monkeypatch):
    for n in range(1, 5):
        decoded(conn, n, template=f"{{T{n}}} move")
    monkeypatch.setattr(market, "CHUNK", 2)
    calls = []

    def fake(role, dry_run=False, **kw):
        calls.append(dry_run)
        return SimpleNamespace(cost_usd=0.30) if dry_run else SimpleNamespace(cost_usd=0.25, parsed=market.Groups(groups=[market.Group(pattern_id=None, template="{A} move", why="w", items=[mid(1), mid(2)])]))
    monkeypatch.setattr(llm, "call", fake)
    out = market.patterns(conn, "demo")
    assert out["spent_usd"] == 0.25 and out["stop_kind"] == "max" and "grouping maximum of $0.50" in out["stopped"] and out["grouped"] == 2 and out["left"] == 2
    assert calls == [True, False, True] and pattern_of(conn, 1) == pattern_of(conn, 2) is not None and pattern_of(conn, 3) is None


def test_grouping_stops_cleanly_on_the_stop_switch_and_the_monthly_cap(conn, monkeypatch):
    decoded(conn, 1)
    db.set_setting(conn, "stop", "1")
    assert market.patterns(conn, "demo", client=NoTouch())["stop_kind"] == "stop"
    db.set_setting(conn, "stop", "0")
    monkeypatch.setitem(config.cfg()["caps_monthly_usd"], "anthropic", 0)
    out = market.patterns(conn, "demo", client=NoTouch())
    assert out["stop_kind"] == "cap" and pattern_of(conn, 1) is None


def test_decide_records_only_the_tick(conn):
    decoded(conn, 1)
    pid = one_pattern(conn)
    before = list(conn.execute("SELECT * FROM asset"))
    assert market.decide(conn, "demo", pid, "approve") == {"ok": True, "status": "approved"}
    assert conn.execute("SELECT decided_at FROM market_pattern").fetchone()[0] == "2026-12-05T12:00:00Z"
    assert market.decide(conn, "demo", pid, "reject")["status"] == "rejected" and market.decide(conn, "demo", pid, "hold")["status"] == "held"
    assert market.decide(conn, "demo", pid, "reset") == {"ok": True, "status": "new"} and conn.execute("SELECT decided_at FROM market_pattern").fetchone()[0] is None
    assert list(conn.execute("SELECT * FROM asset")) == before
    for bad, why in (("nope", "Unknown choice"),):
        with pytest.raises(market.Declined, match=why):
            market.decide(conn, "demo", pid, bad)
    with pytest.raises(market.Declined, match="no such pattern"):
        market.decide(conn, "demo", "mp_missing", "approve")


# ---- write ---------------------------------------------------------------------------------------------------------------

@pytest.fixture
def approved(conn, lenv):  # noqa: F811
    decoded(conn, 1, template="I {tried a lot} for you, so skip the {work}")
    conn.execute("UPDATE market_item SET title='I tried a very big thing so you do not have to' WHERE video_id='x1'")
    return one_pattern(conn, 1, "I {tried a lot} for you, so skip the {work}")


LINES = ["Franklin fixed one habit a week and let the rest wait", "I tried a very big thing so you do not have to guess today", "A SCANHIT line about the book",
         "This guaranteed trick changes everything", "Franklin kept a ledger of his flaws and scored himself each night", "Thirteen virtues, one page, and a pencil: that was his whole system",
         "Franklin fixed one habit a week and let the rest wait", "Ben's old trick for a calmer week"]


def test_write_needs_an_approved_pattern_and_a_known_book(conn, approved):
    with pytest.raises(market.Declined, match="Tick the pattern first"):
        market.write_openings(conn, "demo", approved, "014", client=NoTouch())
    market.decide(conn, "demo", approved, "approve")
    with pytest.raises(market.Declined, match="Book 999"):
        market.write_openings(conn, "demo", approved, "999", client=NoTouch())
    with pytest.raises(market.Declined, match="no such pattern"):
        market.write_openings(conn, "demo", "mp_missing", "014", client=NoTouch())


def test_write_drops_copies_banned_and_flagged_lines_and_stores_the_first_three_as_openings(conn, approved):
    market.decide(conn, "demo", approved, "approve")
    seen: list = []
    out = market.write_openings(conn, "demo", approved, "014", client=model(json.dumps({"lines": LINES}), seen=seen))
    texts = [o["text"] for o in out["openings"]]
    assert out["ok"] and texts == [LINES[0], LINES[4], LINES[5]] and out["usd"] > 0  # copy, SCANHIT, guaranteed and the repeat are gone; three kept in order
    sent = json.loads(seen[0]["messages"][0]["content"])
    assert sent["pattern"]["template"].startswith("I {tried a lot}") and sent["count"] == 12 and sent["book"]["code"] == "014" and sent["book"]["title"] == "The Book"
    assert "I tried a very big thing" not in json.dumps(sent)  # the source's wording is not sent to the writer
    view = api.parts_view(conn, "demo", kind="opening")
    stored = {p["id"]: p for p in view["parts"]}
    assert [stored[o["id"]]["text"] for o in out["openings"]] == texts and {stored[o["id"]]["book"] for o in out["openings"]} == {"014"}
    assert {stored[o["id"]]["source"] for o in out["openings"]} == {"market pattern"} and {stored[o["id"]]["hook_type"] for o in out["openings"]} == {"promise"}
    tags = json.loads(conn.execute("SELECT tags FROM asset WHERE id=?", (out["openings"][0]["id"],)).fetchone()[0])
    assert tags["pattern"] == approved and tags["part"] == "opening" and out["openings"][0]["id"] == parts.part_id("opening", parts.normal(LINES[0]))
    assert [o["text"] for o in api.patterns_view(conn, "demo")["patterns"][0]["openings"]] == texts


def longer_wins(r: httpx.Request) -> httpx.Response:
    user = json.loads(json.loads(r.content)["messages"][-1]["content"])
    return httpx.Response(200, json={"choices": [{"message": {"content": "A" if len(user["A"]) >= len(user["B"]) else "B"}}]})


def test_write_ranks_the_lines_with_the_judge_only_after_its_exam_passed(conn, approved):
    market.decide(conn, "demo", approved, "approve")
    judge_http = http(longer_wins)
    plain = market.write_openings(conn, "demo", approved, "014", client=model(json.dumps({"lines": LINES})), http=judge_http)
    assert plain["judged"] is False and [o["text"] for o in plain["openings"]] == [LINES[0], LINES[4], LINES[5]]  # no exam: the writer's order stands
    conn.execute("DELETE FROM asset WHERE kind='part'")
    db.set_setting(conn, "judge.exam.local:gemma4:31b", json.dumps({"passed": False, "model": "local:gemma4:31b"}))
    assert market.write_openings(conn, "demo", approved, "014", client=model(json.dumps({"lines": LINES})), http=judge_http)["judged"] is False  # an exam that failed does not count
    db.set_setting(conn, "judge.exam.local:gemma4:31b", json.dumps({"passed": True, "model": "local:gemma4:31b", "correct": 0.7, "pairs": 150}))
    conn.execute("DELETE FROM asset WHERE kind='part'")
    out = market.write_openings(conn, "demo", approved, "014", client=model(json.dumps({"lines": LINES})), http=judge_http)
    survivors = [LINES[0], LINES[4], LINES[5], LINES[7]]
    assert out["ok"] and out["judged"] is True and [o["text"] for o in out["openings"]] == sorted(survivors, key=len, reverse=True)[:3] and out["usd"] > 0


def test_write_says_so_when_no_line_passes(conn, approved):
    market.decide(conn, "demo", approved, "approve")
    out = market.write_openings(conn, "demo", approved, "014", client=model(json.dumps({"lines": ["SCANHIT one", "SCANHIT two"]})))
    assert out["ok"] is False and "None of the 2 lines" in out["reason"] and conn.execute("SELECT COUNT(*) FROM asset WHERE kind='part'").fetchone()[0] == 0


# ---- a run ---------------------------------------------------------------------------------------------------------------

@pytest.fixture
def steps(monkeypatch):
    order = []
    for name, extra in (("sweep", {"stopped": None}), ("gate", {}), ("decode", {"spent_usd": 0.41, "stopped": None, "stop_kind": None}), ("patterns", {"spent_usd": 0.07, "stopped": None, "stop_kind": None})):
        monkeypatch.setitem(market.STEPS, name, lambda conn, app, name=name, extra=extra: order.append(name) or extra)
    return order


def test_a_run_goes_through_the_four_steps_and_records_its_state(conn, steps):
    out = market.run("demo")
    state = market.run_state(conn)
    assert steps == ["sweep", "gate", "decode", "patterns"] and out["state"] == "idle"
    assert (state["state"], state["spent_usd"], state["started_at"], state["finished_at"], state["step"]) == ("idle", 0.48, "2026-12-05T12:00:00Z", "2026-12-05T12:00:00Z", None)


def test_only_one_run_goes_at_a_time_and_a_dead_one_expires(conn, steps):
    market.claim(conn, "demo")
    with pytest.raises(market.Declined, match="already going"):
        market.claim(conn, "demo")
    with pytest.raises(market.Declined, match="already going"):
        market.run("demo")
    assert steps == []
    db.set_setting(conn, market.RUN_KEY, json.dumps({"demo": {"state": "running", "started_at": "2026-12-05T08:00:00Z"}}))  # 4 hours ago: the process died
    market.claim(conn, "demo")
    assert market.running(market.run_state(conn))


def test_a_run_is_refused_and_stopped_by_the_stop_switch(conn, steps, monkeypatch):
    db.set_setting(conn, "stop", "1")
    with pytest.raises(market.Declined, match="stop switch"):
        market.run("demo")
    db.set_setting(conn, "stop", "0")
    monkeypatch.setitem(market.STEPS, "gate", lambda c, a: db.set_setting(c, "stop", "1") or {})  # the owner stops it mid-run
    out = market.run("demo")
    assert out["state"] == "stopped" and "stop switch" in out["note"] and market.run_state(conn)["state"] == "stopped"


def test_a_step_that_breaks_is_recorded_not_lost(conn, steps, monkeypatch):
    def boom(c, a):
        raise RuntimeError("YouTube is down")
    monkeypatch.setitem(market.STEPS, "gate", boom)
    out = market.run("demo")
    assert out["state"] == "stopped" and "YouTube is down" in out["note"] and steps == ["sweep"]


def test_start_run_returns_at_once_and_a_second_start_is_refused(conn, monkeypatch):
    go, done = threading.Event(), threading.Event()

    def fake_run(app, claimed=False):
        go.wait(5)
        done.set()
    monkeypatch.setattr(market, "run", fake_run)
    assert market.start_run("demo") == {"ok": True, "state": "running"}
    with pytest.raises(market.Declined, match="already going"):
        market.start_run("demo")
    go.set()
    assert done.wait(5)


def test_the_market_config_is_not_an_app():
    assert "demo.market" not in config.apps() and "demo" in config.apps()
    assert market.configured("demo") and not market.configured("nope")
    real = yaml.safe_load((config.ROOT / "apps/demo.market.yaml").read_text())
    assert real["decode"] == {"max_items": 250, "max_usd": 5.0, "role": "parse"} and real["write"] == {"lines": 12, "keep": 3, "role": "worker"} and len(market.phrases(real)) == 12 and "phrases" not in real


# ---- the command line ------------------------------------------------------------------------------------------------------

def test_cc_market_runs_each_step_by_hand(conn, capsys, monkeypatch):
    from cc import cli
    add_item(conn, 1, outlier=None)
    seen = []
    monkeypatch.setattr(market, "sweep", lambda c, app, client=None: seen.append("sweep") or {"stored": 0})
    monkeypatch.setattr(market, "decode", lambda c, app, max_usd=None, client=None, limit=None, http=None: seen.append(("decode", max_usd, limit)) or {"decoded": 0})
    for argv in (["market", "sweep"], ["market", "gate"], ["market", "decode", "--max-usd", "0.5", "--limit", "3"], ["market", "patterns"], ["market", "status"]):
        assert cli.main([*argv, "--app", "demo"]) == 0
    out = capsys.readouterr().out
    assert seen == ["sweep", ("decode", 0.5, 3)] and '"captured": 1' in out and '"total": 1' in out
    with pytest.raises(SystemExit, match="--max-usd and --limit go with decode"):
        cli.main(["market", "sweep", "--limit", "3"])
    db.set_setting(conn, "stop", "1")
    with pytest.raises(SystemExit, match="stop switch"):
        cli.main(["market", "run", "--app", "demo"])


# ---- one card from one pattern -----------------------------------------------------------------------------------------------

VERDICT = json.dumps({"scores": [{"index": 0, "score": 9, "reasons": ["clear test"]}]})
TEMPLATE = "I {tried a lot} for you, so skip the {work}"


def ending(conn, text: str) -> str:
    pid = parts.part_id("ending", text)
    conn.execute("INSERT INTO asset(id,app,kind,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?)", (pid, "demo", "part", text, json.dumps({"part": "ending", "text": text}), "stored", db.iso()))
    return pid


@pytest.fixture
def one(conn, lenv, monkeypatch):  # noqa: F811
    """A pattern two accounts use, waiting for the owner's tick, with one stored ending and the lane's review and critic fakes in place."""
    board = {"app": "demo", "as_of": "2026-12-07", "numbers": [], "binding": {"key": "x", "why": "x"}, "gates": [], "health": []}
    monkeypatch.setattr(mix, "state", SimpleNamespace(scoreboard=lambda c, a: board, metric_ids=lambda c, a: set()))
    monkeypatch.setattr(brain, "snapshot", lambda c, a: {"app": a})
    for n in (1, 2):
        decoded(conn, n, template=TEMPLATE)
    conn.execute("UPDATE market_item SET title='I tried a very big thing so you do not have to' WHERE video_id='x1'")
    market.patterns(conn, "demo", client=model(groups((None, TEMPLATE, [1, 2]))))
    ending(conn, "Start free with a preview")
    return pattern_of(conn, 1)


def waiting_cards(conn):
    return [r["id"] for r in conn.execute("SELECT id FROM mission WHERE status='waiting'")]


def book_lines(code: str) -> list[str]:
    return [f"A different line {i} about the habit for book {code}" for i in range(3)]


def click(conn, pid, codes=("014", "018"), verdict=VERDICT, seen=None):
    """One click with a fake model: one writer reply for each book named (in the order the books are written), then the critic's."""
    return market.pattern_card(conn, "demo", pid, client=model(*[json.dumps({"lines": book_lines(c)}) for c in codes], verdict, seen=seen))


@pytest.fixture
def four(one, lenv):  # noqa: F811
    """The pool grows from two books to four (the same films copied), each with its own title."""
    import shutil
    for code, slug in (("019", "019-z"), ("020", "020-w")):
        shutil.copytree(lenv.tmp / "stories" / "014-x", lenv.tmp / "stories" / slug)
        (lenv.tmp / "stories" / slug / "book.json").write_text(json.dumps({"title": f"{int(code)}. Book {code}", "category": "Mind & Relationships"}))
        lenv.cfg["books"].append({"slug": slug, "music": "bed.mp3"})
    (lenv.tmp / "stories" / "014-x" / "book.json").write_text(json.dumps({"title": "14. Book 014", "category": "Mind & Relationships"}))
    (lenv.tmp / "stories" / "018-y" / "book.json").write_text(json.dumps({"title": "18. Book 018", "category": "Mind & Relationships"}))
    return one


def plan_of(conn, mid):
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])
    return card, next(s["input"] for s in card["steps"] if s["type"] == "reels.write")


def test_one_click_makes_seven_reels_one_a_day_across_the_four_books(conn, four):
    conn.execute("INSERT INTO asset(id,app,kind,mission_id,tags,status,created_at) VALUES('old1','demo','reel','m_old',?,'booked',?)", (json.dumps({"spec": {"book": "014-x", "chapter": 1}}), db.iso()))
    seen: list = []
    before = conn.execute("SELECT COALESCE(MAX(id), 0) FROM spend").fetchone()[0]
    out = click(conn, four, ("014", "018", "019", "020"), seen=seen)
    assert out["ok"] and out["videos"] == 7 and len(seen) == 5 and out["critic"] == {"score": 9.0, "pass_mark": 8.0}  # one writer call per book, one critic call
    assert out["usd"] > 0 and out["usd"] == round(conn.execute("SELECT SUM(usd) FROM spend WHERE id>?", (before,)).fetchone()[0], 4)
    assert out["title"] == f"Seven reels on the pattern “{TEMPLATE}”"
    assert out["openings"] == [book_lines(c)[i] for i, c in ((0, "014"), (0, "018"), (0, "019"), (0, "020"), (1, "014"), (1, "018"), (1, "019"))]
    assert tuple(conn.execute("SELECT status, decided_at FROM market_pattern WHERE id=?", (four,)).fetchone()) == ("approved", "2026-12-05T12:00:00Z")
    card, write = plan_of(conn, out["id"])
    m = conn.execute("SELECT status, title FROM mission WHERE id=?", (out["id"],)).fetchone()
    assert tuple(m) == ("waiting", out["title"]) and (card["days"], write["per_day"], write["formats"], write["hook_type"]) == (7, 1, ["text_hook"], "promise")
    books = [v["book"][:3] for v in write["plan"]]
    assert books == ["014", "018", "019", "020", "014", "018", "019"] and len(set(write["books"])) == 4  # a book comes back only after the other three
    assert [v["chapter"] for v in write["plan"]] == [2, 1, 1, 1, 3, 2, 2]  # least used first: 014's chapter 1 has a reel already
    assert len({v["ending"]["id"] for v in write["plan"]}) == 1 and write["plan"][0]["ending"]["text"] == "Start free with a preview"
    assert [v["opening"]["text"] for v in write["plan"]] == out["openings"]
    assert "seven reels, one a day, on Book 014, Book 018, Book 019 and Book 020" in card["why"] and f"“{TEMPLATE}” is used in 2 accounts" in card["why"]
    crit = json.loads(conn.execute("SELECT critic FROM mission WHERE id=?", (out["id"],)).fetchone()[0])
    assert crit["asked_by_owner"] is True and crit["score"] == 9.0
    view = api.patterns_view(conn, "demo")["patterns"][0]
    assert view["cards"] == [{"id": out["id"], "title": out["title"], "status": "waiting"}]


def test_the_book_posted_longest_ago_goes_first_and_the_gap_limits_the_cycle(conn, four, monkeypatch):
    add_post(conn, "b1", book="014")  # 014 posted ten days ago; the other three never
    out = click(conn, four, ("018", "019", "020", "014"))
    assert out["ok"]
    _, write = plan_of(conn, out["id"])
    assert [v["book"][:3] for v in write["plan"]] == ["018", "019", "020", "014", "018", "019", "020"]
    conn.execute("UPDATE mission SET status='declined'")
    monkeypatch.setitem(config.cfg()["limits"], "same_book_gap_days", 6)  # more days than books: each book once, never twice inside the gap
    out = click(conn, four, ())
    assert out["ok"] and out["videos"] == 4 and out["title"].startswith("Four reels on the pattern")


def test_a_book_with_no_usable_opening_is_left_out_and_fewer_than_two_books_decline(conn, four):
    bad = json.dumps({"lines": ["SCANHIT one", "SCANHIT two"]})
    out = market.pattern_card(conn, "demo", four, client=model(json.dumps({"lines": book_lines("014")}), json.dumps({"lines": book_lines("018")}), bad, json.dumps({"lines": book_lines("020")}), VERDICT))
    assert out["ok"] and out["videos"] == 3
    _, write = plan_of(conn, out["id"])
    assert [v["book"][:3] for v in write["plan"]] == ["014", "018", "020"]
    conn.execute("UPDATE mission SET status='declined'")
    conn.execute("DELETE FROM asset WHERE kind='part' AND json_extract(tags,'$.part')='opening'")
    none = market.pattern_card(conn, "demo", four, client=model(bad, bad, bad, bad))
    assert none["ok"] is False and "Fewer than two books got an opening line" in none["reason"] and none["usd"] > 0


def test_stored_openings_no_card_uses_are_reused_without_a_writer_call(conn, one):
    for code in ("014", "018"):
        for i in range(2):
            text = f"Stored line {i} for {code}"
            conn.execute("INSERT INTO asset(id,app,kind,title,tags,status,created_at) VALUES(?,?,?,?,?,?,?)", (parts.part_id("opening", text), "demo", "part", text,
                         json.dumps({"part": "opening", "text": text, "book": code, "pattern": one}), "stored", db.iso()))
    market.decide(conn, "demo", one, "approve")
    seen: list = []
    out = market.pattern_card(conn, "demo", one, client=model(VERDICT, seen=seen))
    assert out["ok"] and len(seen) == 1 and out["videos"] == 2 and out["openings"] == ["Stored line 1 for 014", "Stored line 1 for 018"]  # the critic only; the newest of each book
    assert [o["text"] for o in market._openings(conn, "demo", one, "014")] == ["Stored line 0 for 014"]  # the one the card uses is taken
    conn.execute("UPDATE mission SET status='declined'")
    assert [o["text"] for o in market._openings(conn, "demo", one, "014")] == ["Stored line 1 for 014", "Stored line 0 for 014"]


def test_a_click_is_declined_in_plain_words_and_changes_nothing(conn, one):
    market.decide(conn, "demo", one, "reject")
    assert market.pattern_card(conn, "demo", one, client=NoTouch())["reason"] == "You rejected this pattern. Undo that first."
    assert market.pattern_card(conn, "demo", "mp_missing", client=NoTouch())["reason"] == "There is no such pattern."
    market.decide(conn, "demo", one, "reset")
    conn.execute("DELETE FROM asset WHERE kind='part'")
    out = market.pattern_card(conn, "demo", one, client=NoTouch())
    assert out["ok"] is False and "No closing line is stored" in out["reason"] and out["usd"] == 0
    assert conn.execute("SELECT status FROM market_pattern WHERE id=?", (one,)).fetchone()[0] == "new" and conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 0


def test_only_one_card_per_pattern_is_open_at_a_time(conn, one):
    assert click(conn, one)["ok"]
    again = market.pattern_card(conn, "demo", one, client=NoTouch())
    assert again["ok"] is False and "already waiting, approved, running or paused" in again["reason"]
    conn.execute("UPDATE mission SET status='done'")
    assert market.pattern_cards(conn, "demo") == {}


def test_a_card_below_the_pass_mark_still_waits_with_its_score_for_the_owner(conn, one):
    out = click(conn, one, verdict=json.dumps({"scores": [{"index": 0, "score": 4.5, "reasons": ["only one source account"]}]}))
    assert out["ok"] and out["critic"] == {"score": 4.5, "pass_mark": 8.0}
    row = conn.execute("SELECT status, critic FROM mission WHERE id=?", (out["id"],)).fetchone()
    assert row["status"] == "waiting" and json.loads(row["critic"]) == {"by": "model", "score": 4.5, "reasons": ["only one source account"], "asked_by_owner": True}
    c = api.queue(conn, "demo")["waiting"][0]["critic"]
    assert (c["score"], c["pass_mark"], c["asked_by_owner"]) == (4.5, 8.0, True)


def test_the_ending_with_the_best_measured_result_is_chosen_else_the_first_stored(conn, one):
    other = ending(conn, "Link in bio")
    first, second = sorted([parts.part_id("ending", "Start free with a preview"), other])
    rc = reels.rcfg("demo")
    assert market._ending(conn, "demo", rc)["id"] == first
    add_post(conn, "e1", ratio=0.8)
    conn.execute("UPDATE asset SET tags=json_set(tags, '$.parts', json(?)) WHERE id='a_e1'", (json.dumps([second]),))
    assert market._ending(conn, "demo", rc)["id"] == second


def test_a_pattern_with_no_format_of_ours_falls_back_to_text_hook(conn, one):
    rc = reels.rcfg("demo")
    assert market.card_format(rc, {"format": "text on footage"}) == "text_hook" and market.card_format(rc, {"format": "slideshow"}) == "promo"
    assert market.card_format(rc, {"format": "talking head"}) == "text_hook" and market.card_format(rc, {"format": "list"}) == "text_hook"
    assert market.card_format({**rc, "formats": {f: {**v, "needs_buy": "x"} for f, v in rc["formats"].items()}}, {"format": "list"}) is None


def test_the_sheet_of_a_pattern_card_lists_every_video_with_its_book_chapter_and_time(conn, four):
    for n in (3, 4, 5, 6):  # more source reels than the four the sheet shows
        decoded(conn, n, template=TEMPLATE)
        conn.execute("UPDATE market_item SET pattern_id=?, outlier=? WHERE id=?", (four, float(n), mid(n)))
    out = click(conn, four, ("014", "018", "019", "020"))
    card = api.queue(conn, "demo")["waiting"][0]
    assert card["brief"]["source"]["reference"] == four and card["brief"]["source"]["facts"]["pattern"] == TEMPLATE
    sheet = card["sheet"]
    assert [k for k in sheet][:5] == ["script", "shots", "voice", "music", "price"] and {"ours", "made", "posting", "source"} <= set(sheet)
    ours = sheet["ours"]
    assert (ours["book"], ours["chapter"], ours["chapter_title"], ours["format"], ours["seconds"]) == ("Book 014, Book 018, Book 019, Book 020", None, None, "text_hook", "10 to 45")
    assert (ours["opening"], ours["closing"]) == (book_lines("014")[0], "Start free with a preview")
    v = ours["videos"]
    assert [x["n"] for x in v] == list(range(1, 8)) and [x["book"] for x in v][:5] == ["Book 014", "Book 018", "Book 019", "Book 020", "Book 014"]
    assert v[0]["chapter"] == 1 and v[0]["chapter_title"] == "Chapter 1 title" and v[0]["opening"] == out["openings"][0] and all(x["when"].endswith("Z") for x in v)
    assert [x["when"] for x in v] == sorted(x["when"] for x in v) and sheet["posting"]["when"] == v[0]["when"]
    assert [b["at"] for b in ours["beats"]] == ["0 to 3 s", "2.5 s to the end", "last 2.6 to 0.4 s", "throughout"] and "own finished films" in sheet["made"]["how"] and sheet["made"]["note"] is None
    src = sheet["source"]
    assert src["pattern"]["id"] == four and src["pattern"]["reels"] == 6 and [r["outlier"] for r in src["reels"]] == [6.0, 5.0, 4.0, 4.0]
    assert card["pipeline"] is None and card["id"] == out["id"]


def test_the_writer_uses_each_planned_videos_own_book_and_chapter(conn, four, monkeypatch):
    out = click(conn, four, ("014", "018", "019", "020"))
    _, inp = plan_of(conn, out["id"])
    seen, books = [], []

    def call(role, **kw):
        brief = json.loads(kw["user_content"])
        seen.append(brief)
        return SimpleNamespace(parsed=reels.ReelBatch(reels=[reel(posts=[reels.Post(channel=c, caption="A caption.", title="") for c in ("instagram", "tiktok", "youtube")])]), cost_usd=0.0)
    monkeypatch.setattr(llm, "call", call)
    for day in (1, 2):
        jid = jobs.enqueue(conn, "reels.write", inp, app="demo", mission_id=out["id"], idem_key=f"{out['id']}:{day}:0:w")
        reels.write(jobs.Ctx(conn, conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone(), inp, False, config.cfg()))
    rows = {r["id"]: json.loads(r["tags"])["spec"] for r in conn.execute("SELECT id, tags FROM asset WHERE kind='reel' AND mission_id=?", (out["id"],))}
    assert [rows[f"{out['id']}-d{d}-0"]["book"] for d in (1, 2)] == ["014-x", "018-y"] and rows[f"{out['id']}-d2-0"]["hook_text"] == out["openings"][1]
    assert [[b["slug"] for b in x["books"]] for x in seen] == [["014-x"], ["018-y"]] and [list(x["books"][0]["chapters"]) for x in seen] == [["1"], ["1"]]
    assert seen[1]["fixed"][0]["book"] == "018-y" and rows[f"{out['id']}-d2-0"]["ending_text"] == "Start free with a preview"


def test_a_card_made_in_a_format_the_source_does_not_use_says_so(conn, one):
    conn.execute("UPDATE market_pattern SET format='slideshow' WHERE id=?", (one,))
    click(conn, one)
    sheet = api.queue(conn, "demo")["waiting"][0]["sheet"]
    assert sheet["ours"]["format"] == "promo" and sheet["made"]["note"] is None  # slideshow is promo's own column
    conn.execute("UPDATE market_pattern SET format='talking head' WHERE id=?", (one,))
    note = api.queue(conn, "demo")["waiting"][0]["sheet"]["made"]["note"]
    assert "“talking head” reels, which we do not make that way, so this is made as promo" in note


def test_a_lane_that_cannot_book_yet_says_why_and_never_breaks_the_queue(conn, one, monkeypatch):
    click(conn, one)
    monkeypatch.setattr(mix, "schedule", lambda *a, **k: (_ for _ in ()).throw(ValueError("no free slot in the next 400 days for instagram")))
    post = api.queue(conn, "demo")["waiting"][0]["sheet"]["posting"]
    assert post["when"] is None and post["note"].endswith("The lane cannot book yet: no free slot in the next 400 days for instagram")


def test_the_card_price_is_worked_out_without_a_model_and_remembered_for_ten_minutes(conn, one, monkeypatch):
    api._card_costs.clear()
    asked = []
    monkeypatch.setattr(llm, "call", lambda *a, **k: asked.append(k["dry_run"]) or SimpleNamespace(cost_usd=0.01))
    monkeypatch.setattr(brain, "_ask", lambda *a, **k: asked.append(k["dry_run"]) or SimpleNamespace(cost_usd=0.02))
    card = api.patterns_view(conn, "demo")["card"]
    assert card["usd"] == 0.04 and card["what"].startswith("The most one click can cost") and "each of the 2 books" in card["what"] and "nothing was called" in card["what"] and asked == [True, True]
    assert api.patterns_view(conn, "demo")["card"] == card and asked == [True, True]  # the second read used the memory
    api._card_costs.clear()
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(llm.PromptUnavailable("no prompt")))
    assert api.patterns_view(conn, "demo")["card"]["usd"] is None  # nothing to read and nothing spent before
    api._card_costs.clear()
    db.add_spend(conn, "anthropic", 0.05, app="demo", label="market openings")
    db.add_spend(conn, "anthropic", 0.02, app="demo", label=brain.CRITIC)
    db.add_spend(conn, "anthropic", 0.01, app="demo", label=brain.CRITIC)
    past = api.patterns_view(conn, "demo")["card"]
    assert past["usd"] == 0.12 and "largest" in past["what"]


# ---- old numbers block a card, and a free refresh -----------------------------------------------------------------------------

def sick(monkeypatch, *rows):
    board = {"app": "demo", "as_of": "2026-12-07", "numbers": [], "binding": {"key": "x", "why": "x"}, "gates": [], "health": list(rows)}
    monkeypatch.setattr(mix, "state", SimpleNamespace(scoreboard=lambda c, a: board, metric_ids=lambda c, a: set(), FRESH_DAYS=2))


OLD = [{"key": "source:appleads", "ok": False, "newest": "2026-12-03", "detail": "x"}, {"key": "source:asc", "ok": False, "newest": "2026-12-01", "detail": "x"},
       {"key": "source:posthog", "ok": True, "newest": "2026-12-05", "detail": "x"}]


def test_card_block_says_in_plain_words_which_numbers_are_old_and_which_check_fails(conn, monkeypatch):
    sick(monkeypatch, {"key": "drive", "ok": True, "detail": "external drive mounted"})
    assert mix.card_block(conn, "demo") is None
    sick(monkeypatch, *OLD)
    assert mix.card_block(conn, "demo") == {"stale": ["Apple Ads", "App Store Connect"], "reason": "The numbers from Apple Ads and App Store Connect are more than 2 days old "
            "(newest day: 3 Dec). The app makes no new cards on old numbers. Refresh the numbers, then try again."}
    sick(monkeypatch, {"key": "drive", "ok": False, "detail": "drive not mounted"}, {"key": "source:posthog_web", "ok": False, "newest": None, "detail": "x"})
    b = mix.card_block(conn, "demo")
    assert b["stale"] == ["the website's PostHog"] and "(newest day: none)" in b["reason"] and b["reason"].endswith("A health check is failing: drive not mounted. The app makes no new cards until it passes.")


def test_a_click_on_old_numbers_is_declined_before_the_pattern_is_ticked_or_anything_is_paid(conn, one, monkeypatch):
    sick(monkeypatch, *OLD)
    out = market.pattern_card(conn, "demo", one, client=NoTouch())
    assert out["ok"] is False and out["usd"] == 0 and out["reason"].startswith("The numbers from Apple Ads and App Store Connect are more than 2 days old")
    assert conn.execute("SELECT status FROM market_pattern WHERE id=?", (one,)).fetchone()[0] == "new" and conn.execute("SELECT COUNT(*) FROM asset WHERE kind='part'").fetchone()[0] == 1


def test_a_refresh_starts_once_runs_the_five_sources_and_remembers_what_failed(conn, monkeypatch):
    from cc import collect, state
    go, done, calls = threading.Event(), threading.Event(), []

    def fake(c, app, sources):
        calls.append(sources)
        go.wait(5)
        done.set()
        return {"asc": {"rows": 0, "error": "RuntimeError: App Store Connect said no"}, "posthog": {"rows": 3, "error": None}}
    monkeypatch.setattr(collect, "run", fake)
    assert market.refresh_state(conn) is None
    assert market.start_refresh("demo") == {"ok": True, "state": "running"} and market.start_refresh("demo") == {"ok": True, "state": "running"}
    assert market.refresh_state(conn)["state"] == "running" and api.patterns_view(conn, "demo")["card"]["refresh"]["state"] == "running"
    go.set()
    assert done.wait(5)
    for _ in range(100):
        if market.refresh_state(conn)["state"] == "idle":
            break
        threading.Event().wait(0.05)
    got = market.refresh_state(conn)
    assert len(calls) == 1 and calls[0] == list(state.SOURCES) and got["state"] == "idle" and got["finished_at"] and got["errors"] == [{"source": "App Store Connect", "reason": "App Store Connect said no"}]
    db.set_setting(conn, market.REFRESH_KEY, json.dumps({"state": "running", "started_at": "2026-12-05T11:00:00Z", "finished_at": None, "errors": []}))  # started an hour ago: it died
    assert market.refresh_state(conn)["state"] == "idle"


def test_the_patterns_view_carries_the_block_and_the_refresh_and_its_fingerprint_follows_them(conn, one, monkeypatch):
    sick(monkeypatch, *OLD)
    card = api.patterns_view(conn, "demo")["card"]
    assert set(card) == {"usd", "what", "blocked", "stale", "refresh"} and card["blocked"].startswith("The numbers from Apple Ads") and card["stale"] == ["Apple Ads", "App Store Connect"] and card["refresh"] is None
    sick(monkeypatch)  # healthy again, and a new pull moves the memory key
    db.set_setting(conn, "collect.asc.last_ok", "2026-12-05T11:59:00Z")
    before = api.fingerprint("demo")["patterns"]
    card = api.patterns_view(conn, "demo")["card"]
    assert card["blocked"] is None and card["stale"] == []
    db.set_setting(conn, market.REFRESH_KEY, json.dumps({"state": "idle", "started_at": "a", "finished_at": "b", "errors": []}))
    assert api.fingerprint("demo")["patterns"] != before
    mid_ = api.fingerprint("demo")["patterns"]
    db.set_setting(conn, "collect.asc.last_ok", "2026-12-05T12:00:00Z")
    assert api.fingerprint("demo")["patterns"] != mid_
