"""What to do next on the stores, from the numbers. Rules first, and free: each rule reads the snapshot (cc/stores.py), the saved page facts and
the stored answers, and says what it saw (value, source, date), why it matters, which template would do it and what a card would cost at most.
Nothing here calls the network or a model, except `find_more`, which asks one model call (quoted first) for ideas the rules cannot see.
A suggestion has a stable id (the same finding keeps its id), so a "Not now" holds until the finding changes."""
import hashlib
import json
import re
import statistics
from datetime import date, timedelta

from pydantic import BaseModel

from cc import config, db, stores, tplset

FIND_PROMPT = "projects/demo/command-center/aso-find-more.md"
TEMPLATES = ("ios.metadata", "ios.cpp_keywords", "play.listing", "play.keyword_listing", "reviews.reply", "ai.app_visibility")
KEYWORD_BYTES_SLACK = 8        # keyword field bytes left over before it counts as unused
RANK_BAND = (11, 50)
CONVERSION_FLOOR = 0.85        # the latest week's conversion below this share of our own median is a drop
MIN_VIEWS = 100                # page views in a week for its conversion to count
IMPRESSIONS_FLOOR = 0.75       # the last 7 days a day under this share of the 28 days before is a fall (the alarm in cc.watch is the harder 60%)
PAGE_QUIET_DAYS = 14           # a page with no impressions for this long ...
PAGE_BEFORE_MIN = 100          # ... after at least this many in the 28 days before, has lost its traffic
LOST_RANK = 50                 # a money term below this, or unranked, is lost when it once ranked in the top 15
WAS_TOP = 15
OTHER_LANGUAGES = ("de", "es", "fr", "hi", "ru", "pt", "it", "ja", "ko", "zh", "ar", "tr", "nl", "pl", "id", "th", "vi")
ENGLISH = "en"


class Idea(BaseModel):
    title: str
    why: str
    template: str
    store: str


class Ideas(BaseModel):
    ideas: list[Idea]


def sid(rule: str, store: str, subject: str) -> str:
    return "s_" + hashlib.sha1(f"{rule}|{store}|{subject}".encode()).hexdigest()[:10]


def ev(metric: str, value, source: str, at: str | None) -> dict:
    return {"metric": metric, "value": value, "source": source, "at": at}


def _quote(conn, template: str) -> float:
    return float(tplset.current(conn, template)[1]["claude_max_usd"])


def _s(conn, rule: str, store: str, subject: str, title: str, why: str, evidence: list[dict], impact: str, template: str, params: dict | None = None) -> dict:
    return {"id": sid(rule, store, subject), "rule": rule, "store": store, "title": title, "why": why, "evidence": evidence, "impact": impact, "template": template,
            "params": {"rule": rule, **(params or {})}, "quote_usd": round(_quote(conn, template), 2), "source": "rules"}


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W_][\w'-]*", (text or "").lower())]


# ---- the rules ------------------------------------------------------------------------------------------------------------

def keyword_bytes(conn, app: str, snap: list[dict]) -> list[dict]:
    out = []
    for r in snap:
        v = r["value"]
        if (r["store"], r["kind"]) != ("ios", "listing") or v.get("state") != "live" or v.get("locale") != "en-US":
            continue
        used = len((v.get("keywords") or "").encode())
        left = 100 - used
        if left >= KEYWORD_BYTES_SLACK:
            out.append(_s(conn, "keyword_bytes", "ios", v["locale"], f"The keyword field ({v['locale']}) leaves {left} of 100 bytes unused",
                          "Each unused byte is a search term Apple does not index. Fill it with words that are not already in the name or subtitle.",
                          [ev("keyword field bytes used", f"{used} of 100", r["source"], r["fetched_at"])], "medium", "ios.metadata", {"locale": v["locale"], "fields": ["keywords"]}))
    return out


def repeated_words(conn, app: str, snap: list[dict]) -> list[dict]:
    out = []
    for r in snap:
        v = r["value"]
        if (r["store"], r["kind"]) != ("ios", "listing") or v.get("state") != "live":
            continue
        seen: dict[str, list[str]] = {}
        for field in ("name", "subtitle"):
            for w in set(_words(v.get(field) or "")):
                seen.setdefault(w, []).append(field)
        for w in set(_words((v.get("keywords") or "").replace(",", " "))):
            seen.setdefault(w, []).append("keywords")
        dup = {w: f for w, f in seen.items() if len(f) > 1 and len(w) > 2}
        if dup:
            words = ", ".join(sorted(dup))
            out.append(_s(conn, "repeated_word", "ios", v["locale"], f"{len(dup)} word{'s' if len(dup) != 1 else ''} repeated across the name, subtitle and keywords ({v['locale']})",
                          "Apple indexes each word once across the name, subtitle and keyword field. A repeat wastes room that another search term could use.",
                          [ev("repeated words", words, r["source"], r["fetched_at"])], "medium", "ios.metadata", {"locale": v["locale"], "fields": ["keywords"], "repeated": sorted(dup)}))
    return out


def ranks_11_50(conn, app: str, snap: list[dict]) -> list[dict]:
    near = [r for r in snap if (r["store"], r["kind"]) == ("ios", "rank") and r["value"].get("position") and RANK_BAND[0] <= r["value"]["position"] <= RANK_BAND[1]]
    if not near:
        return []
    near.sort(key=lambda r: r["value"]["position"])
    terms = [f"{r['value']['keyword']} ({r['value']['country'].upper()} {r['value']['position']})" for r in near[:8]]
    return [_s(conn, "rank_11_50", "ios", ",".join(sorted(r["key"] for r in near)), f"{len(near)} keyword{'s' if len(near) != 1 else ''} rank {RANK_BAND[0]} to {RANK_BAND[1]}: close enough to move up",
               "A term at 11 to 50 is found by few people; putting it in the name or subtitle weighs more than the keyword field.",
               [ev("keywords at 11 to 50", "; ".join(terms), "public", max(r["fetched_at"] for r in near))], "high", "ios.metadata",
               {"keywords": [r["value"]["keyword"] for r in near[:8]], "ranks": {r["value"]["keyword"]: r["value"]["position"] for r in near[:8]}, "fields": ["subtitle", "keywords"]})]


def untranslated(conn, app: str, snap: list[dict]) -> list[dict]:
    live = {r["value"]["locale"]: r for r in snap if (r["store"], r["kind"]) == ("ios", "listing") and r["value"].get("state") == "live"}
    base = live.get("en-US")
    if not base:
        return []
    gaps = []
    for loc, r in live.items():
        v = r["value"]
        if loc.split("-")[0] == ENGLISH or loc.split("-")[0] not in OTHER_LANGUAGES:
            continue
        same = [f for f in ("name", "subtitle", "keywords") if (v.get(f) or "") == (base["value"].get(f) or "") or not (v.get(f) or "").strip()]
        if same:
            gaps.append((loc, same, r))
    if not gaps:
        return []
    return [_s(conn, "untranslated", "ios", ",".join(sorted(g[0] for g in gaps)), f"{len(gaps)} language{'s' if len(gaps) != 1 else ''} still use the English text",
               "A language with its own name, subtitle and keywords is searched in that language. English text there is not.",
               [ev(f"{loc}: fields the same as English or empty", ", ".join(same), r["source"], r["fetched_at"]) for loc, same, r in gaps[:5]], "medium", "ios.metadata",
               {"locales": [g[0] for g in gaps], "fields": ["name", "subtitle", "keywords"]})]


def pages_without_keywords(conn, app: str, snap: list[dict]) -> list[dict]:
    pages = [r for r in snap if (r["store"], r["kind"]) == ("ios", "page") and r["value"].get("visible")]
    if not pages:
        return []
    have = {f["subject"][4:] for f in conn.execute("SELECT subject FROM fact WHERE app=? AND valid_to IS NULL AND subject LIKE 'cpp:%' AND predicate LIKE 'keywords:%'", (app,))}
    have |= {stores._page_key(r["value"]["name"]) for r in pages if any((r["value"].get("keywords") or {}).values())}
    bare = [r for r in pages if stores._page_key(r["value"]["name"]) not in have]
    if not bare:
        return []
    names = [r["value"]["name"] for r in bare]
    return [_s(conn, "cpp_no_keywords", "ios", ",".join(sorted(names)), f"{len(bare)} custom product page{'s' if len(bare) != 1 else ''} with no keywords",
               "A custom page can answer a search only when keywords are linked to it. A page with none shows to ad taps only.",
               [ev("pages with no keywords", ", ".join(names[:6]), "api", max(r["fetched_at"] for r in bare))], "medium", "ios.cpp_keywords", {"pages": names[:6]})]


def unanswered_reviews(conn, app: str, snap: list[dict]) -> list[dict]:
    out = []
    for store, template in (("ios", "reviews.reply"), ("android", "reviews.reply")):
        bad = [r for r in snap if (r["store"], r["kind"]) == (store, "review") and not r["value"].get("replied") and (r["value"].get("rating") or 5) <= 3]
        if bad:
            out.append(_s(conn, "unanswered_reviews", store, ",".join(sorted(r["key"] for r in bad)), f"{len(bad)} unanswered review{'s' if len(bad) != 1 else ''} of 1 to 3 stars on {'the App Store' if store == 'ios' else 'Google Play'}",
                          "A reply shows other readers that someone listens, and can turn a rating around. You see each reply before it goes.",
                          [ev("unanswered 1 to 3 star reviews", len(bad), bad[0]["source"], max(r["fetched_at"] for r in bad))], "high" if len(bad) >= 3 else "medium", template,
                          {"store": store, "review_ids": [r["key"] for r in bad[:10]]}))
    return out


def play_listings_not_live(conn, app: str, snap: list[dict]) -> list[dict]:
    saved = stores.play_keyword_listings(app)
    todo = [x for x in saved if not x["live"]]
    if not todo:
        return []
    return [_s(conn, "play_listings_not_live", "android", ",".join(x["key"] for x in todo), f"{len(todo)} saved Play keyword listing{'s' if len(todo) != 1 else ''} not marked live",
               "Each saved listing is made and waiting. A keyword listing only brings installs once it is live in Play Console (Play's API cannot publish it).",
               [ev("saved, not marked live", ", ".join(x["key"] for x in todo[:6]), "drive", None)], "medium", "play.keyword_listing", {"listings": [x["key"] for x in todo]})]


def _weekly(conn, app: str, days: int = 126) -> list[tuple[str, float, float]]:
    """(week start, page views, conversion) per week for the default page's totals, oldest first."""
    since = (db.utcnow().date() - timedelta(days=days)).isoformat()
    by: dict[str, dict] = {}
    for r in conn.execute("SELECT day, metric, value FROM metric_daily WHERE app=? AND source='asc' AND dim='' AND metric IN ('page_views','downloads') AND day>=?", (app, since)):
        d = date.fromisoformat(r["day"])
        wk = (d - timedelta(days=d.weekday())).isoformat()
        by.setdefault(wk, {})[r["metric"]] = by.get(wk, {}).get(r["metric"], 0) + r["value"]
    return [(w, v.get("page_views", 0), v["downloads"] / v["page_views"]) for w, v in sorted(by.items()) if v.get("page_views", 0) >= MIN_VIEWS and "downloads" in v]


def conversion_drop(conn, app: str, snap: list[dict]) -> list[dict]:
    today = db.utcnow().date()
    weeks = [w for w in _weekly(conn, app) if date.fromisoformat(w[0]) + timedelta(days=7) <= today]  # whole weeks only
    if len(weeks) < 5:
        return []
    last, med = weeks[-1], statistics.median(c for _, _, c in weeks[:-1])
    if med == 0 or last[2] >= med * CONVERSION_FLOOR:
        return []
    return [_s(conn, "conversion_drop", "ios", last[0], f"Page conversion fell to {last[2] * 100:.1f}% (our median is {med * 100:.1f}%)",
               "Fewer of the people who open the page download. The words and pictures above the fold are the first thing to test.",
               [ev("page view to download, week of " + last[0], f"{last[2] * 100:.1f}%", "api", None), ev("our median over the weeks before", f"{med * 100:.1f}%", "api", None)], "high", "ios.metadata",
               {"metric": "conversion", "fields": ["subtitle", "promotional_text"], "baseline": last[2]})]


def impressions_falling(conn, app: str, snap: list[dict]) -> list[dict]:
    from cc import watch
    t = watch.impressions_trend(conn, app)
    if not t or t["ratio"] >= IMPRESSIONS_FLOOR:
        return []
    down = round((1 - t["ratio"]) * 100)
    return [_s(conn, "impressions_falling", "ios", f"{t['end'][:7]}:{down // 10}", f"App Store impressions are down {down}% on the 28 days before",
               "Search is where nearly every identified install comes from. The words in the name, subtitle and keyword field, and the pages that answer a search, decide how often we are shown.",
               [ev("impressions a day, last 7 days", f"{t['recent']:.0f}", "asc", t["end"]), ev("impressions a day, the 28 days before", f"{t['base']:.0f}", "asc", t["end"])],
               "high", "ios.metadata", {"metric": "impressions", "fields": ["subtitle", "keywords"], "baseline": round(t["recent"], 1)})]


def page_impressions_zero(conn, app: str, snap: list[dict]) -> list[dict]:
    """A custom page that drew impressions and then none: its keywords were changed or stripped. One suggestion per page, to restore what it had."""
    end = conn.execute("SELECT MAX(day) FROM metric_daily WHERE app=? AND source='asc' AND metric='store_impressions' AND dim=''", (app,)).fetchone()[0]
    if not end:
        return []
    last = date.fromisoformat(end)
    quiet_from = (last - timedelta(days=PAGE_QUIET_DAYS - 1)).isoformat()
    pages = [r for r in snap if (r["store"], r["kind"]) == ("ios", "page")]
    out = []
    for r in conn.execute("SELECT dim, SUM(CASE WHEN day<? THEN value ELSE 0 END) AS before, SUM(CASE WHEN day>=? THEN value ELSE 0 END) AS recent, "
                          "MAX(CASE WHEN value>0 THEN day END) AS last_seen, MIN(CASE WHEN value>0 THEN day END) AS first_seen FROM metric_daily "
                          "WHERE app=? AND source='asc' AND metric='store_impressions' AND dim LIKE 'page:%' GROUP BY dim", (quiet_from, quiet_from, app)):
        name = r["dim"][5:]
        if r["before"] < PAGE_BEFORE_MIN or r["recent"] > 0:
            continue
        have = next((p["value"] for p in pages if (p["value"].get("name") or "").split(" · ")[0].removeprefix("CPP-").strip() == name.split(" · ")[0].removeprefix("CPP-").strip()), None)
        kw = ((have or {}).get("keywords") or {}).get("en-US") or []
        out.append(_s(conn, "page_impressions_zero", "ios", name, f"Restore the {name} page's keywords",
                      f"The {name} page drew impressions and then none. A custom page is shown in search only through the keywords linked to it, so a changed or stripped link ends its traffic. "
                      "Read what the page was linked to when it drew most, and link those words again.",
                      [ev(f"{name}: impressions from {r['first_seen']} to {r['last_seen']}", f"{r['before']:.0f}", "asc", end),
                       ev(f"{name}: impressions in the last {PAGE_QUIET_DAYS} days", "0", "asc", end),                        ev(f"{name}: en-US keywords linked now", ", ".join(kw) or "none", "api" if have else "none", (have and stores.last_refresh(conn, app)) or None)],
                      "high", "ios.cpp_keywords", {"pages": [name], "restore": True}))
    return out


def lost_terms(conn, app: str, snap: list[dict]) -> list[dict]:
    """A money term (apps/<app>.yaml `aso.money_terms`: term and its best rank on record) that once ranked in the top 15 and now ranks below 50 or not at all."""
    money = stores.acfg(app).get("money_terms") or {}
    if not isinstance(money, dict):
        return []
    ranks = {r["value"]["keyword"]: r for r in snap if (r["store"], r["kind"]) == ("ios", "rank") and r["value"].get("country") == "us"}
    lost = []
    for term, was in money.items():
        r = ranks.get(str(term).lower())
        if r is None or was is None or int(was) > WAS_TOP:
            continue  # not read yet (the next rank read will include it), or never a top term
        pos = r["value"].get("position")
        if pos is None or pos > LOST_RANK:
            lost.append((term, int(was), pos, r))
    if not lost:
        return []
    lost.sort(key=lambda x: x[1])
    return [_s(conn, "lost_terms", "ios", ",".join(sorted(t for t, *_ in lost)), f"{len(lost)} money term{'s' if len(lost) != 1 else ''} we once ranked top {WAS_TOP} for {'are' if len(lost) != 1 else 'is'} lost",
               "These are the words people typed when they found the app. A word that left the name, subtitle or keyword field, or whose page lost its link, stops bringing impressions.",
               [ev("lost money terms (best rank on record, rank now)", "; ".join(f"{t} (#{w}, " + (f"#{p}" if p else "unranked") + ")" for t, w, p, _ in lost[:8]), "public", max(r["fetched_at"] for *_, r in lost))],
               "high", "ios.metadata", {"keywords": [t for t, *_ in lost[:8]], "fields": ["name", "subtitle", "keywords"]})]


def ai_not_named(conn, app: str, snap: list[dict]) -> list[dict]:
    a = stores.ai_answers(conn, app)
    if not a["questions"]:
        return []
    if a["asked"] == 0:
        return [_s(conn, "ai_not_asked", "both", "none", "The AI answer panel has never been asked the app questions",
                   "People ask AI assistants which app to use. We do not yet know whether any of them names Demo.", [ev("app questions asked", f"0 of {len(a['questions'])}", "agent", None)], "medium", "ai.app_visibility", {})]
    share = a["named"] / a["asked"]
    if share >= 0.5:
        return []
    at = max((x["at"] for q in a["questions"] for x in q["answers"]), default=None)
    return [_s(conn, "ai_not_named", "both", f"{a['named']}/{a['asked']}", f"AI answers name Demo for {a['named']} of {a['asked']} app questions",
               "When people ask an assistant which app to use, the answer leaves us out. The listing text and our pages are what it reads.",
               [ev("questions where the answer names Demo", f"{a['named']} of {a['asked']}", "agent", at)], "high", "ai.app_visibility", {})]


RULES = (keyword_bytes, repeated_words, ranks_11_50, untranslated, pages_without_keywords, unanswered_reviews, play_listings_not_live, conversion_drop, impressions_falling, page_impressions_zero, lost_terms, ai_not_named)
IMPACT = {"high": 0, "medium": 1, "low": 2}


def _state(conn, app: str) -> dict[str, dict]:
    return {r["id"]: dict(r) for r in conn.execute("SELECT id, status, mission_id, at FROM aso_suggestion WHERE app=?", (app,))}


def suggestions(conn, app: str) -> dict:
    """The contract's object for `GET /api/v1/stores/suggestions`: the open suggestions, most useful first, and how many were set aside."""
    snap = stores.rows(conn, app)
    found: list[dict] = []
    for rule in RULES:
        try:
            found += rule(conn, app, snap)
        except (KeyError, TypeError, ValueError):  # one rule that cannot read its data never hides the rest
            continue
    found += more(conn, app)
    state, out, hidden = _state(conn, app), [], 0
    for s in sorted(found, key=lambda s: (IMPACT[s["impact"]], s["title"])):
        st = state.get(s["id"])
        if st and st["status"] == "dismissed":
            hidden += 1
            continue
        card = None
        if st and st["status"] == "card":
            m = conn.execute("SELECT id, status FROM mission WHERE id=?", (st["mission_id"],)).fetchone()
            card = {"mission_id": m["id"], "status": m["status"]} if m else None
        out.append({**s, "status": "card" if card else "open", "card": card})
    return {"app": app, "refreshed_at": stores.last_refresh(conn, app), "suggestions": out, "dismissed": hidden}


def find(conn, app: str, suggestion_id: str) -> dict | None:
    return next((s for s in suggestions(conn, app)["suggestions"] if s["id"] == suggestion_id), None)


def dismiss(conn, app: str, suggestion_id: str) -> dict:
    conn.execute("INSERT INTO aso_suggestion(app,id,status,mission_id,at) VALUES(?,?,'dismissed',NULL,?) ON CONFLICT(app,id) DO UPDATE SET status='dismissed', at=excluded.at", (app, suggestion_id, db.iso()))
    return {"ok": True, "id": suggestion_id}


def mark_card(conn, app: str, suggestion_id: str, mission_id: str) -> None:
    conn.execute("INSERT INTO aso_suggestion(app,id,status,mission_id,at) VALUES(?,?,'card',?,?) ON CONFLICT(app,id) DO UPDATE SET status='card', mission_id=excluded.mission_id, at=excluded.at",
                 (app, suggestion_id, mission_id, db.iso()))


# ---- "Find more": the only model pass --------------------------------------------------------------------------------------

def _brief(conn, app: str) -> dict:
    v = stores.view(conn, app)
    live = next((x for x in v["ios"]["listing"] if x["state"] == "live" and x["locale"] == "en-US"), None)
    return {"app": app, "ios_listing": live and {k: f["text"] for k, f in live["fields"].items() if k in ("name", "subtitle", "keywords", "promotional_text")},
            "ranks": [{"keyword": r["keyword"], "position": r["position"]} for r in v["ios"]["ranks"]][:40], "funnel": v["ios"]["funnel"],
            "rating": v["ios"]["summary"]["rating"], "templates": list(TEMPLATES), "already_suggested": [s["title"] for s in suggestions(conn, app)["suggestions"]]}


def find_more_quote(conn, app: str) -> dict:
    from cc import llm
    res = llm.call("worker", dry_run=True, user_content=json.dumps(_brief(conn, app)), prompt_name=FIND_PROMPT, schema=Ideas, max_tokens=2500, app=app, label="aso find more", conn=conn)
    return {"max_usd": round(res.cost_usd, 2), "model": config.cfg()["models"]["worker"]}


def find_more(conn, app: str, accept_usd: float) -> dict:
    """One model call for ideas the rules cannot see. The caller must have accepted the quote (`accept_usd` at least the quote). Each idea is kept as a
    suggestion with `source: model`; it needs the same card and the same yes as any other."""
    from cc import llm
    q = find_more_quote(conn, app)
    if accept_usd + 1e-9 < q["max_usd"]:
        raise ValueError(f"This costs up to ${q['max_usd']:.2f}; accept that amount first.")
    res = llm.call("worker", user_content=json.dumps(_brief(conn, app)), prompt_name=FIND_PROMPT, schema=Ideas, max_tokens=2500, app=app, label="aso find more", conn=conn)
    kept = 0
    for i in res.parsed.ideas[:6]:
        if i.template not in TEMPLATES:
            continue
        s = _s(conn, "model", i.store if i.store in ("ios", "android", "both") else "both", i.title, i.title[:140], i.why[:400], [ev("model's reading of the page", i.why[:160], "model", db.iso())], "low", i.template, {})
        s["source"] = "model"
        stores.put(conn, app, "model", "suggestion", s["id"], s, "model")
        kept += 1
    return {"ok": True, "kept": kept, "cost_usd": round(res.cost_usd, 4)}


def more(conn, app: str) -> list[dict]:
    return [r["value"] for r in stores.rows(conn, app) if (r["store"], r["kind"]) == ("model", "suggestion")]
