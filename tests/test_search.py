import copy
import json
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
import yaml
from test_api import home  # noqa: F401  (a fixture)
from test_lanes import lenv  # noqa: F401  (a fixture: the fake drive with two books and a fake website clone)


@pytest.fixture(autouse=True)
def search_console_has_rows(request):
    """R83: a site card is refused while Search Console has no rows, so these tests start with a pull on file."""
    from cc import db
    if "empty_tables" in request.node.name:
        return
    conn = request.getfixturevalue("conn")
    db.upsert_metric(conn, "demo", db.iso()[:10], "search_console", "clicks", 1.0, "q:seed")
from test_llm import NoTouch
from test_mix import critic
from test_reels import env  # noqa: F401  (lenv builds on it)

from cc import brain, config, db, llm, missions, search

NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
SITE = "https://www.demo.ai"
REAL = yaml.safe_load((config.ROOT / "apps/demo.search.yaml").read_text())


@pytest.fixture(autouse=True)
def fixed(monkeypatch):
    monkeypatch.setattr(db, "utcnow", lambda: NOW)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """The scoreboard's pipeline health is not what these tests are about (as in test_mix): no source is reported broken."""
    board = {"app": "demo", "as_of": "2026-12-07", "numbers": [], "binding": {"key": "x", "why": "x"}, "gates": [], "health": []}
    monkeypatch.setattr(search, "state", SimpleNamespace(scoreboard=lambda conn, app: board, metric_ids=lambda conn, app: set()))
    monkeypatch.setattr(brain, "snapshot", lambda conn, app: {"app": app})


@pytest.fixture
def cfg(monkeypatch):
    c = copy.deepcopy(REAL)
    monkeypatch.setattr(search, "scfg", lambda app: c)
    return c


def qs():
    return search.questions("demo")


def q_of(query: str) -> dict:
    return next(q for q in qs() if q["query"] == query)


# ---- the config ---------------------------------------------------------------------------------------------------------

def test_the_search_config_is_not_an_app_and_holds_the_25_questions():
    assert "demo.search" not in config.apps() and search.configured("demo") and not search.configured("nope")
    assert REAL["panel"] == {"engines": ["claude"], "repeats": 2, "searches": 2, "role": "parse", "max_usd": 1.5} and REAL["planner"] == {"role": "worker", "max_cards": 2}
    assert len(qs()) == 25 and len({q["id"] for q in qs()}) == 25 and all(q["id"].startswith("q_") and len(q["id"]) == 12 for q in qs())
    assert list(dict.fromkeys(q["group"] for q in qs())) == ["book summary apps", "alternatives", "visual learning", "single books", "learning questions", "brand"]
    assert search.qid("What is Demo?") == search.qid("What is Demo?")


# ---- reading a page -----------------------------------------------------------------------------------------------------

GOOD = """<html><head><title>Best book summary apps</title><meta name="description" content="A guide.">
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"Article","dateModified":"2026-11-20"},{"@type":"FAQPage"}]}</script></head>
<body><nav><a href="https://blinkist.com">Menu</a> Home Pricing</nav><main><h1>Best book summary apps</h1>
<p>The best book summary apps in 2026 turn a whole book into minutes of reading, listening or watching, and Demo does it as short films.</p>
<h2>How we chose</h2><p>Readers save 80% of their time. A typical book takes 6 hours to read and 20 minutes to summarise.</p>
<blockquote>Reading is to the mind what exercise is to the body.</blockquote>
<p>"We are what we repeatedly do," said Will Durant, in a line often quoted.</p>
<p>See <a href="https://example.org/study">the study</a> and <a href="/learn/x">another page</a>.</p></main>
<footer>Footer words <a href="https://twitter.com/x">t</a></footer></body></html>"""
POOR = "<html><head><title>Poor</title></head><body><h1>Poor page</h1><h2>Sub</h2><p>Short.</p></body></html>"


def test_a_good_page_is_read_field_by_field():
    p = search.parse_page(GOOD, f"{SITE}/learn/best")
    assert (p["title"], p["h1"], p["description"], p["answer_first"]) == ("Best book summary apps", "Best book summary apps", "A guide.", 1)
    assert p["statistics"] == 3 and p["quotes"] == 2 and p["sources"] == 1  # the menu and the footer links are not the page's sources; one blockquote, one named quotation
    assert p["schema"] == ["Article", "FAQPage"] and p["updated"] == "2026-11-20" and p["issues"] == []
    assert 60 < p["words"] < 90  # the menu and the footer are not counted


def test_sitemap_lastmod_beats_the_pages_own_date_and_a_stale_page_says_so():
    p = search.parse_page(GOOD, f"{SITE}/a", "2025-01-01")
    assert p["updated"] == "2025-01-01" and p["issues"] == ["Not updated for over 90 days"]


def test_a_poor_page_gets_the_first_three_issues_only():
    p = search.parse_page(POOR, f"{SITE}/b")
    assert (p["answer_first"], p["statistics"], p["quotes"], p["sources"], p["schema"], p["updated"]) == (0, 0, 0, 0, [], None)
    assert p["issues"] == ["No direct answer near the top", "No statistics with a source", "No quotation"]


def test_a_direct_answer_must_be_40_to_320_characters_and_before_the_first_sub_heading():
    def page(first, later=""):
        return f"<main><h1>T</h1><p>{first}</p><h2>S</h2><p>{later}</p></main>"
    assert search.parse_page(page("x" * 39), f"{SITE}/")["answer_first"] == 0 and search.parse_page(page("x" * 40), f"{SITE}/")["answer_first"] == 1
    assert search.parse_page(page("x" * 321), f"{SITE}/")["answer_first"] == 0 and search.parse_page(page("x" * 320), f"{SITE}/")["answer_first"] == 1
    assert search.parse_page(page("short", "y" * 100), f"{SITE}/")["answer_first"] == 0  # the long paragraph is after the sub-heading


def test_a_page_without_main_is_read_whole_without_its_menu_and_footer_and_a_broken_ld_block_is_ignored():
    html = "<html><body><header><a href='/'>Site</a> menu</header><h1>T</h1><p>" + "word " * 50 + "</p><footer>foot</footer><script type='application/ld+json'>{broken</script></body></html>"
    p = search.parse_page(html, f"{SITE}/c")
    assert p["words"] == 51 and p["schema"] == [] and p["answer_first"] == 1


# ---- the crawl ----------------------------------------------------------------------------------------------------------

def sitemaps(extra: str = "") -> dict:
    return {f"{SITE}/sitemap.xml": '<?xml version="1.0"?><sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><sitemap><loc>' + SITE + '/sitemap-pages.xml</loc></sitemap>'
            '<sitemap><loc>https://evil.example/sitemap.xml</loc></sitemap></sitemapindex>',
            f"{SITE}/sitemap-pages.xml": '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f'<url><loc>{SITE}/learn/a</loc><lastmod>2026-12-01</lastmod></url><url><loc>{SITE}/learn/b</loc></url><url><loc>{SITE}/learn/c?x=1&amp;y=2</loc></url>'
            f'<url><loc>https://evil.example/x</loc></url>{extra}</urlset>'}


def site(files: dict, seen: list | None = None, fail: tuple = ("/learn/b",)):
    def handler(r: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((str(r.url), r.headers.get("user-agent")))
        if r.url.path in fail:
            return httpx.Response(500)
        if str(r.url) in files:
            body = files[str(r.url)]
            return httpx.Response(200, text=body, headers={"content-type": "application/xml" if body.startswith("<?xml") else "text/html"})
        if r.url.host == "www.demo.ai" and r.url.path.startswith("/learn/"):
            return httpx.Response(200, text=GOOD, headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def pages(conn):
    return {r["url"]: r for r in conn.execute("SELECT * FROM search_page ORDER BY url")}


def test_crawl_reads_the_sitemap_tree_our_own_pages_one_at_a_time_and_counts_the_failure(conn, cfg):
    seen: list = []
    out = search.crawl(conn, "demo", http=site(sitemaps(), seen))
    assert out == {"found": 3, "pages": 2, "failed": 1, "foreign": 2, "stopped": None}
    assert set(pages(conn)) == {f"{SITE}/learn/a", f"{SITE}/learn/c?x=1&y=2"}
    assert all("evil.example" not in u for u, _ in seen) and {ua for _, ua in seen} == {"command-center/1.0"}  # the foreign sitemap and page are never fetched
    a = pages(conn)[f"{SITE}/learn/a"]
    assert (a["updated"], a["answer_first"], json.loads(a["schema"]), json.loads(a["issues"])) == ("2026-12-01", 1, ["Article", "FAQPage"], [])
    assert conn.execute("SELECT text FROM search_event WHERE title='Our pages read'").fetchone()[0] == "2 of 3 pages in the sitemap read; 1 could not be loaded; 2 addresses of other sites left alone"


def test_crawl_twice_changes_nothing_and_drops_a_page_that_left_the_sitemap(conn, cfg):
    search.crawl(conn, "demo", http=site(sitemaps()))
    search.crawl(conn, "demo", http=site(sitemaps()))
    assert len(pages(conn)) == 2
    files = sitemaps()
    files[f"{SITE}/sitemap-pages.xml"] = files[f"{SITE}/sitemap-pages.xml"].replace(f"<url><loc>{SITE}/learn/a</loc><lastmod>2026-12-01</lastmod></url>", "")
    search.crawl(conn, "demo", http=site(files))
    assert list(pages(conn)) == [f"{SITE}/learn/c?x=1&y=2"]


def test_crawl_reads_at_most_max_pages(conn, cfg):
    cfg["max_pages"] = 1
    seen: list = []
    out = search.crawl(conn, "demo", http=site(sitemaps(), seen, fail=()))
    assert out["pages"] == 1 and len(pages(conn)) == 1 and sum(1 for u, _ in seen if "/learn/" in u) == 1
    assert "2 over the limit of 1" in conn.execute("SELECT text FROM search_event").fetchone()[0]


def test_a_missing_sitemap_stops_the_crawl_and_keeps_the_stored_pages(conn, cfg):
    search.crawl(conn, "demo", http=site(sitemaps()))
    out = search.crawl(conn, "demo", http=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))))
    assert out["pages"] == 0 and "sitemap answered 404" in out["stopped"] and len(pages(conn)) == 2


def test_a_redirect_to_another_site_is_not_read(conn, cfg):
    def handler(r: httpx.Request) -> httpx.Response:
        if r.url.path == "/sitemap.xml":
            return httpx.Response(200, text=f"<urlset><url><loc>{SITE}/learn/a</loc></url></urlset>")
        if r.url.host == "www.demo.ai":
            return httpx.Response(302, headers={"location": "https://evil.example/landing"})
        return httpx.Response(200, text=GOOD, headers={"content-type": "text/html"})
    out = search.crawl(conn, "demo", http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert out["pages"] == 0 and out["failed"] == 1


# ---- the panel ----------------------------------------------------------------------------------------------------------

def reply(answer: str, names=(), cited=()) -> str:
    return json.dumps({"answer": answer, "names": list(names), "cited": [{"url": u, "title": "T " + u} for u in cited]})


def model(*texts, seen: list | None = None):
    it = iter(texts)

    def create(**kw):
        if seen is not None:
            seen.append(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=next(it))], model="claude-haiku-5-5", stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=300, cache_read_input_tokens=0, cache_creation_input_tokens=0))
    api_ = SimpleNamespace(create=create, parse=create)
    return SimpleNamespace(messages=api_, beta=SimpleNamespace(messages=api_))


def answers(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM search_answer ORDER BY id")]


def test_whether_we_are_named_is_decided_in_code_from_the_text_the_names_and_the_cited_addresses(conn, cfg):
    seen: list = []
    client = model(reply("Try Demo, it turns books into films.", ["Blinkist"], ["https://blinkist.com/x"]),         # named in the text only
                   reply("Several apps do this.", ["Blinkist", "Demo: Book Ideas"], []),                            # named in the names, second place
                   reply("Blinkist and Headway lead.", ["Blinkist", "Headway"], ["https://www.demo.app/learn/x"]),   # a link to us, not named
                   reply("Visit demo.ai for films.", [], []), seen=seen)                                            # our domain in the text
    out = search.panel(conn, "demo", client=client, limit=2)
    rows = answers(conn)
    assert out["asked"] == 4 and out["answers"] == 4 and out["named"] == 3 and out["failed"] == 0 and out["stopped"] is None
    assert [(r["question_id"], r["repeat"], r["named"], r["cited_us"], r["position"]) for r in rows] == [
        (qs()[0]["id"], 1, 1, 0, None), (qs()[0]["id"], 2, 1, 0, 2), (qs()[1]["id"], 1, 0, 1, None), (qs()[1]["id"], 2, 1, 0, None)]
    assert len({r["run_id"] for r in rows}) == 1 and rows[0]["run_id"] == out["run_id"] and all(r["engine"] == "claude" and r["usd"] > 0 for r in rows)
    assert json.loads(rows[0]["cited"]) == [{"url": "https://blinkist.com/x", "title": "T https://blinkist.com/x"}] and json.loads(rows[1]["names"]) == ["Blinkist", "Demo: Book Ideas"]
    assert all(kw["tools"][0]["max_uses"] == 2 and kw["messages"][0]["content"] for kw in seen) and conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 4
    assert "4 answers kept of 4 asked (3 name us)" in conn.execute("SELECT text FROM search_event WHERE title='Engines asked'").fetchone()[0]


def test_a_longer_answer_is_cut_to_1200_characters_but_judged_whole(conn, cfg):
    cfg["panel"]["repeats"] = 1
    search.panel(conn, "demo", client=model(reply("x" * 1500 + " Demo", [], [])), limit=1)
    r = answers(conn)[0]
    assert len(r["answer"]) == 1200 and r["named"] == 1


def test_a_malformed_or_empty_answer_is_skipped_and_counted(conn, cfg):
    out = search.panel(conn, "demo", client=model("not json at all", reply("   ", [], []), reply("Blinkist.", ["Blinkist"], []), reply("Headway.", ["Headway"], [])), limit=2)
    assert out["asked"] == 4 and out["answers"] == 2 and out["failed"] == 2 and len(answers(conn)) == 2
    assert "2 skipped" in conn.execute("SELECT text FROM search_event").fetchone()[0]


def test_the_panel_stops_before_the_runs_spend_would_pass_the_maximum(conn, cfg, monkeypatch):
    calls = []

    def fake(role, dry_run=False, **kw):
        calls.append(dry_run)
        return SimpleNamespace(cost_usd=0.10) if dry_run else SimpleNamespace(cost_usd=0.06, parsed=search.Reply(answer="Blinkist.", names=["Blinkist"], cited=[]))
    monkeypatch.setattr(llm, "call", fake)
    out = search.panel(conn, "demo", max_usd=0.20)
    assert out["answers"] == 2 and out["spent_usd"] == 0.12 and out["stop_kind"] == "max" and "maximum of $0.20" in out["stopped"]
    assert calls == [True, False, True, False, True]  # a worst-case check before every call; the third was never made


def test_the_panel_stops_cleanly_on_the_stop_switch_and_the_monthly_cap(conn, cfg, monkeypatch):
    db.set_setting(conn, "stop", "1")
    out = search.panel(conn, "demo", client=NoTouch())
    assert out["answers"] == 0 and out["stop_kind"] == "stop" and "stop switch" in out["stopped"]
    db.set_setting(conn, "stop", "0")
    monkeypatch.setitem(config.cfg()["caps_monthly_usd"], "anthropic", 0)
    out = search.panel(conn, "demo", client=NoTouch())
    assert out["stop_kind"] == "cap" and "budget" in out["stopped"] and answers(conn) == []


def test_a_panel_of_five_questions_asks_each_twice(conn, cfg):
    out = search.panel(conn, "demo", client=model(*[reply("Blinkist.", ["Blinkist"], ["https://blinkist.com/"])] * 10), limit=5)
    assert out["asked"] == 10 and {r["question_id"] for r in answers(conn)} == {q["id"] for q in qs()[:5]}


# ---- the view -----------------------------------------------------------------------------------------------------------

def walk(node, path=""):
    if isinstance(node, dict):
        for k, v in node.items():
            yield from walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}[{i}]")
    else:
        yield path, node


def test_the_view_with_empty_tables_follows_the_contract_and_has_no_none_text(conn, cfg):
    v = search.view(conn, "demo")
    assert list(v) == ["app", "totals", "steps", "run", "sources", "questions", "matrix", "domains", "mentions", "pages", "visits", "latest", "graph", "trace"]
    assert v["totals"] == {"questions": 25, "answers": 0, "named_share": None, "pages": 0, "cited_domains": 0, "cards_waiting": 0, "last_run": None}
    assert [(s["id"], s["state"]) for s in v["sources"]] == [("site", "live"), ("claude", "live"), ("visits", "idle"), ("search_console", "locked"), ("gemini", "locked"), ("chatgpt", "locked"), ("ai_overviews", "locked")]
    assert v["sources"][1]["note"] == "2 answers a question" and v["sources"][3]["note"] == "Needs its API switched on and one sign-in"
    assert [s["n"] for s in v["steps"]] == list(range(1, 9)) and [s["title"] for s in v["steps"]][4] == "Reads the pages that win" and v["steps"][4]["state"] == "idle"
    assert [n["id"] for n in v["graph"]["nodes"]] == ["site", "search_console", "visits", "claude", "gemini", "chatgpt", "collector", "gap_finder", "page_reader", "planner", "approval", "writer", "checks", "publish", "measure"]
    assert v["graph"]["state"] == "idle" and {l["to"] for l in v["graph"]["links"]} >= {"collector", "measure"} and {l["from"] for l in v["graph"]["links"]} <= {n["id"] for n in v["graph"]["nodes"]}
    assert [(q["verdict"], q["visibility"], q["engines"], q["top_domains"], q["card_id"], q["our_page"]) for q in v["questions"]] == [("absent", 0.0, [], [], None, None)] * 25
    assert [q["text"] for q in v["questions"]] == [q["text"] for q in qs()] and v["questions"][0]["id"] == qs()[0]["id"]
    assert v["matrix"]["rows"][0] == "book summary apps" and [(c["id"], c["state"]) for c in v["matrix"]["cols"]] == [("google", "locked"), ("ai_overviews", "locked"), ("claude", "live"), ("gemini", "locked"), ("chatgpt", "locked")]
    assert len(v["matrix"]["cells"]) == 6 and not any(c["gap"] for c in v["matrix"]["cells"]) and v["domains"] == [] and v["mentions"] == [] and v["pages"] == [] and v["latest"] == [] and v["trace"] == []
    assert v["visits"] == {"days": 28, "search": None, "ai": None, "social": None, "direct": None} and v["run"] == {"state": "idle", "started_at": None, "spent_usd": 0.0, "max_usd": 1.5, "note": None}
    assert not [p for p, x in walk(v) if x == "None" or (isinstance(x, str) and "None" in x)]
    assert all(isinstance(n[k], str) for n in v["graph"]["nodes"] for k in ("id", "kind", "title", "sub", "state", "stat", "tool")) and all(isinstance(s["stat"], str) for s in v["steps"])


def test_without_an_anthropic_key_claude_is_locked(conn, cfg, monkeypatch):
    monkeypatch.setattr(config, "secret_or_none", lambda name: None)
    v = search.view(conn, "demo")
    assert [(s["state"], s["note"]) for s in v["sources"] if s["id"] == "claude"] == [("locked", "Needs an Anthropic key")] and v["matrix"]["cells"] == [] and v["matrix"]["cols"][2]["state"] == "locked"


def add(conn, q: dict, run: str, rep: int, named=0, cited_us=0, names=(), cited=(), position=None, at="2026-12-05T10:00:00Z", answer="An answer."):
    conn.execute("INSERT INTO search_answer(app,run_id,engine,question_id,repeat,at,named,cited_us,position,names,cited,answer,usd) VALUES('demo',?,'claude',?,?,?,?,?,?,?,?,?,0.01)",
                 (run, q["id"], rep, at, named, cited_us, position, json.dumps(list(names)), json.dumps([{"url": u, "title": "T"} for u in cited]), answer))


def seed(conn):
    a, b, c, d, e = (q_of(x) for x in ("video book summaries", "best book summary apps", "free book summaries", "blinkist alternatives", "imprint alternative"))
    add(conn, d, "sr_1", 1, named=1, names=["Demo"], position=1, at="2026-11-20T10:00:00Z")  # an older run of the same question: not shown
    add(conn, e, "sr_1", 1, named=1, names=["Demo"], position=1, at="2026-11-20T10:00:00Z")  # asked only in the older run: still shown
    for rep, pos in ((1, 2), (2, 1)):  # named in both
        add(conn, a, "sr_2", rep, named=1, names=["Blinkist", "Demo"] if pos == 2 else ["Demo"], position=pos, cited=["https://www.demo.ai/learn/x"], cited_us=1)
    for rep, hit in ((1, 1), (2, 0), (3, 0)):  # named in one of three: sometimes
        add(conn, b, "sr_2", rep, named=hit, names=["Demo"] if hit else ["Blinkist"], position=1 if hit else None, cited=["https://blinkist.com/a"])
    for rep in (1, 2):  # a link to us, never named
        add(conn, c, "sr_2", rep, cited_us=1 if rep == 1 else 0, names=["Headway"], cited=["https://demo.app/y", "https://apps.apple.com/z"] if rep == 1 else ["https://www.reddit.com/r/books/1"])
    for rep in (1, 2):  # absent, the same two sites cited twice
        add(conn, d, "sr_2", rep, names=["Blinkist", "Headway"], cited=["https://makeheadway.com/best", "https://g2.com/cat", "https://blinkist.com/x"])
    return a, b, c, d, e


def test_the_view_of_stored_answers(conn, cfg):
    a, b, c, d, e = seed(conn)
    v = search.view(conn, "demo")
    got = {q["id"]: q for q in v["questions"]}
    assert [(got[x["id"]]["verdict"], got[x["id"]]["visibility"]) for x in (a, b, c, d, e)] == [("named", 1.0), ("sometimes", 0.33), ("cited only", 0.0), ("absent", 0.0), ("named", 1.0)]
    ea = got[a["id"]]["engines"][0]
    assert (ea["engine"], ea["asked"], ea["named"], ea["best_position"], ea["competitors"], ea["at"], ea["answer"]) == ("claude", 2, 2, 1, ["Blinkist"], "2026-12-05T10:00:00Z", "An answer.")
    ed = got[d["id"]]["engines"][0]
    assert ed["competitors"] == ["Blinkist", "Headway"] and [x["domain"] for x in ed["cited"]] == ["makeheadway.com", "g2.com", "blinkist.com"] and ed["best_position"] is None
    assert got[d["id"]]["top_domains"] == ["blinkist.com", "g2.com", "makeheadway.com"] and got[a["id"]]["top_domains"] == []  # ours is never a top domain
    assert v["totals"] == {"questions": 25, "answers": 10, "named_share": 0.4, "pages": 0, "cited_domains": 7, "cards_waiting": 0, "last_run": "2026-12-05T10:00:00Z"}
    cell = {(x["group"], x["surface"]): x for x in v["matrix"]["cells"]}
    alt = cell[("alternatives", "claude")]
    assert alt["questions"] == 3 and alt["ours"] == 0.33 and alt["gap"] is False  # one of three answers (the older run of imprint) names us
    assert [t["domain"] for t in alt["theirs"]] == ["blinkist.com", "g2.com", "makeheadway.com"] and alt["theirs"][0]["share"] == 0.67
    summ = cell[("book summary apps", "claude")]
    assert summ["ours"] == 0.43 and summ["gap"] is False  # 3 of 7 answers
    conn.execute("DELETE FROM search_answer WHERE run_id='sr_1'")
    assert {(x["group"], x["gap"]) for x in search.view(conn, "demo")["matrix"]["cells"]} >= {("alternatives", True), ("book summary apps", False)}  # no answer names us: under 0.2, and a domain at 0.4 or more
    kinds = {x["domain"]: x for x in v["domains"]}
    assert {k: kinds[k]["kind"] for k in ("makeheadway.com", "g2.com", "apps.apple.com", "demo.app", "demo.ai", "reddit.com", "blinkist.com")} == {
        "makeheadway.com": "competitor", "g2.com": "publisher", "apps.apple.com": "store", "demo.app": "ours", "demo.ai": "ours", "reddit.com": "forum", "blinkist.com": "competitor"}
    assert v["domains"][0]["answers"] >= v["domains"][-1]["answers"] and kinds["g2.com"]["answers"] == 2 and kinds["g2.com"]["share"] == 0.2 and kinds["g2.com"]["questions"] == 1 and kinds["g2.com"]["examples"] == ["https://g2.com/cat"]


def test_our_page_is_the_closest_by_title_or_address_and_pages_are_listed(conn, cfg):
    for url, title, issues in ((f"{SITE}/learn/blinkist-alternatives", "Blinkist alternatives for visual learners", ["No quotation"]), (f"{SITE}/learn/other", "Something else", [])):
        conn.execute("INSERT INTO search_page(app,url,title,h1,description,words,answer_first,statistics,quotes,sources,schema,updated,issues,fetched_at) VALUES('demo',?,?,?,?,500,1,3,1,4,'[\"Article\"]','2026-11-20',?,?)",
                     (url, title, "", "", json.dumps(issues), db.iso()))
    v = search.view(conn, "demo")
    got = {q["query"]: q["our_page"] for q in v["questions"]}
    assert got["blinkist alternatives"] == {"url": f"{SITE}/learn/blinkist-alternatives", "title": "Blinkist alternatives for visual learners"} and got["dopamine nation summary"] is None
    assert v["pages"][0] == {"url": f"{SITE}/learn/blinkist-alternatives", "title": "Blinkist alternatives for visual learners", "words": 500, "answer_first": True, "statistics": 3, "quotes": 1, "sources": 4,
                             "schema": ["Article"], "updated": "2026-11-20", "clicks": None, "issues": ["No quotation"]} and v["totals"]["pages"] == 2


def test_card_id_is_the_waiting_or_running_card_made_for_the_question_and_visits_are_summed(conn, cfg):
    d = q_of("blinkist alternatives")
    card = {"steps": [{"type": "web.write", "input": {"slug": "blinkist-alternatives"}}]}
    other = missions.create(conn, app="demo", lane="reels", title="x", card={"steps": [{"type": "web.write", "input": {"slug": "blinkist-alternatives"}}]})
    done = missions.create(conn, app="demo", lane="aeo", title="x", card=card, status="done")
    assert next(q for q in search.view(conn, "demo")["questions"] if q["id"] == d["id"])["card_id"] is None and other and done
    mid = missions.create(conn, app="demo", lane="aeo", title="x", card=card)
    v = search.view(conn, "demo")
    assert next(q for q in v["questions"] if q["id"] == d["id"])["card_id"] == mid and v["totals"]["cards_waiting"] == 1 and v["steps"][5]["stat"] == "1 cards made"
    conn.execute("UPDATE mission SET status='running' WHERE id=?", (mid,))
    assert next(q for q in search.view(conn, "demo")["questions"] if q["id"] == d["id"])["card_id"] == mid
    for day, kind, n in (("2026-12-04", "ai", 3), ("2026-12-01", "ai", 2), ("2026-12-03", "search", 12), ("2026-12-02", "direct", 55), ("2026-12-02", "other", 9), ("2026-10-01", "social", 99)):
        db.upsert_metric(conn, "demo", day, "posthog_web", "pageviews", n, f"ref:{kind}")
    v = search.view(conn, "demo")
    assert v["visits"] == {"days": 28, "search": 12, "ai": 5, "social": None, "direct": 55} and [s["state"] for s in v["sources"] if s["id"] == "visits"] == ["live"]


def test_the_view_reads_only_it_changes_nothing(conn, cfg):
    seed(conn)
    before = list(conn.iterdump())
    search.view(conn, "demo")
    assert list(conn.iterdump()) == before


# ---- cards --------------------------------------------------------------------------------------------------------------

def asked_about(conn, query="blinkist alternatives", named=0):
    q = q_of(query)
    for rep in (1, 2):
        add(conn, q, "sr_9", rep, named=named, names=["Blinkist", "Headway"], cited=["https://makeheadway.com/best", "https://g2.com/cat"])
    return q


def test_card_makes_one_web_lane_card_through_the_page_templates_review_and_critic(conn, lenv, cfg, monkeypatch):
    calls = critic(monkeypatch, 9.0)
    q = asked_about(conn)
    out = search.card(conn, "demo", q["id"], "page")
    row = conn.execute("SELECT status, lane, critic, card FROM mission WHERE id=?", (out["id"],)).fetchone()
    card = json.loads(row["card"])
    assert out["ok"] and out["title"] == card["result"] and (row["status"], row["lane"], json.loads(row["critic"])["score"], card["template"]) == ("waiting", "aeo", 9.0, "aeo.page") and [c[0] for c in calls] == ["critic"]
    write = card["steps"][0]
    assert write["type"] == "web.write" and write["input"]["slug"] == "blinkist-alternatives" and write["input"]["queries"][:2] == ["blinkist alternatives", "what are the best blinkist alternatives"]
    assert "blinkist alternatives app" in write["input"]["queries"] and "best blinkist alternatives" in write["input"]["queries"]
    assert "0 of 2 stored answers" in card["why"] and "Blinkist, Headway" in card["why"] and "g2.com" in card["why"] and "makeheadway.com" in card["why"] and "no page near" in card["why"]
    assert next(x for x in search.view(conn, "demo")["questions"] if x["id"] == q["id"])["card_id"] == out["id"]
    with pytest.raises(search.Declined, match=f"already waiting \\({out['id']}\\)"):
        search.card(conn, "demo", q["id"], "compare")


def test_a_comparison_card_goes_to_the_search_template_with_the_competitors_in_its_topic(conn, lenv, cfg, monkeypatch):
    critic(monkeypatch)
    q = asked_about(conn)
    out = search.card(conn, "demo", q["id"], "compare")
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (out["id"],)).fetchone()[0])
    assert out["title"].startswith("One SEO page") and card["template"] == "seo.page" and card["lane"] == "seo" and card["steps"][0]["input"]["topic"] == "Demo compared with Blinkist, Headway"


def test_card_is_refused_in_plain_words(conn, lenv, cfg, monkeypatch):
    critic(monkeypatch)
    q = asked_about(conn)
    with pytest.raises(search.Declined, match="no such question"):
        search.card(conn, "demo", "q_0000000000", "page")
    with pytest.raises(search.Declined, match="must be page, refresh or compare"):
        search.card(conn, "demo", q["id"], "poster")
    with pytest.raises(search.Declined, match="Ask the engines first"):
        search.card(conn, "demo", q_of("imprint alternative")["id"], "page")
    with pytest.raises(search.Declined, match="no page of ours near this question to rewrite"):
        search.card(conn, "demo", q["id"], "refresh")
    conn.execute("INSERT INTO search_page(app,url,title,issues) VALUES('demo',?,?,'[]')", (f"{SITE}/learn/blinkist-alternatives", "Blinkist alternatives"))
    with pytest.raises(search.Declined, match="already exists: https://www.demo.ai/learn/blinkist-alternatives"):
        search.card(conn, "demo", q["id"], "page")
    assert conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 0


def test_a_refresh_card_rewrites_our_page_and_a_second_one_for_the_same_page_is_refused(conn, lenv, cfg, monkeypatch):
    calls = critic(monkeypatch, 9.0)
    q = asked_about(conn)
    url = f"{SITE}/learn/alternatives"
    conn.execute("INSERT INTO search_page(app,url,title,issues,statistics,quotes) VALUES('demo',?,?,?,1,0)", (url, "Blinkist and Headway alternatives", json.dumps(["No quotation"])))
    out = search.card(conn, "demo", q["id"], "refresh")
    row = conn.execute("SELECT status, lane, card FROM mission WHERE id=?", (out["id"],)).fetchone()
    card = json.loads(row["card"])
    write = card["steps"][0]
    assert (row["status"], row["lane"], card["template"], [s["type"] for s in card["steps"]]) == ("waiting", "seo", "refresh.page", ["web.write", "web.handoff", "web.result"]) and [c[0] for c in calls] == ["critic"]
    assert write["input"]["kind"] == "refresh" and write["input"]["url"] == url and write["input"]["slug"] == "blinkist-alternatives" and out["title"] == card["result"] == "A rewrite of /learn/alternatives, as an open pull request"
    assert next(x for x in search.view(conn, "demo")["questions"] if x["id"] == q["id"])["card_id"] == out["id"]
    with pytest.raises(search.Declined, match="already waiting"):
        search.card(conn, "demo", q["id"], "refresh")
    other = asked_about(conn, "headway app alternatives")
    with pytest.raises(search.Declined, match=f"card for this page is already open: {out['id']} \\(waiting\\)"):
        search.card(conn, "demo", other["id"], "refresh")
    facts = search.refresh_facts(conn, "demo", "blinkist-alternatives", url)
    assert facts["issues"] == ["No quotation"] and facts["counts"]["statistics"] == 1 and facts["question"] == q["text"]
    assert facts["engines"][0]["competitors"] == ["Blinkist", "Headway"] and facts["engines"][0]["cited"] == ["makeheadway.com", "g2.com"]


def test_card_is_refused_when_the_lane_is_full_or_off(conn, lenv, cfg, monkeypatch):
    critic(monkeypatch)
    q = asked_about(conn)
    for i in range(2):
        missions.create(conn, app="demo", lane="aeo", title=f"x{i}", card={"steps": [{"type": "web.write", "input": {"slug": f"other-{i}"}}]})
    with pytest.raises(search.Declined, match="No free slot, so no card was made.*aeo lane already has 2"):
        search.card(conn, "demo", q["id"], "page")
    lenv.lc["active"].remove("web")
    with pytest.raises(search.Declined, match="web lane is off"):
        search.card(conn, "demo", q["id"], "page")
    assert conn.execute("SELECT COUNT(*) FROM mission").fetchone()[0] == 2


def test_a_card_the_critic_scores_low_still_waits_because_the_owner_asked_for_it(conn, lenv, cfg, monkeypatch):
    critic(monkeypatch, 4.0)
    q = asked_about(conn)
    out = search.card(conn, "demo", q["id"], "page")
    row = conn.execute("SELECT status, critic FROM mission WHERE id=?", (out["id"],)).fetchone()
    assert row["status"] == "waiting" and json.loads(row["critic"])["asked_by_owner"] is True and json.loads(row["critic"])["score"] == 4.0
    assert next(x for x in search.view(conn, "demo")["questions"] if x["id"] == q["id"])["card_id"] == out["id"]


# ---- propose ------------------------------------------------------------------------------------------------------------

def planner(monkeypatch, picks, score=9.0, usd=0.02):
    seen = []

    def call(role, **kw):
        seen.append((role, kw))
        if role == "critic":
            from cc.brain import Score, Verdicts
            return SimpleNamespace(parsed=Verdicts(scores=[Score(index=0, score=score, reasons=["clear test"])]), cost_usd=0.0)
        kw["conn"].execute("INSERT INTO spend(at,provider,app,label,usd) VALUES(?,?,?,?,?)", (db.iso(), "anthropic", "demo", kw["label"], usd))
        return SimpleNamespace(parsed=search.Picks(picks=picks), cost_usd=usd)
    monkeypatch.setattr(llm, "call", call)
    return seen


def test_propose_sends_the_gap_table_and_makes_the_picked_cards(conn, lenv, cfg, monkeypatch):
    d, a = asked_about(conn), asked_about(conn, "video book summaries", named=1)
    f = asked_about(conn, "free book summaries")
    conn.execute("INSERT INTO search_page(app,url,title,issues) VALUES('demo',?,?,?)", (f"{SITE}/learn/free-book-summaries-guide", "Free book summaries guide", json.dumps(["No quotation"])))
    seen = planner(monkeypatch, [search.Pick(question_id=d["id"], kind="compare", reason="r"), search.Pick(question_id=f["id"], kind="page", reason="r"), search.Pick(question_id=a["id"], kind="page", reason="r")])
    out = search.propose(conn, "demo")
    brief = json.loads(seen[0][1]["user_content"])
    assert seen[0][0] == "worker" and seen[0][1]["prompt_name"] == search.PLANNER_PROMPT and brief["max_cards"] == 2
    assert {g["id"] for g in brief["gaps"]} == {d["id"], f["id"]} and brief["page_issues"] == [{"url": f"{SITE}/learn/free-book-summaries-guide", "issues": ["No quotation"]}]
    g = next(x for x in brief["gaps"] if x["id"] == f["id"])
    assert g["competitors"] == ["Blinkist", "Headway"] and g["top_domains"] == ["g2.com", "makeheadway.com"] and g["our_page"]["issues"] == ["No quotation"] and g["verdict"] == "absent"
    assert [c["title"] for c in out["cards"]] == ["One SEO page, /learn/blinkist-alternatives, as an open pull request", "One AEO page, /learn/free-book-summaries, as an open pull request"] and out["held"] == [] and out["usd"] == 0.02
    assert conn.execute("SELECT COUNT(*) FROM mission WHERE status='waiting'").fetchone()[0] == 2  # the third pick (a named question) was beyond max_cards and never looked at


def test_propose_holds_a_pick_that_is_not_a_gap_or_cannot_be_made_and_says_why(conn, lenv, cfg, monkeypatch):
    d, a = asked_about(conn), asked_about(conn, "video book summaries", named=1)
    planner(monkeypatch, [search.Pick(question_id=a["id"], kind="page", reason="r"), search.Pick(question_id=d["id"], kind="refresh", reason="r"), search.Pick(question_id=d["id"], kind="page", reason="r")])
    out = search.propose(conn, "demo")
    assert out["cards"] == [] and out["held"] == [{"title": a["text"], "reason": "The planner picked a question that is not a gap here."},
                                                  {"title": d["text"], "reason": "There is no page of ours near this question to rewrite."}]


def test_propose_says_so_when_there_is_no_gap_and_makes_no_call(conn, lenv, cfg, monkeypatch):
    monkeypatch.setattr(llm, "call", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    with pytest.raises(search.Declined, match="no gap to plan from"):
        search.propose(conn, "demo")


# ---- a run --------------------------------------------------------------------------------------------------------------

@pytest.fixture
def steps(monkeypatch):
    order = []
    for name, extra in (("crawl", {"stopped": None}), ("panel", {"spent_usd": 0.41, "stopped": None, "stop_kind": None}), ("gaps", {})):
        monkeypatch.setitem(search.STEPS, name, lambda conn, app, name=name, extra=extra: order.append(name) or extra)
    return order


def test_a_run_is_crawl_panel_gaps_and_planning_is_not_part_of_it(conn, steps):
    assert list(search.STEPS) == ["crawl", "panel", "console", "cited", "gaps"]
    out = search.run("demo")
    state = search.run_state(conn)
    assert steps == ["crawl", "panel", "gaps"] and out["state"] == "idle"
    assert (state["state"], state["spent_usd"], state["started_at"], state["finished_at"], state["step"]) == ("idle", 0.41, "2026-12-05T12:00:00Z", "2026-12-05T12:00:00Z", None)


def test_only_one_run_goes_at_a_time_and_a_dead_one_expires(conn, steps):
    search.claim(conn, "demo")
    with pytest.raises(search.Declined, match="already going"):
        search.claim(conn, "demo")
    with pytest.raises(search.Declined, match="already going"):
        search.run("demo")
    assert steps == []
    db.set_setting(conn, search.RUN_KEY, json.dumps({"demo": {"state": "running", "started_at": "2026-12-05T08:00:00Z"}}))  # four hours ago: the process died
    search.claim(conn, "demo")
    assert search.running(search.run_state(conn))


def test_a_run_is_refused_and_stopped_by_the_stop_switch_and_a_broken_step_is_recorded(conn, steps, monkeypatch):
    db.set_setting(conn, "stop", "1")
    with pytest.raises(search.Declined, match="stop switch"):
        search.run("demo")
    db.set_setting(conn, "stop", "0")
    monkeypatch.setitem(search.STEPS, "panel", lambda c, a: db.set_setting(c, "stop", "1") or {"spent_usd": 0.0, "stopped": None, "stop_kind": None})
    out = search.run("demo")
    assert out["state"] == "stopped" and "stop switch" in out["note"] and steps == ["crawl"]

    def boom(c, a):
        raise RuntimeError("the site is down")
    db.set_setting(conn, "stop", "0")
    monkeypatch.setitem(search.STEPS, "crawl", boom)
    out = search.run("demo")
    assert out["state"] == "stopped" and "the site is down" in out["note"]


def test_a_panel_stopped_by_the_monthly_cap_stops_the_run_and_a_maximum_only_notes_it(conn, steps, monkeypatch):
    monkeypatch.setitem(search.STEPS, "panel", lambda c, a: {"spent_usd": 0.1, "stopped": "The monthly model budget is used up.", "stop_kind": "cap"})
    assert search.run("demo")["state"] == "stopped" and steps == ["crawl", "gaps"]  # gaps only reads, so it still runs
    steps.clear()
    monkeypatch.setitem(search.STEPS, "panel", lambda c, a: {"spent_usd": 1.4, "stopped": "The run's maximum of $1.50 would be passed by the next call.", "stop_kind": "max"})
    out = search.run("demo")
    assert out["state"] == "idle" and "maximum" in out["note"]


def test_start_run_returns_at_once_and_a_second_start_is_refused(conn, monkeypatch):
    go, done = threading.Event(), threading.Event()

    def fake_run(app, claimed=False):
        go.wait(5)
        done.set()
    monkeypatch.setattr(search, "run", fake_run)
    assert search.start_run("demo") == {"ok": True, "state": "running"}
    with pytest.raises(search.Declined, match="already going"):
        search.start_run("demo")
    go.set()
    assert done.wait(5)


def test_the_gaps_step_counts_and_notes_what_is_missing(conn, cfg):
    seed(conn)
    out = search.gaps(conn, "demo")
    assert out == {"gaps": 3, "asked": 5, "cells": 0} and conn.execute("SELECT title FROM search_event").fetchone()[0] == "Gaps found"


# ---- the command line ---------------------------------------------------------------------------------------------------

def test_cc_search_runs_each_step_by_hand(conn, capsys, monkeypatch, cfg):
    from cc import cli
    seen = []
    monkeypatch.setattr(search, "crawl", lambda c, app, http=None: seen.append("crawl") or {"pages": 0})
    monkeypatch.setattr(search, "panel", lambda c, app, max_usd=None, client=None, limit=None: seen.append(("panel", max_usd, limit)) or {"answers": 0})
    for argv in (["search", "crawl"], ["search", "panel", "--max-usd", "0.3", "--limit", "5"], ["search", "status"]):
        assert cli.main([*argv, "--app", "demo"]) == 0
    out = capsys.readouterr().out
    assert seen == ["crawl", ("panel", 0.3, 5)] and '"questions": 25' in out
    with pytest.raises(SystemExit, match="--max-usd and --limit go with panel"):
        cli.main(["search", "crawl", "--limit", "3"])
    with pytest.raises(SystemExit, match="no gap to plan from"):
        cli.main(["search", "propose", "--app", "demo"])
    db.set_setting(conn, "stop", "1")
    with pytest.raises(SystemExit, match="stop switch"):
        cli.main(["search", "run", "--app", "demo"])


def test_a_cited_site_is_a_place_to_ask_and_the_card_only_records_the_intent(conn, cfg):
    seed(conn)
    places = {m["domain"]: m for m in search.view(conn, "demo")["mentions"]}
    assert "reddit.com" in places and "blinkist.com" in places and "demo.ai" not in places and "demo.app" not in places
    assert "thread" in places["reddit.com"]["move"] and "will not link" in places["blinkist.com"]["move"]
    out = search.mention_card(conn, "demo", "reddit.com")
    row = conn.execute("SELECT status, card FROM mission WHERE id=?", (out["id"],)).fetchone()
    assert out["ok"] and row["status"] == "waiting" and "Nothing is posted" in json.loads(row["card"])["question"]
    with pytest.raises(search.Declined, match="already waiting"):
        search.mention_card(conn, "demo", "www.reddit.com")
    with pytest.raises(search.Declined, match="our own"):
        search.mention_card(conn, "demo", "demo.ai")
    with pytest.raises(search.Declined, match="not a site"):
        search.mention_card(conn, "demo", "not a site")
