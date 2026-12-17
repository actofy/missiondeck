"""The Learn tab of one card (`GET /api/v1/learn/{mission_id}`): what the card's lane and template know, what recent cards of the kind did, which models
they used, and for reels the rotation and the judge. Read-only: a few queries, no network, no model calls. Nothing here is made up: no data is an empty list or null."""
import json
from datetime import datetime, timedelta

from cc import config, db, market, missions, reels, tplset

REEL_TEMPLATES = ("reels.daily", "reels.pull", "studio.reel", "multiply.chapter")
PAGES_TEMPLATES = ("store_pages.review", "store_page.improve")
SHIP_TEMPLATES = ("product.fix", "product.feature", "pipeline.fix", "product.experiment", "scale.initiative", "seo.page", "aeo.page", "refresh.page", "web.sitemap")
ENDED = ("done", "declined", "killed", "rejected")
RESULTS_N, MODEL_DAYS, ROTATION_DAYS = 8, 30, 14


def _same(lane: str, template: str | None) -> tuple[str, tuple]:
    """SQL (over `mission m`) for cards of the same template, or of the same lane when there is no template."""
    if template:
        return "json_extract(m.card,'$.template')=?", (template,)
    return "m.lane=? AND json_extract(m.card,'$.template') IS NULL", (lane,)


def _is_reel(lane: str, template: str | None) -> bool:
    return template in REEL_TEMPLATES or (template is None and lane == "reels")


def _rules(conn, m, card: dict, template: str | None, reel: bool) -> list[dict]:
    out: list[dict] = []
    kind = "reels" if reel else "pages" if template in PAGES_TEMPLATES or (template is None and m["lane"] == "store") else None
    if kind:
        for r in conn.execute("SELECT n, text, applies_to, updated_at, created_at FROM rule WHERE app=? AND active=1 AND applies_to=? ORDER BY n", (m["app"], kind)):
            out.append({"text": r["text"], "source": f"your rulebook, rule {r['n']}", "at": r["updated_at"] or r["created_at"], "kind": "rule"})
    same, args = _same(m["lane"], template)
    seen = set()
    for r in conn.execute(f"SELECT json_extract(m.card,'$.on_yes') AS f FROM mission m WHERE m.app=? AND json_extract(m.card,'$.on_yes') IS NOT NULL AND {same}", (m["app"], *args)):
        try:
            f = json.loads(r["f"])
            key = (f["subject"], f["predicate"])
        except (TypeError, ValueError, KeyError):
            continue
        row = conn.execute("SELECT value, valid_from FROM fact WHERE app=? AND subject=? AND predicate=? AND valid_to IS NULL", (m["app"], *key)).fetchone()
        if row and key not in seen:
            seen.add(key)
            out.append({"text": f"{key[0]} {key[1]} is {row['value']}.", "source": "your yes on a card of this kind", "at": row["valid_from"], "kind": "fact"})
    if reel:
        for r in conn.execute("SELECT subject, predicate, value, source, valid_from FROM fact WHERE app=? AND subject LIKE 'benchmark:%' AND valid_to IS NULL ORDER BY subject, predicate", (m["app"],)):
            band = r["predicate"].replace("max_s:", "reels up to ") + (" s" if r["predicate"].startswith("max_s:") else "")
            out.append({"text": f"Outside standard for {r['subject'][10:].replace('_', ' ')}, {band}: {r['value']}.", "source": (r["source"] or "benchmark").split(":")[0][:80],
                        "at": r["valid_from"], "kind": "fact"})
    if template and tplset.profile(template)["steps"] and tplset.locked(conn, template):
        out.append({"text": "You see the first run of a new kind of card before anything goes live.", "source": "core/rules/command-center.md (show me first)", "at": None, "kind": "owner"})
    if template in SHIP_TEMPLATES or (template is None and m["lane"] in ("product", "web", "seo")):
        out.append({"text": "Merging a PR and releasing a build are always yours.", "source": "core/rules/release.md", "at": None, "kind": "owner"})
    if template in PAGES_TEMPLATES or (template is None and m["lane"] == "store"):
        out.append({"text": "No price in store art.", "source": "core/rules/store-media-no-price.md", "at": None, "kind": "owner"})
        out.append({"text": "Submitting to a store is always yours.", "source": "core/rules/release.md", "at": None, "kind": "owner"})
    if reel:
        ends = [r[0] for r in conn.execute("SELECT json_extract(tags,'$.text') FROM asset WHERE app=? AND kind='part' AND status='stored' AND json_extract(tags,'$.part')='ending' ORDER BY id", (m["app"],)) if r[0]]
        if ends:
            out.append({"text": "Stored endings post without asking: " + "; ".join(f"“{e}”" for e in ends) + ".", "source": "stored endings (cc/parts.py)", "at": None, "kind": "owner"})
        gap = config.cfg()["limits"]["same_book_gap_days"]
        out.append({"text": f"The same book posts at most once in {gap} days on a channel.", "source": "posting limits (cc/checks.py)", "at": None, "kind": "owner"})
    return out


def _results(conn, m, template: str | None) -> list[dict]:
    same, args = _same(m["lane"], template)
    out = []
    for r in conn.execute(f"SELECT m.id, m.title, m.status, m.verdict, m.result, m.decline_reason, m.updated_at, "
                          f"(SELECT COALESCE(SUM(usd),0) FROM spend s WHERE s.mission_id=m.id) AS usd FROM mission m "
                          f"WHERE m.app=? AND m.id<>? AND m.status IN ({','.join('?' * len(ENDED))}) AND {same} ORDER BY m.updated_at DESC LIMIT ?",
                          (m["app"], m["id"], *ENDED, *args, RESULTS_N)):
        try:
            res = json.loads(r["result"] or "{}")
        except ValueError:
            res = {}
        res = res if isinstance(res, dict) else {}
        summary = res.get("summary") or r["decline_reason"] or missions._result_line(r["status"], res, r["verdict"])
        out.append({"mission_id": r["id"], "title": r["title"], "verdict": r["verdict"] or r["status"], "summary": str(summary), "at": r["updated_at"], "spent_usd": round(r["usd"], 4)})
    return out


def _models(conn, m, template: str | None) -> list[dict]:
    same, args = _same(m["lane"], template)
    since = db.iso(db.utcnow() - timedelta(days=MODEL_DAYS))
    rows = conn.execute(f"SELECT COALESCE(json_extract(s.detail,'$.model'), s.provider) AS model, COALESCE(json_extract(s.detail,'$.role'), s.label, '') AS role, COUNT(*) AS calls, "
                        f"SUM(s.usd) AS usd, MAX(s.at) AS last_at FROM spend s JOIN mission m ON m.id=s.mission_id WHERE m.app=? AND s.at>=? AND {same} "
                        f"GROUP BY model, role ORDER BY usd DESC, last_at DESC", (m["app"], since, *args)).fetchall()
    return [{"model": r["model"], "role": r["role"], "calls": r["calls"], "spent_usd": round(r["usd"] or 0, 4), "last_at": r["last_at"]} for r in rows]


def _rotation(conn, app: str) -> dict:
    now = db.utcnow()
    gap = config.cfg()["limits"]["same_book_gap_days"]
    since = db.iso(now - timedelta(days=ROTATION_DAYS))
    books = []
    for r in conn.execute("SELECT book, MAX(posted_at) AS last FROM post_result WHERE app=? AND book IS NOT NULL AND posted_at IS NOT NULL GROUP BY book ORDER BY last DESC", (app,)):
        last = datetime.fromisoformat(r["last"].replace("Z", "+00:00"))
        rests = last + timedelta(days=gap)
        books.append({"book": r["book"], "last_post_at": r["last"], "days_since": max(0, (now - last).days), "rests_until": db.iso(rests) if rests > now else None})
    openings = [{"type": r["hook_type"], "uses_14d": r["n"]} for r in conn.execute(
        "SELECT hook_type, COUNT(*) AS n FROM post_result WHERE app=? AND hook_type IS NOT NULL AND COALESCE(posted_at, scheduled_at)>=? GROUP BY hook_type ORDER BY n DESC, hook_type", (app, since))]
    endings = [{"text": r["t"], "uses_14d": r["n"]} for r in conn.execute(
        "SELECT COALESCE(json_extract(a.tags,'$.spec.ending_text'), json_extract(a.tags,'$.ending_text')) AS t, COUNT(*) AS n FROM post_result r JOIN asset a ON a.id=r.asset_id "
        "WHERE r.app=? AND COALESCE(r.posted_at, r.scheduled_at)>=? AND t IS NOT NULL AND t<>'' GROUP BY t ORDER BY n DESC, t", (app, since))]
    return {"books": books, "openings": openings, "endings": endings}


def _judge(conn, app: str) -> dict | None:
    from cc import api, judge
    if not market.configured(app):
        return None
    st = judge.status(conn, app)
    e = st["exam"]
    if not e:
        return None
    pct = lambda x: round(x * 100)  # noqa: E731
    return {"state": st["state"], "correct_pct": pct(e["correct"]), "needed_pct": pct(e["pass_at"]), "steady_pct": pct(e["consistent"]), "pairs": e["pairs"], "note": api._judge_stat(e)}


def _hours(h: float) -> str:
    return f"{h / 24:g} d" if h >= 168 and h % 24 == 0 else f"{h:g} h"


def _cadence(card: dict, reel: bool, template: str | None) -> list[str]:
    reads: list[str] = []
    if reel:
        reads = [f"Read at {_hours(h)}" for h in reels.STAGES]
    else:
        ends = [s for s in card.get("steps") or [] if (s.get("input") or {}).get("when") == "end"]
        pick = [s for s in ends if not s["type"].endswith(".result")] or ends
        for s in pick:
            h = f"Read after {_hours((s.get('input') or {}).get('after_hours', missions.LATER_HOURS))}"
            if h not in reads:
                reads.append(h)
    return ["Your yes", "Run", "Deliver", *reads, "Verdict", "Memory"]


def view(conn, mission_id: str) -> dict | None:
    m = conn.execute("SELECT id, app, lane, card FROM mission WHERE id=?", (mission_id,)).fetchone()
    if m is None:
        return None
    card = json.loads(m["card"] or "{}")
    template = card.get("template")
    reel = _is_reel(m["lane"], template)
    return {"mission_id": m["id"], "lane": m["lane"], "template": template, "rules": _rules(conn, m, card, template, reel), "results": _results(conn, m, template),
            "models": _models(conn, m, template), "rotation": _rotation(conn, m["app"]) if reel else None, "judge": _judge(conn, m["app"]) if reel else None,
            "cadence": _cadence(card, reel, template)}
