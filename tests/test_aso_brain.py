"""The suggestions: each rule from a seeded snapshot, with its evidence; stable ids; "Not now"; "Find more" only with the quote accepted."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from cc import aso_brain, config, db, llm, stores


def listing(conn, locale="en-US", state="live", **kw):
    v = {"state": state, "version": "1.6.9", "locale": locale, "name": "Demo: Book Films", "subtitle": "Learn from books", "keywords": "habits,money,stoic", "promotional_text": "", "description": "", "whats_new": "", **kw}
    stores.put(conn, "demo", "ios", "listing", f"{state}:{locale}", v, "api")


def rank(conn, kw, pos, country="us"):
    stores.put(conn, "demo", "ios", "rank", f"{country}:{kw}", {"keyword": kw, "country": country, "position": pos, "previous": None, "at": db.iso()}, "public")


def review(conn, store, id_, rating, replied=False):
    stores.put(conn, "demo", store, "review", id_, {"id": id_, "rating": rating, "body": "x", "at": "2026-12-01", "replied": replied}, "api")


def by_rule(conn):
    return {s["rule"]: s for s in aso_brain.suggestions(conn, "demo")["suggestions"]}


def test_unused_keyword_bytes_are_flagged_with_the_count(conn):
    listing(conn, keywords="habits,money")
    s = by_rule(conn)["keyword_bytes"]
    assert s["template"] == "ios.metadata" and s["store"] == "ios" and "88 of 100" in s["title"] or "unused" in s["title"]
    assert s["evidence"][0]["metric"] == "keyword field bytes used" and s["evidence"][0]["value"] == "12 of 100" and s["evidence"][0]["source"] == "api" and s["evidence"][0]["at"]
    assert s["params"]["fields"] == ["keywords"] and s["quote_usd"] >= 1.0 and s["impact"] == "medium"
    listing(conn, keywords="x" * 95)
    assert "keyword_bytes" not in by_rule(conn)


def test_a_word_repeated_across_name_subtitle_and_keywords_is_flagged(conn):
    listing(conn, name="Demo: Book Films", subtitle="Learn from books", keywords="book,habits,films")
    s = by_rule(conn)["repeated_word"]
    assert s["evidence"][0]["value"] == "book, films" and s["params"]["repeated"] == ["book", "films"]
    listing(conn, keywords="habits,money")
    assert "repeated_word" not in by_rule(conn)


def test_ranked_keywords_at_11_to_50_are_grouped_into_one_suggestion(conn):
    for kw, pos in (("book summary", 14), ("visual learning", 33), ("habits", 3), ("money", 80), ("atomic", None)):
        rank(conn, kw, pos)
    s = by_rule(conn)["rank_11_50"]
    assert s["impact"] == "high" and "2 keywords rank 11 to 50" in s["title"]
    assert s["evidence"][0]["value"] == "book summary (US 14); visual learning (US 33)" and s["evidence"][0]["source"] == "public"
    assert s["params"]["keywords"] == ["book summary", "visual learning"]


def test_a_language_with_the_english_text_is_flagged_but_english_variants_are_not(conn):
    listing(conn)
    listing(conn, "de-DE", name="Demo: Bücher", subtitle="Learn from books", keywords="habits,money,stoic")
    listing(conn, "en-GB")
    listing(conn, "fr-FR", name="Demo: Livres", subtitle="Lire en images", keywords="livres,habitudes")
    s = by_rule(conn)["untranslated"]
    assert s["params"]["locales"] == ["de-DE"] and "1 language" in s["title"] and "subtitle, keywords" in s["evidence"][0]["value"]


def test_custom_pages_without_keywords_are_flagged_and_pages_with_them_are_not(conn):
    stores.put(conn, "demo", "ios", "page", "p1", {"id": "p1", "name": "CPP-MONEY · Money", "visible": True, "keywords": {"en-US": ["growth"]}}, "api")
    stores.put(conn, "demo", "ios", "page", "p2", {"id": "p2", "name": "CPP-STOIC · Stoic", "visible": True, "keywords": {}}, "api")
    stores.put(conn, "demo", "ios", "page", "p3", {"id": "p3", "name": "CPP-OLD · Old", "visible": False, "keywords": {}}, "api")
    s = by_rule(conn)["cpp_no_keywords"]
    assert s["template"] == "ios.cpp_keywords" and s["params"]["pages"] == ["CPP-STOIC · Stoic"]
    db.set_fact(conn, "demo", "cpp:STOIC", "keywords:en-US", ["seneca"], db.iso(), "t")  # a saved link counts too
    assert "cpp_no_keywords" not in by_rule(conn)


def test_unanswered_one_to_three_star_reviews_are_flagged_per_store(conn):
    review(conn, "ios", "a", 1)
    review(conn, "ios", "b", 3)
    review(conn, "ios", "c", 5)
    review(conn, "ios", "d", 2, replied=True)
    review(conn, "android", "g", 2)
    got = [s for s in aso_brain.suggestions(conn, "demo")["suggestions"] if s["rule"] == "unanswered_reviews"]
    assert {s["store"] for s in got} == {"ios", "android"}
    ios = next(s for s in got if s["store"] == "ios")
    assert ios["template"] == "reviews.reply" and ios["params"]["review_ids"] == ["a", "b"] and ios["evidence"][0]["value"] == 2


def test_saved_play_keyword_listings_that_are_not_live(conn, tmp_path, monkeypatch):
    folder = tmp_path / "listings"  # tmp_path also holds the isolated root, so the saved listings get their own folder
    for n in ("habits-focus", "money-investing", ".hidden"):
        (folder / n).mkdir(parents=True)
    apps = config.apps()
    monkeypatch.setattr(config, "apps", lambda: {**apps, "demo": {**apps["demo"], "aso": {**apps["demo"]["aso"], "play_keyword_listings": {"dir": str(folder), "live": ["money-investing"]}}}})
    s = by_rule(conn)["play_listings_not_live"]
    assert s["template"] == "play.keyword_listing" and s["params"]["listings"] == ["habits-focus"] and s["evidence"][0]["source"] == "drive"


def week_numbers(conn, rates):
    """One full week per entry, oldest first, 400 page views each, ending with the last whole week."""
    today = db.utcnow().date()
    last_monday = today - timedelta(days=today.weekday() + 7)
    for i, rate in enumerate(reversed(rates)):
        day = (last_monday - timedelta(weeks=i)).isoformat()
        db.upsert_metric(conn, "demo", day, "asc", "page_views", 400, "")
        db.upsert_metric(conn, "demo", day, "asc", "downloads", 400 * rate, "")


def test_conversion_below_our_own_median_is_flagged_and_a_steady_week_is_not(conn):
    week_numbers(conn, [0.10, 0.11, 0.10, 0.09, 0.10, 0.05])
    s = by_rule(conn)["conversion_drop"]
    assert s["params"]["metric"] == "conversion" and "5.0%" in s["title"] and "10.0%" in s["title"] and s["impact"] == "high"
    conn.execute("DELETE FROM metric_daily")
    week_numbers(conn, [0.10, 0.11, 0.10, 0.09, 0.10, 0.095])
    assert "conversion_drop" not in by_rule(conn)


def test_a_week_with_too_few_views_is_not_judged(conn):
    week_numbers(conn, [0.10, 0.10, 0.10, 0.10, 0.10, 0.01])
    conn.execute("UPDATE metric_daily SET value=value/10 WHERE metric='page_views'")
    assert "conversion_drop" not in by_rule(conn)


def answer(conn, qtext, named, engine="claude"):
    from cc import search
    conn.execute("INSERT INTO search_answer(app,run_id,engine,question_id,repeat,at,named,cited_us,position,names,cited,answer,usd) VALUES('demo','r',?,?,1,?,?,0,NULL,'[]','[]','a',0)",
                 (engine, search.qid(qtext), db.iso(), int(named)))


def test_ai_answers_that_do_not_name_us_are_flagged_and_never_asked_is_its_own_finding(conn):
    qs = stores.acfg("demo")["app_questions"]
    s = by_rule(conn)["ai_not_asked"]
    assert s["template"] == "ai.app_visibility" and s["evidence"][0]["value"] == f"0 of {len(qs)}"
    for q in qs[:4]:
        answer(conn, q, False)
    answer(conn, qs[4], True)
    s = by_rule(conn)["ai_not_named"]
    assert s["evidence"][0]["value"] == "1 of 5" and s["evidence"][0]["source"] == "agent"
    answer(conn, qs[0], True, "chatgpt")
    answer(conn, qs[1], True, "chatgpt")
    answer(conn, qs[2], True, "chatgpt")
    assert "ai_not_named" not in by_rule(conn)


def test_ids_are_stable_and_not_now_hides_one_until_the_finding_changes(conn):
    listing(conn, keywords="habits")
    first = aso_brain.suggestions(conn, "demo")["suggestions"][0]
    again = aso_brain.suggestions(conn, "demo")["suggestions"][0]
    assert first["id"] == again["id"] and first["id"].startswith("s_")
    aso_brain.dismiss(conn, "demo", first["id"])
    out = aso_brain.suggestions(conn, "demo")
    assert first["id"] not in {s["id"] for s in out["suggestions"]} and out["dismissed"] == 1
    for r in range(3):
        rank(conn, f"k{r}", 20 + r)
    after = aso_brain.suggestions(conn, "demo")["suggestions"]
    assert first["id"] not in {s["id"] for s in after} and "rank_11_50" in {s["rule"] for s in after}  # the set-aside one stays set aside; a new finding is a new id


def test_suggestions_are_ordered_by_impact_and_carry_every_field(conn):
    listing(conn, keywords="habits")
    rank(conn, "book summary", 14)
    out = aso_brain.suggestions(conn, "demo")["suggestions"]
    order = {"high": 0, "medium": 1, "low": 2}
    assert out[0]["rule"] == "rank_11_50" and [order[s["impact"]] for s in out] == sorted(order[s["impact"]] for s in out)
    for s in out:
        assert set(s) >= {"id", "store", "title", "why", "evidence", "impact", "template", "params", "quote_usd", "status", "card"} and s["status"] == "open" and s["card"] is None
        assert all(set(e) == {"metric", "value", "source", "at"} for e in s["evidence"])


def test_find_more_needs_the_quote_accepted_and_keeps_ideas_as_model_suggestions(conn, monkeypatch):
    listing(conn)
    calls = []

    def fake(role, **kw):
        calls.append(kw.get("dry_run"))
        if kw.get("dry_run"):
            return SimpleNamespace(cost_usd=0.12, parsed=None)
        return SimpleNamespace(cost_usd=0.07, parsed=aso_brain.Ideas(ideas=[aso_brain.Idea(title="Name the app by its use", why="The subtitle does not say films", template="ios.metadata", store="ios"),
                                                                           aso_brain.Idea(title="Bad template", why="x", template="made.up", store="ios")]))
    monkeypatch.setattr(llm, "call", fake)
    assert aso_brain.find_more_quote(conn, "demo")["max_usd"] == 0.12
    with pytest.raises(ValueError, match="accept"):
        aso_brain.find_more(conn, "demo", 0.05)
    assert aso_brain.find_more(conn, "demo", 0.12)["kept"] == 1
    s = next(x for x in aso_brain.suggestions(conn, "demo")["suggestions"] if x["source"] == "model")
    assert s["title"] == "Name the app by its use" and s["evidence"][0]["source"] == "model"
