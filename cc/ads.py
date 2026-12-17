"""Paid ads, staging only. A winning reel becomes a paused-ad draft (an asset, nothing outside is written); a decision card asks the
owner whether to launch them once the paid-ads gate opens. Nothing here publishes or spends: a yes records the owner's intent as a fact."""
import json
from datetime import timedelta

import yaml

from cc import config, db, reels, state, templates
from cc.missions import Card
from cc.templates import Draft, Template


def _page_for(conn, app: str, theme: str | None) -> dict | None:
    """The custom store page serving a theme, from the `cpp:<KEY>` facts; the older pages before the V08 ones, never one Apple no longer lists."""
    keys = [k for k, t in yaml.safe_load((config.ROOT / "apps" / f"{app}.pages.yaml").read_text())["theme"].items() if t == theme]
    for key in sorted(keys, key=lambda k: k.startswith("V08-")):
        state_ = db.fact_at(conn, app, f"cpp:{key}", "state")
        if state_ and state_ != "NOT_LISTED":
            return {"key": key, "name": db.fact_at(conn, app, f"cpp:{key}", "name"), "state": state_}
    return None


def stage_winners(conn, app: str) -> list[str]:
    """An `ad_draft` asset (status `staged`) for each winning reel not staged yet; returns the new asset ids. The tracking name is the reel's id:
    `utm_content` on Android, `ct=meta-<name>` on iPhone."""
    new = []
    for reel_id in reels.winners(conn, app):
        row = conn.execute("SELECT theme, title FROM asset WHERE id=?", (reel_id,)).fetchone()
        cur = conn.execute("INSERT OR IGNORE INTO asset(id,app,kind,theme,title,tags,status,created_at) VALUES(?,?,'ad_draft',?,?,?,'staged',?)",
                           (f"ad_{reel_id}", app, row["theme"], row["title"],
                            json.dumps({"source_reel": reel_id, "theme": row["theme"], "tracking_name": reel_id, "utm_content": reel_id, "ct": f"meta-{reel_id}",
                                        "store_page": _page_for(conn, app, row["theme"])}), db.iso()))
        if cur.rowcount:
            new.append(f"ad_{reel_id}")
    return new


def _staged(conn, app: str) -> list[dict]:
    return [{"id": r["id"], "title": r["title"], "theme": r["theme"], **json.loads(r["tags"])} for r in
            conn.execute("SELECT * FROM asset WHERE app=? AND kind='ad_draft' AND status='staged' ORDER BY created_at, id", (app,))]


def _gate(conn, app: str) -> dict | None:
    return next((g for g in state.gates(conn, app) if g["key"] == "paid_ads"), None)


def summary(conn, app: str) -> dict:
    """For the screens: the staged drafts, the paid-ads gate, and each Apple Ads ad group's last 7 days."""
    since = (db.utcnow() - timedelta(days=6)).strftime("%Y-%m-%d")
    names = {str(g["ad_group_id"]): g["ad_group"] for g in yaml.safe_load((config.ROOT / "apps" / f"{app}.pages.yaml").read_text())["ad_groups"]}
    groups: dict[str, dict] = {}
    for r in conn.execute("SELECT dim, metric, SUM(value) v FROM metric_daily WHERE app=? AND source='appleads' AND dim LIKE 'adgroup:%' AND day>=? GROUP BY dim, metric", (app, since)):
        gid = r["dim"].removeprefix("adgroup:")
        groups.setdefault(gid, {"ad_group_id": gid, "name": names.get(gid)})[r["metric"]] = r["v"]
    return {"staged": _staged(conn, app), "gate": _gate(conn, app), "ad_groups": sorted(groups.values(), key=lambda g: -g.get("spend", 0))}


def _stage_card(conn, app: str, d: Draft) -> Card:
    stage_winners(conn, app)
    drafts, gate = _staged(conn, app), _gate(conn, app)
    if not drafts:
        raise ValueError("no ad drafts are staged: no reel has beaten both the floor and the account's 90th percentile yet")
    opens = "open" if gate and gate["open"] else "closed, with no date yet" if not gate or gate["eta_days"] is None else f"closed, about {gate['eta_days']} days from opening"
    listing = "; ".join(f"{x['id']} ({x['theme']}, store page {(x['store_page'] or {}).get('key', 'none')}, utm_content {x['utm_content']}, ct {x['ct']})" for x in drafts)
    return Card(result=d.title, lane="decision", theme="paid_ads", why=d.why, cites=d.cites, steps=[],
                question=(f"{len(drafts)} winning reel(s) are staged as paused ad drafts: {listing}. Launching them takes you: publish each draft in Ads Manager and switch it on. "
                          f"The paid-ads gate is {opens}: {gate['have'] if gate else '?'} of {gate['need'] if gate else '?'} trial starts. "
                          "Yes records that you want them launched when the gate opens. Nothing is published or switched on."),
                on_yes={"subject": "ads:launch", "predicate": "wanted", "value": [x["id"] for x in drafts]})


def _meta_ready() -> bool:
    try:
        config.secret("META_ADS_TOKEN")
        config.secret("META_AD_ACCOUNT_ID")
        return True
    except config.MissingSecret:
        return False


def build_matrix(conn, app: str) -> dict:
    """Modular Hook x Body x CTA Meta/Facebook Ads Matrix assembled from Studio blueprints and organic winners."""
    hooks: dict[str, dict] = {}
    bodies: dict[str, dict] = {}
    ctas: dict[str, dict] = {}
    winner_ids = set(reels.winners(conn, app))

    def _collect(creative: dict, *, source_id: str, theme: str, proven: bool) -> None:
        mx = creative.get("matrix") or {}
        hid = mx.get("hook_id")
        bid = mx.get("body_id")
        cid = mx.get("cta_id")
        if hid and hid not in hooks:
            hooks[hid] = {"id": hid, "text": creative.get("hook") or hid, "archetype": creative.get("archetype") or "ugc",
                          "theme": theme, "proven": proven, "source_id": source_id}
        if bid and bid not in bodies:
            bodies[bid] = {"id": bid, "book": creative.get("book") or bid, "theme": theme, "proven": proven, "source_id": source_id}
        if cid and cid not in ctas:
            ctas[cid] = {"id": cid, "text": creative.get("cta") or cid, "proven": proven}

    for r in conn.execute("SELECT id, theme, tags FROM asset WHERE app=? AND kind='reel' ORDER BY created_at DESC LIMIT 60", (app,)):
        tags = json.loads(r["tags"] or "{}")
        if cr := tags.get("creative"):
            _collect(cr, source_id=r["id"], theme=r["theme"] or "habits", proven=r["id"] in winner_ids)
    for r in conn.execute("SELECT id, theme, card, status FROM mission WHERE app=? AND status IN ('waiting','approved','running','paused','done') ORDER BY created_at DESC LIMIT 40", (app,)):
        card = json.loads(r["card"] or "{}")
        if cr := card.get("creative"):
            _collect(cr, source_id=r["id"], theme=r["theme"] or cr.get("theme") or "habits", proven=r["status"] == "done")

    combos = []
    for h in hooks.values():
        for b in bodies.values():
            for c in ctas.values():
                theme = b["theme"] or h["theme"] or "habits"
                utm = f"{h['id']}__{b['id']}__{c['id']}"
                combos.append({
                    "ad_name": f"DEMO_UGC_{theme.upper()}_{h['id'][:18]}_{b['id'][:14]}_{c['id'][:12]}",
                    "hook_id": h["id"], "body_id": b["id"], "cta_id": c["id"],
                    "hook": h["text"], "book": b["book"], "cta": c["text"],
                    "theme": theme, "utm_content": utm, "ct": f"meta-{h['id'][:14]}-{b['id'][:10]}",
                    "store_page": _page_for(conn, app, theme),
                    "proven": bool(h["proven"] and b["proven"]),
                })
    return {
        "hooks": list(hooks.values()),
        "bodies": list(bodies.values()),
        "ctas": list(ctas.values()),
        "combinations": combos[:60],
        "total_combinations": len(hooks) * len(bodies) * len(ctas),
        "winner_count": len(winner_ids),
        "meta_ready": _meta_ready(),
        "gate": _gate(conn, app),
    }


def stage_matrix(conn, app: str, limit: int = 25) -> list[str]:
    """Stage modular Hook x Body x CTA combinations as paused ad_draft assets ready for Meta Ads Manager."""
    mx = build_matrix(conn, app)
    created = []
    for c in mx["combinations"][:limit]:
        aid = f"ad_mx_{c['hook_id'][:14]}_{c['body_id'][:12]}_{c['cta_id'][:10]}"
        cur = conn.execute(
            "INSERT OR IGNORE INTO asset(id,app,kind,theme,title,tags,status,created_at) VALUES(?,?,'ad_draft',?,?,?,'staged',?)",
            (aid, app, c["theme"], c["ad_name"], json.dumps({
                "kind": "matrix", "tracking_name": c["ad_name"], "utm_content": c["utm_content"], "ct": c["ct"],
                "hook_id": c["hook_id"], "body_id": c["body_id"], "cta_id": c["cta_id"],
                "hook": c["hook"], "cta": c["cta"], "store_page": c["store_page"],
            }), db.iso()),
        )
        if cur.rowcount:
            created.append(aid)
    return created


def _matrix_card(conn, app: str, d: Draft) -> Card:
    mx = build_matrix(conn, app)
    if mx["total_combinations"] == 0:
        raise ValueError("no modular hooks, bodies and CTAs yet: propose at least one reel in Creative Studio first")
    staged = stage_matrix(conn, app)
    gate = mx["gate"]
    opens = "open" if gate and gate["open"] else "closed"
    return Card(
        result=d.title or f"Stage Meta Ads Matrix ({mx['total_combinations']} variations)",
        lane="decision", theme="paid_ads",
        why=d.why or f"{len(mx['hooks'])} hook(s) × {len(mx['bodies'])} body proof(s) × {len(mx['ctas'])} CTA(s) = {mx['total_combinations']} tracked Meta ad variations.",
        cites=d.cites, steps=[],
        question=(f"Staged {len(staged)} new paused ad matrix draft(s) ({mx['total_combinations']} total combinations from "
                  f"{len(mx['hooks'])} hooks × {len(mx['bodies'])} bodies × {len(mx['ctas'])} CTAs), each tagged with utm_content and ct=meta-*. "
                  f"Paid ads gate is {opens}. Yes records your approval to push this matrix as paused campaigns in Meta Ads Manager once ready."),
        on_yes={"subject": "ads:matrix", "predicate": "wanted", "value": [c["ad_name"] for c in mx["combinations"][:25]]},
    )


templates.register(Template("ads.stage", "Asks the owner whether the staged paused ad drafts (winning reels) should be launched once the paid-ads gate opens.",
                            "Only recording the answer. Nothing is published, switched on or spent.", ("title",), _stage_card))
templates.register(Template("ads.matrix", "Stages modular Hook x Body x CTA Meta Ads variations as paused drafts with full attribution tags.",
                            "Only staging paused drafts and recording your decision. Nothing spends or goes live.", ("title",), _matrix_card))
