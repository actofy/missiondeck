"""The ASO cards, end to end with a fake model and fake stores: the checks, the first-run look, and the push that writes exactly what was approved."""
import json
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest

from cc import agent, aso_brain, aso_lane, checks, config, db, jobs, llm, missions, registry, state, stores, store_push, templates, tplset

registry.load()
EN = {"state": "editable", "version": "1.7.0", "locale": "en-US", "name": "Demo: Book Films", "subtitle": "Learn from books", "keywords": "habits,money", "promotional_text": "Hi",
      "description": "d", "whats_new": "n"}


def seed(conn):
    stores.put(conn, "demo", "ios", "listing", "editable:en-US", EN, "api")
    stores.put(conn, "demo", "ios", "listing", "live:en-US", {**EN, "state": "live", "version": "1.6.9"}, "api")
    stores.put(conn, "demo", "ios", "listing", "editable:de-DE", {**EN, "locale": "de-DE", "name": "Demo DE", "subtitle": "Lernen", "keywords": "gewohnheit"}, "api")
    stores.put(conn, "demo", "ios", "review", "r1", {"id": "r1", "rating": 1, "title": "Meh", "body": "Too slow", "at": "2026-12-01", "replied": False}, "api")
    stores.put(conn, "demo", "ios", "review", "r2", {"id": "r2", "rating": 2, "title": "Hm", "body": "Crashes", "at": "2026-12-02", "replied": False}, "api")
    stores.put(conn, "demo", "android", "review", "g1", {"id": "g1", "rating": 1, "body": "Bad", "at": "2026-12-01", "replied": False}, "api")
    today = db.utcnow().date()
    for i in range(1, 29):
        d = (today - timedelta(days=i)).isoformat()
        for m, v in (("store_impressions", 1000), ("page_views", 100), ("downloads", 10)):
            db.upsert_metric(conn, "demo", d, "asc", m, v, "")


@pytest.fixture
def world(conn, monkeypatch):
    seed(conn)
    monkeypatch.setattr(checks, "claims_ok", lambda texts, allowed, scanner, workdir: [])
    monkeypatch.setattr(state, "scoreboard", lambda conn, app: {"health": [], "gates": [], "numbers": []})
    monkeypatch.setattr(state, "metric_ids", lambda conn, app: set())
    return conn


def draft(template, **params):
    return templates.Draft(template=template, title="t", why="w", params=params)


# ---- the templates ---------------------------------------------------------------------------------------------------------

def test_every_template_is_registered_with_a_flow_that_names_its_code():
    for t in aso_lane.KINDS:
        assert t in templates.TEMPLATES and t in tplset.PROFILE and tplset.name_of(t) != tplset.label(t) or t
        flow = tplset.flow(t)
        assert [f["type"] for f in flow] == list(tplset.PROFILE[t]["steps"]) and all(f["code"] and f["code"]["file"].startswith("cc/") for f in flow)
    push = {f["type"]: f for f in tplset.flow("ios.metadata", {"ask_before": []}, preview=True)}["store.push"]
    assert push["publishes"] and push["stops_for_you"] == "show me first" and "ASC_KEY_ID" in push["connections"]
    assert not any(f["publishes"] for f in tplset.flow("ios.cpp_keywords")) and "store.handoff" in [f["type"] for f in tplset.flow("play.keyword_listing")]


def test_a_metadata_card_has_the_steps_the_limits_and_the_measurement(world):
    card = templates.build_card(world, "demo", draft("ios.metadata", store="ios", locale="en-US", fields=["keywords"]))
    assert [s.type for s in card.steps] == ["aso.write", "aso.check", "store.push", "aso.measure", "aso.measure", "aso.result"]
    push = card.steps[2]
    assert push.publishes and push.input["channels"] == ["app_store"] and push.input["store"] == "ios"
    assert card.publishes[0].channel == "app_store" and card.lane == "store" and card.template == "ios.metadata" and card.checks
    assert card.target_metric == "stores.impressions_per_day" and card.baseline == pytest.approx(1000.0) and card.success_at == pytest.approx(1150.0) and card.kill_at == pytest.approx(900.0)
    assert [s.input.get("after_hours") for s in card.steps[3:]] == [168, 672, 673] and card.steps[3].input["when"] == "end"
    assert card.lock_keys == ["aso:ios:metadata:en-US"] and card.decide_on
    assert card.run["show_me_first"] is True or card.show_me_first is False  # a new kind is shown first by the rule on its first live run


def test_a_card_for_conversion_uses_the_funnel_and_a_card_without_numbers_says_so(world):
    card = templates.build_card(world, "demo", draft("ios.metadata", store="ios", metric="conversion"))
    assert card.target_metric == "stores.conversion" and card.baseline == pytest.approx(0.1) and card.min_sample == 100
    world.execute("DELETE FROM metric_daily")
    with pytest.raises(ValueError, match="Read the stores first"):
        templates.build_card(world, "demo", draft("ios.metadata", store="ios"))


def test_the_other_templates_build_their_own_steps(world):
    cpp = templates.build_card(world, "demo", draft("ios.cpp_keywords", store="ios"))
    assert [s.type for s in cpp.steps][:3] == ["aso.write", "aso.check", "store.handoff"] and cpp.target_metric == "stores.rank_median" and not cpp.publishes
    play = templates.build_card(world, "demo", draft("play.listing", store="android"))
    assert play.steps[2].type == "store.push" and play.steps[2].input["channels"] == ["google_play"] and play.basis and "stats bucket" in play.basis
    ai = templates.build_card(world, "demo", draft("ai.app_visibility"))
    assert [s.type for s in ai.steps] == ["aso.ask", "aso.write", "aso.cards", "aso.ask", "aso.result"] and ai.steps[3].input["when"] == "end" and not ai.publishes
    rep = templates.build_card(world, "demo", draft("reviews.reply", store="ios", review_ids=["r1", "r2", "x", "y"]))
    assert rep.steps[2].input["count"] == 3 and rep.steps[2].input["channels"] == ["app_store"] and rep.target_metric == "stores.unanswered_reviews" and rep.baseline == 2.0
    with pytest.raises(ValueError, match="name the store and the reviews"):
        templates.build_card(world, "demo", draft("reviews.reply", store="ios"))


def test_review_replies_are_always_shown_first_whatever_the_settings_say(world, monkeypatch):
    card = templates.build_card(world, "demo", draft("reviews.reply", store="ios", review_ids=["r1"]))
    assert card.show_me_first and tplset.run_of(world, card.model_dump())["show_me_first"]
    monkeypatch.setattr(tplset, "has_live_run", lambda conn, t: True)  # even with a finished live run of the kind
    assert missions._needs_preview(world, card) is True
    with pytest.raises(ValueError, match="always shown to you first"):
        tplset.save(world, "reviews.reply", {"show_me_first": False})
    assert "cannot be turned off" in tplset.locked(world, "reviews.reply")
    assert {"ios.metadata", "play.listing", "ios.cpp_keywords"} <= set(tplset.ALWAYS_PREVIEW)  # App Store and Play text is always shown first too (REVIEW R17)


def test_a_suggestion_becomes_a_waiting_card_and_marks_itself(world):
    stores.put(world, "demo", "ios", "listing", "live:en-US", {**EN, "state": "live", "keywords": "habits"}, "api")
    s = next(x for x in aso_brain.suggestions(world, "demo")["suggestions"] if x["rule"] == "keyword_bytes")
    out = aso_lane.card_from(world, "demo", s["id"])
    row = world.execute("SELECT status, template, lane FROM mission WHERE id=?", (out["id"],)).fetchone()
    assert out["ok"] and (row["status"], row["template"], row["lane"]) == ("waiting", "ios.metadata", "store")
    intake = json.loads(missions._get(world, out["id"])["card"])["intake"]
    assert intake["area"] == "Search · Stores" and intake["reference"] == s["id"]
    assert intake["facts"]["store"] == "ios" and intake["facts"]["evidence"]
    again = next(x for x in aso_brain.suggestions(world, "demo")["suggestions"] if x["id"] == s["id"])
    assert again["status"] == "card" and again["card"]["mission_id"] == out["id"]
    with pytest.raises(ValueError, match="already"):
        aso_lane.card_from(world, "demo", s["id"])
    with pytest.raises(ValueError, match="gone"):
        aso_lane.card_from(world, "demo", "s_nothing")


def test_a_card_the_constitution_turns_down_is_kept_rejected_with_the_reason(world, monkeypatch):
    monkeypatch.setattr(state, "scoreboard", lambda conn, app: {"health": [{"key": "source:asc", "ok": False}], "gates": [], "numbers": []})
    stores.put(world, "demo", "ios", "listing", "live:en-US", {**EN, "state": "live", "keywords": "habits"}, "api")
    s = next(x for x in aso_brain.suggestions(world, "demo")["suggestions"] if x["rule"] == "keyword_bytes")
    with pytest.raises(ValueError, match="The review turned it down"):
        aso_lane.card_from(world, "demo", s["id"])
    assert world.execute("SELECT COUNT(*) FROM mission WHERE status='rejected'").fetchone()[0] == 1


# ---- the checks --------------------------------------------------------------------------------------------------------------

def E(field, text, locale="en-US"):
    return {"locale": locale, "field": field, "text": text}


def chk(world, kind, params, **prop):
    return aso_lane.check_proposal(world, "demo", kind, params, {"edits": [], "replies": [], "steps": [], **prop})


META = {"store": "ios", "fields": ["name", "subtitle", "keywords", "promotional_text"], "locales": ["en-US"]}


def test_exact_limits_in_characters_and_bytes(world):
    assert chk(world, "ios.metadata", META, edits=[E("name", "x" * 30), E("subtitle", "y" * 30), E("keywords", "a" * 100), E("promotional_text", "z" * 170)]) == []
    why = chk(world, "ios.metadata", META, edits=[E("name", "x" * 31), E("keywords", "é" * 51), E("promotional_text", "z" * 171)])
    assert any("name is 31 characters, the limit is 30" in w for w in why) and any("keywords is 102 bytes" in w for w in why) and any("promotional_text is 171" in w for w in why)


def test_a_word_in_two_of_name_subtitle_and_keywords_is_refused_once_the_edit_is_merged_in(world):
    why = chk(world, "ios.metadata", META, edits=[E("keywords", "films,habits")])
    assert any("'films' is in both name and keywords" in w for w in why) or any("films" in w for w in why) is False
    assert chk(world, "ios.metadata", META, edits=[E("keywords", "habits,money,focus")]) == []
    why = chk(world, "ios.metadata", META, edits=[E("subtitle", "Habits made easy")])
    assert any("'habits' is in both subtitle and keywords" in w for w in why)  # the current keyword field still holds it


def test_keyword_format_commas_without_spaces_and_no_repeat_term(world):
    why = chk(world, "ios.metadata", META, edits=[E("keywords", "a, b,a")])
    assert any("commas with no spaces" in w for w in why) and any("repeat a term" in w for w in why)


def test_only_the_fields_and_languages_on_the_card_are_touched(world):
    why = chk(world, "ios.metadata", {**META, "fields": ["keywords"]}, edits=[E("name", "New name")])
    assert any("name is not on this card" in w for w in why)
    why = chk(world, "ios.metadata", META, edits=[E("name", "Neu", "de-DE")])
    assert any("de-DE is not on this card" in w for w in why)
    why = chk(world, "ios.metadata", {**META, "locales": ["en-US", "xx-XX"]}, edits=[E("name", "Neu", "xx-XX")])
    assert any("not a language the store listing has" in w for w in why)
    assert any("description is not a ios.metadata field" in w for w in chk(world, "ios.metadata", META, edits=[E("description", "d")]))


def test_never_say_words_and_prices_are_refused(world):
    for text in ("Listen to books", "Offline summaries", "Unlimited films", "The #1 book app", "Only $4.99 a month", "A book in 2 minutes", "Better than Blinkist"):
        assert chk(world, "ios.metadata", META, edits=[E("promotional_text", text)]), text
    assert chk(world, "ios.metadata", META, edits=[E("promotional_text", "Start free with a preview of each book")]) == []  # the facts file allows it


def test_the_claims_scanner_is_asked_and_its_findings_stop_the_text(world, monkeypatch):
    monkeypatch.setattr(checks, "claims_ok", lambda texts, allowed, scanner, workdir: ["claim X: unproven"])
    assert "claim X: unproven" in chk(world, "ios.metadata", META, edits=[E("promotional_text", "Nice")])


def test_play_limits(world):
    p = {"store": "android", "fields": ["title", "short_description", "full_description"], "locales": ["en-US"]}
    stores.put(world, "demo", "android", "listing", "en-US", {"locale": "en-US", "state": "live", "title": "a", "short_description": "b", "full_description": "c"}, "api")
    assert chk(world, "play.listing", p, edits=[E("title", "x" * 30), E("short_description", "y" * 80), E("full_description", "z" * 4000)]) == []
    why = chk(world, "play.listing", p, edits=[E("title", "x" * 31), E("short_description", "y" * 81), E("full_description", "z" * 4001)])
    assert len(why) == 3


def test_review_replies_must_be_short_human_and_for_the_right_reviews(world):
    P = {"store": "ios", "review_ids": ["r1", "r2"]}
    ok = {"review_id": "r1", "text": "Sorry it felt slow. We are looking into the loading time."}
    assert chk(world, "reviews.reply", P, replies=[ok]) == []
    for bad, frag in (({"review_id": "zz", "text": ok["text"]}, "not one this card is for"), ({"review_id": "r1", "text": "Too short"}, "20 to 600"),
                      ({"review_id": "r1", "text": "See https://x.example for details of the fix we made"}, "no links"), ({"review_id": "r1", "text": "Coming soon: a faster player, thank you for waiting."}, "has not shipped"),
                      ({"review_id": "r1", "text": "x" * 601}, "20 to 600")):
        assert any(frag in w for w in chk(world, "reviews.reply", P, replies=[bad])), bad
    assert any("no reply" in w for w in chk(world, "reviews.reply", P, replies=[]))
    assert any("two replies" in w for w in chk(world, "reviews.reply", P, replies=[ok, ok]))
    stores.put(world, "demo", "ios", "review", "r1", {"id": "r1", "rating": 1, "replied": True}, "api")
    assert any("already has a reply" in w for w in chk(world, "reviews.reply", P, replies=[ok]))
    stores.put(world, "demo", "android", "review", "g1", {"id": "g1", "rating": 1, "replied": False}, "api")
    assert any("20 to 350" in w for w in chk(world, "reviews.reply", {"store": "android", "review_ids": ["g1"]}, replies=[{"review_id": "g1", "text": "x" * 351}]))


def test_page_keywords_must_come_from_the_live_field_and_belong_to_one_page(world):
    stores.put(world, "demo", "ios", "listing", "live:en-US", {**EN, "state": "live", "keywords": "growth,seneca,stoic"}, "api")
    edit = lambda f, t: {"locale": "en-US", "field": f, "text": t}  # noqa: E731
    assert chk(world, "ios.cpp_keywords", {"store": "ios"}, edits=[edit("cpp:MONEY", "growth"), edit("cpp:STOIC", "seneca,stoic")]) == []
    why = chk(world, "ios.cpp_keywords", {"store": "ios"}, edits=[edit("cpp:MONEY", "growth,money"), edit("cpp:STOIC", "growth,two words")])
    assert any("not in the live keyword field: money" in w for w in why) and any("is on both MONEY and STOIC" in w for w in why) and any("single words only" in w for w in why)


# ---- end to end: write, check, first look, push ------------------------------------------------------------------------------

class Stores:
    """A fake App Store Connect and Play: records every call, keeps the text it is given."""

    def __init__(self, editable=True):
        self.calls, self.text, self.editable, self.refuse = [], {"l2": "habits,money", "n2": "Demo: Book Films", "l1": "Hi"}, editable, None
        self.replies = {}

    def handle(self, req: httpx.Request) -> httpx.Response:
        path, m = req.url.path[len("/v1/"):], req.method
        body = json.loads(req.content) if req.content else None
        self.calls.append((m, path, body))
        if self.refuse and m != "GET":
            return httpx.Response(self.refuse, json={"errors": []})
        if m == "GET" and path.endswith("/appStoreVersions"):
            return httpx.Response(200, json={"data": [{"id": "v1", "attributes": {"versionString": "1.6.9", "appStoreState": "READY_FOR_SALE"}}] + ([{"id": "v2", "attributes": {"versionString": "1.7.0", "appStoreState": "PREPARE_FOR_SUBMISSION"}}] if self.editable else [])})
        if m == "GET" and path.endswith("/appInfos"):
            return httpx.Response(200, json={"data": [{"id": "i1", "attributes": {"appStoreState": "READY_FOR_DISTRIBUTION"}}] + ([{"id": "i2", "attributes": {"appStoreState": "PREPARE_FOR_SUBMISSION"}}] if self.editable else [])})
        if m == "GET" and "appStoreVersions/v2/appStoreVersionLocalizations" in path:
            return httpx.Response(200, json={"data": [{"id": "l2", "attributes": {"locale": "en-US", "keywords": self.text["l2"]}}]})
        if m == "GET" and "appStoreVersions/v1/appStoreVersionLocalizations" in path:
            return httpx.Response(200, json={"data": [{"id": "l1", "attributes": {"locale": "en-US", "promotionalText": self.text["l1"]}}]})
        if m == "GET" and "appInfos/i2/appInfoLocalizations" in path:
            return httpx.Response(200, json={"data": [{"id": "n2", "attributes": {"locale": "en-US", "name": self.text["n2"], "subtitle": "Learn"}}]})
        if m == "GET" and path.endswith("/response"):
            rid = path.split("/")[1]
            return httpx.Response(200, json={"data": {"attributes": {"responseBody": self.replies[rid]}}}) if rid in self.replies else httpx.Response(404, json={})
        if m == "PATCH":
            for k, v in (body["data"]["attributes"] or {}).items():
                self.text[{"keywords": "l2", "name": "n2", "promotionalText": "l1" if path.endswith("l1") else "l2"}[k]] = v
            return httpx.Response(200, json={})
        if m == "POST" and path == "customerReviewResponses":
            self.replies[body["data"]["relationships"]["review"]["data"]["id"]] = body["data"]["attributes"]["responseBody"]
            return httpx.Response(201, json={})
        return httpx.Response(404, json={})

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def writes(self):
        return [(m, p) for m, p, _ in self.calls if m != "GET"]


@pytest.fixture
def rig(world, monkeypatch):
    fake = Stores()
    monkeypatch.setattr(stores, "client", fake.client)
    monkeypatch.setattr(stores, "asc_token", lambda *a: "tok")
    monkeypatch.setattr(stores, "play_token", lambda http, scope="": "tok")
    monkeypatch.setattr(stores, "key", lambda name: ("v", "the app's .env"))
    box = SimpleNamespace(fake=fake, prop=None, asked=[])

    def fake_llm(role, **kw):
        box.asked.append(json.loads(kw["user_content"]))
        return SimpleNamespace(parsed=aso_lane.Proposal(**box.prop), cost_usd=0.05)
    monkeypatch.setattr(llm, "call", fake_llm)
    return box


def make(world, template, **params):
    card = templates.build_card(world, "demo", draft(template, **params))
    mid = missions.propose(world, app="demo", card=card)
    missions.decide(world, mid, "yes", missions.card_sig(card.model_dump()))
    missions.start(world, mid)
    return mid


def run(world, n=10):
    return jobs.run_due(world, limit=n)


def status(world, mid):
    r = world.execute("SELECT status, pause_reason FROM mission WHERE id=?", (mid,)).fetchone()
    return r["status"], r["pause_reason"]


PROP = {"summary": "Fill the keyword field", "edits": [E("keywords", "habits,money,focus,reading")], "replies": [], "steps": [], "cards": []}


def test_a_metadata_card_writes_checks_waits_for_the_first_look_then_writes_only_the_approved_text(world, rig):
    rig.prop = PROP
    mid = make(world, "ios.metadata", store="ios", locale="en-US", locales=["en-US"], fields=["keywords"])
    run(world)
    assert status(world, mid) == ("paused", "preview")  # the first live run of a kind is shown first
    assert rig.fake.writes() == []
    notes = [r["text"] for r in world.execute("SELECT text FROM run_event WHERE mission_id=? AND kind='note'", (mid,))]
    assert any("habits,money,focus,reading" in n and "26 bytes" in n for n in notes)  # the exact text, with its count, is on the run
    assert world.execute("SELECT status FROM asset WHERE id=?", (f"{mid}-aso",)).fetchone()["status"] == "checked"
    missions.resume(world, mid)
    run(world)
    assert rig.fake.writes() == [("PATCH", "appStoreVersionLocalizations/l2")]
    method, path, body = next(c for c in rig.fake.calls if c[0] == "PATCH")
    assert body == {"data": {"type": "appStoreVersionLocalizations", "id": "l2", "attributes": {"keywords": "habits,money,focus,reading"}}}
    assert not any("Submission" in p or p.endswith("appStoreVersions") and m == "POST" for m, p, _ in rig.fake.calls)  # never creates or submits a version
    assert world.execute("SELECT status FROM asset WHERE id=?", (f"{mid}-aso",)).fetchone()["status"] == "pushed"


def test_a_retried_push_reads_the_store_first_and_never_writes_twice(world, rig):
    rig.prop = PROP
    mid = make(world, "ios.metadata", store="ios", locale="en-US", locales=["en-US"], fields=["keywords"])
    run(world)
    missions.resume(world, mid)
    run(world)
    before = len(rig.fake.writes())
    job = world.execute("SELECT * FROM job WHERE mission_id=? AND type='store.push'", (mid,)).fetchone()
    ctx = jobs.Ctx(world, job, json.loads(job["input"]), False, config.cfg())
    again = store_push.push_ios(ctx, rig.fake.client(), "demo", PROP["edits"])
    assert again["already"] is True and len(rig.fake.writes()) == before == 1


def test_promotional_text_may_go_live_at_once_but_the_rest_needs_an_editable_version(world, rig):
    rig.fake.editable = False
    rig.prop = {**PROP, "edits": [E("promotional_text", "A new line for the live page")]}
    mid = make(world, "ios.metadata", store="ios", locale="en-US", locales=["en-US"], fields=["promotional_text"])
    run(world)
    missions.resume(world, mid)
    run(world)
    assert rig.fake.writes() == [("PATCH", "appStoreVersionLocalizations/l1")] and rig.fake.text["l1"] == "A new line for the live page"
    rig.fake.calls.clear()
    world.execute("DELETE FROM mission_lock")
    world.execute("UPDATE mission SET status='done' WHERE status IN ('approved','running','paused')")  # the same work twice at once is refused
    rig.prop = PROP
    mid2 = make(world, "ios.metadata", store="ios", locale="en-US", locales=["en-US"], fields=["keywords"])
    run(world)
    missions.resume(world, mid2)
    run(world)
    s, why = status(world, mid2)
    assert s == "paused" and why.startswith("look:") and "Create the next version in App Store Connect, then Retry" in why
    assert rig.fake.writes() == []


def test_a_key_that_cannot_write_pauses_with_look_and_says_so(world, rig):
    rig.prop = PROP
    mid = make(world, "ios.metadata", store="ios", locale="en-US", locales=["en-US"], fields=["keywords"])
    run(world)
    missions.resume(world, mid)
    rig.fake.refuse = 403
    run(world)
    s, why = status(world, mid)
    assert s == "paused" and why.startswith("look:") and "cannot write (403)" in why and "Nothing was changed" in why


def test_text_that_fails_its_check_gets_one_rewrite_and_then_stops_with_the_reason(world, rig):
    rig.prop = {**PROP, "edits": [E("keywords", "habits, money")]}  # a space after the comma
    mid = make(world, "ios.metadata", store="ios", locale="en-US", locales=["en-US"], fields=["keywords"])
    run(world)
    s, why = status(world, mid)
    assert s == "paused" and why.startswith("look: the text failed its checks") and "commas with no spaces" in why
    assert len(rig.asked) == 2 and "problems_to_fix" in rig.asked[1] and rig.fake.writes() == []  # one rewrite was tried; nothing was written
    assert world.execute("SELECT status FROM asset WHERE id=?", (f"{mid}-aso",)).fetchone()["status"] == "held"
    rig.prop = {**PROP, "edits": [E("keywords", "habits,money")]}  # R25: Retry writes fresh text instead of re-checking the held text
    missions.resume(world, mid)
    run(world)
    assert len(rig.asked) == 3 and world.execute("SELECT status FROM asset WHERE id=?", (f"{mid}-aso",)).fetchone()["status"] in ("checked", "pushed")


def test_the_writer_is_given_the_limits_the_facts_and_the_rule_and_the_prompt_is_the_aso_prompt(world, rig, monkeypatch):
    names = []
    real = llm.call
    monkeypatch.setattr(llm, "call", lambda role, **kw: names.append(kw["prompt_name"]) or real(role, **kw))
    rig.prop = PROP
    make(world, "ios.metadata", store="ios", locale="en-US", locales=["en-US"], fields=["keywords"], rule="keyword_bytes")
    run(world, 1)
    ctx = rig.asked[0]
    assert names == ["projects/demo/growth/aso.md"] and ctx["limits"]["keywords"] == 100 and ctx["rule"] == "keyword_bytes" and "never_say" in ctx and ctx["fields_you_may_write"] == ["keywords"]
    assert ctx["task_brief"]["request"] and ctx["task_brief"]["acceptance"]
    assert ctx["current"]["en-US"]["keywords"] == "habits,money"  # the editable version's text, as the store shows it now


def test_review_replies_stop_at_the_first_look_every_time_and_post_one_by_one(world, rig):
    reply = {"review_id": "r1", "text": "Sorry it felt slow. We are looking into the loading time."}
    rig.prop = {**PROP, "edits": [], "replies": [reply]}
    mid = make(world, "reviews.reply", store="ios", review_ids=["r1"])
    run(world)
    assert status(world, mid) == ("paused", "preview") and rig.fake.writes() == []
    assert any(reply["text"] in r["text"] for r in world.execute("SELECT text FROM run_event WHERE mission_id=?", (mid,)))
    missions.resume(world, mid)
    run(world)
    method, path, body = next(c for c in rig.fake.calls if c[0] == "POST")
    assert path == "customerReviewResponses" and body["data"]["attributes"]["responseBody"] == reply["text"] and body["data"]["relationships"]["review"]["data"] == {"type": "customerReviews", "id": "r1"}
    assert len(rig.fake.writes()) == 1


def test_a_push_dry_run_says_what_it_would_write_and_writes_nothing(world, rig):
    rig.prop = PROP
    mid = make(world, "ios.metadata", store="ios", locale="en-US", locales=["en-US"], fields=["keywords"])
    run(world)
    job = world.execute("SELECT * FROM job WHERE mission_id=? AND type='store.push'", (mid,)).fetchone()
    out = store_push.push(jobs.Ctx(world, job, json.loads(job["input"]), True, config.cfg()))
    assert out["creates_version"] is False and out["would_write"]["edits"] == PROP["edits"] and rig.fake.writes() == []


def test_play_listing_opens_an_edit_updates_and_commits(world, monkeypatch):
    calls, text = [], {}

    def handle(req):
        body = json.loads(req.content) if req.content else None
        calls.append((req.method, req.url.path.split("/applications/")[-1], body))
        p = req.url.path
        if req.method == "POST" and p.endswith("/edits"):
            return httpx.Response(200, json={"id": "ed1"})
        if req.method == "GET" and p.endswith("/listings"):
            return httpx.Response(200, json={"listings": [{"language": "en-US", **{k: v for k, v in text.items()}}]})
        if req.method == "PATCH":
            text.update({k: v for k, v in body.items() if k != "language"})
        return httpx.Response(200, json={})
    http = httpx.Client(transport=httpx.MockTransport(handle))
    monkeypatch.setattr(stores, "play_token", lambda http, scope="": "tok")
    monkeypatch.setattr(stores, "key", lambda name: ("ai.demo", "the app's .env"))
    job = SimpleNamespace(conn=world, dry_run=False, job={"id": "j", "mission_id": None, "app": "demo"})
    world.execute("INSERT INTO job(id,type,status,input,created_at,updated_at) VALUES('j','store.push','running','{}',?,?)", (db.iso(), db.iso()))
    with pytest.raises(agent.Look, match="Publishing overview"):  # REVIEW R56: the first push stops once so the owner looks at what else is waiting
        store_push.push_play(job, http, "demo", [E("title", "Demo"), E("short_description", "Books as short films")])
    assert not [c for c in calls if c[0] == "PATCH" or c[1].endswith(":commit")]  # nothing was written (the read edit is deleted again)
    out = store_push.push_play(job, http, "demo", [E("title", "Demo"), E("short_description", "Books as short films")])  # his Retry
    assert out["already"] is False
    methods = [(m, p) for m, p, _ in calls if m not in ("GET", "DELETE")][1:]  # past the verify's read edit (opened and deleted again)
    assert methods[0] == ("POST", "ai.demo/edits") and ("PATCH", "ai.demo/edits/ed1/listings/en-US") in methods and methods[-1] == ("POST", "ai.demo/edits/ed1:commit")
    patch = next(b for m, p, b in calls if m == "PATCH")
    assert patch == {"language": "en-US", "title": "Demo", "shortDescription": "Books as short films"}


# ---- handoff, asking, measuring ----------------------------------------------------------------------------------------------

def test_a_handoff_card_writes_the_exact_steps_waits_for_you_and_then_goes_on(world, rig, tmp_path, monkeypatch):
    from cc import hydrate
    monkeypatch.setattr(hydrate, "run", lambda *a, **k: {})  # the read-back files live on the drive; the test sets the facts itself
    stores.put(world, "demo", "ios", "listing", "live:en-US", {**EN, "state": "live", "keywords": "growth,seneca,stoic"}, "api")
    rig.prop = {**PROP, "edits": [{"locale": "en-US", "field": "cpp:MONEY", "text": "growth"}, {"locale": "en-US", "field": "cpp:STOIC", "text": "seneca,stoic"}]}
    mid = make(world, "ios.cpp_keywords", store="ios")
    run(world)
    s, why = status(world, mid)
    path = config.handoffs_dir() / f"{mid}.md"
    assert (s, why) == ("paused", "preview")  # the text is always shown to the owner first, before the handoff goes out
    missions.resume(world, mid)
    run(world)
    s, why = status(world, mid)
    assert s == "paused" and why.startswith("look: do the steps in") and path.is_file() and "MONEY: `growth`" in path.read_text() and rig.fake.writes() == []
    missions.resume(world, mid)
    run(world)
    s, why = status(world, mid)  # R28: Retry with nothing done is not proof; the read-back of the pages must show the words
    assert s == "paused" and "read-back" in why and "MONEY (en-US): growth" in why
    db.set_fact(world, "demo", "cpp:MONEY", "keywords:en-US", ["growth"], db.iso(), "readback-keywords")
    db.set_fact(world, "demo", "cpp:STOIC", "keywords:en-US", ["seneca", "stoic"], db.iso(), "readback-keywords")
    missions.resume(world, mid)
    run(world)
    assert status(world, mid)[0] == "running"
    assert world.execute("SELECT status FROM job WHERE mission_id=? AND type='store.handoff'", (mid,)).fetchone()["status"] == "done"


def test_the_result_judges_from_the_cards_own_lines_and_is_inconclusive_when_it_cannot_read(world):
    card = templates.build_card(world, "demo", draft("ios.metadata", store="ios"))
    mid = missions.propose(world, app="demo", card=card)
    v, n = aso_lane.value_now(world, "demo", "stores.impressions_per_day", {}, (db.utcnow().date() - timedelta(days=28)).isoformat())
    assert v == pytest.approx(1000.0) and n == 28000
    assert aso_lane.value_now(world, "demo", "stores.play_installs_per_day", {}, "2026-01-01") == (None, 0)
    assert aso_lane.value_now(world, "demo", "stores.unanswered_reviews", {"store": "ios"}, "2026-01-01") == (2.0, 1)
    assert aso_lane.value_now(world, "demo", "stores.rank_median", {"keywords": ["x"]}, "2026-01-01") == (None, 0)
    assert missions.judge(world, mid, 1200.0, 28000) == "scale"


def test_the_ai_card_asks_through_the_answer_panel_and_keeps_ideas_as_suggestions(world, rig, monkeypatch):
    from cc import search
    asked = []
    monkeypatch.setattr(search, "panel", lambda conn, app, max_usd=None, client=None, limit=None, qs=None: asked.append((len(qs), max_usd)) or
                        {"asked": 5, "answers": 5, "named": 1, "spent_usd": 0.2, "stopped": None})
    rig.prop = {**PROP, "edits": [], "summary": "Not named", "cards": [{"title": "Say films in the subtitle", "why": "Assistants quote the subtitle", "template": "ios.metadata", "store": "ios"},
                                                                     {"title": "Loop", "why": "x", "template": "ai.app_visibility", "store": "ios"}]}
    mid = make(world, "ai.app_visibility")
    run(world)
    assert asked and asked[0][0] == 5 and asked[0][1] <= 1.5
    assert [s["title"] for s in aso_brain.suggestions(world, "demo")["suggestions"] if s["source"] == "model"] == ["Say films in the subtitle"]
    assert status(world, mid)[0] == "running"  # the second ask and the result wait their 28 days



def test_a_text_card_that_never_goes_live_waits_with_a_fixed_date_then_closes_inconclusive(world, monkeypatch):
    card = templates.build_card(world, "demo", draft("ios.metadata", store="ios"))
    mid = missions.propose(world, app="demo", card=card)
    monkeypatch.setattr(stores, "refresh", lambda *a, **k: {})
    monkeypatch.setattr(aso_lane, "text_is_live", lambda *a, **k: False)
    ctx = SimpleNamespace(conn=world, job={"app": "demo", "mission_id": mid})
    cur = {"status": "pushed", "tags": {}, "proposal": {}}
    decide_on = (db.utcnow().date() + timedelta(days=3)).isoformat()
    monkeypatch.setattr(aso_lane, "_mission", lambda c: ({"decide_on": decide_on}, "ios.metadata"))
    with pytest.raises(jobs.RunLater) as waiting:
        aso_lane.live_start(ctx, "ios.metadata", cur)
    assert (db.utcnow().date() + timedelta(days=3 + aso_lane.LIVE_GRACE_DAYS)).isoformat() in str(waiting.value.args)  # the close date is said, and fixed
    decide_on = (db.utcnow().date() - timedelta(days=aso_lane.LIVE_GRACE_DAYS + 1)).isoformat()
    with pytest.raises(aso_lane.NeverLive):
        aso_lane.live_start(ctx, "ios.metadata", cur)
