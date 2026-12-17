"""The critic that is code: ranked rules a card must pass before any model scores it. Pure, no model."""
from datetime import timedelta

from cc import config, db, llm, measure, missions
from cc.missions import Card

RULES = "core/command-center/constitution.md"
RULE_BOUND = ("core/command-center/ceo.md", "core/command-center/critic.md")  # the prompts that travel with the Constitution
EXEMPT_FROM_MEASUREMENT = ("pipeline", "system")  # system cards (retro, scout, model trial) only raise decisions
READ_ONLY = ("read", "pause", "report", "stage")  # ad steps that cannot start or raise spend (stage = staged paused)
GATE_DEADLOCK_DAYS = 60
DECISION_COOLDOWN_DAYS = 30
WATCH_METRICS = ("reels.watch_ratio", "reels.views_per_post", "youtube.view_fraction")  # their pass and stop lines must say where they came from (`basis`)


def is_decision(card: Card) -> bool:
    return card.question is not None and not card.steps


def system_prompt(name: str, *, rules: bool, dry_run: bool = False) -> str:
    """What a role is sent: the Constitution (when `rules`) and the role prompt, each loaded by name with llm.prompt_text
    (a dry run makes no network call, so it reads the files)."""
    return "\n\n".join(llm.prompt_text(n, offline=dry_run)[0] for n in ((RULES, name) if rules else (name,)))


HEALTH_NAMES = {"source:revenuecat": "RevenueCat", "source:posthog": "PostHog", "source:posthog_web": "the website's PostHog", "source:appleads": "Apple Ads",
                "source:asc": "App Store Connect", "drive": "the drive", "post_results": "post results", "reconcile": "the payer count check", "youtube": "YouTube"}


def _raises_spend(card: Card) -> bool:
    return (any(b.max_usd > 0 for b in card.buys) or any(s.publishes for s in card.steps)
            or any(s.type.rsplit(".", 1)[-1] not in READ_ONLY for s in card.steps))


def review(conn, app: str, card: Card, scoreboard: dict, known_ids: set[str]) -> list[str]:
    """Reasons to reject the card, in rank order. An empty list means it passes."""
    reasons: list[str] = []
    decision = is_decision(card)
    broken = [h["key"] for h in scoreboard.get("health", []) if not h["ok"]]
    if broken and card.lane not in ("pipeline", "outreach") and not decision:
        names = ", ".join(HEALTH_NAMES.get(k, k.removeprefix("source:")) for k in broken)
        reasons.append(f"the app's numbers are too old or a health check is failing ({names}), so only repair cards and decisions pass until that is fixed")
    if unknown := [c for c in card.cites if c not in known_ids]:
        reasons.append(f"cites unknown metrics: {', '.join(unknown)}")
    if held := missions.locked(conn, card.lock_keys):
        reasons.append(f"touches locked: {', '.join(held)}")
    paid_open = any(g["key"] == "paid_ads" and g["open"] for g in scoreboard.get("gates", []))
    if card.lane == "ads" and not paid_open and _raises_spend(card):
        reasons.append("paid acquisition is locked until the paid_ads gate opens; only read, pause or staged-paused steps are allowed")
    from cc import sources  # late: sources imports this module for system_prompt
    for b in card.buys:
        src = sources.source(b.provider)
        if src is None:
            reasons.append(f"buy {b.provider!r} is not a source in sources.yaml ({', '.join(x['id'] for x in sources.sources())})")
            continue
        if not (b.what.strip() and b.unit_price.strip() and (b.max_usd > 0 or src["kind"] == "free")):
            reasons.append(f"buy {b.provider!r} needs what, unit price and a maximum above 0")
        if not sources.has_key(src):
            reasons.append(f"buy {b.provider!r} needs {src['env']}, which is not in the env files: owner step, add that key first")
    if is_decision(card) and card.theme in ("scout", "retro") and not card.cites:
        reasons.append(f"a {card.theme} decision must cite the metrics or missions it rests on")
    if (card.publishes or any(s.publishes for s in card.steps)) and not card.checks:
        reasons.append("a card that publishes must list at least one check")
    if not decision and card.lane not in EXEMPT_FROM_MEASUREMENT:
        missing = [k for k in ("target_metric", "baseline", "min_sample", "decide_on") if getattr(card, k) is None]
        if card.success_at is None and card.kill_at is None:
            missing.append("success_at or kill_at")
        if card.target_metric in WATCH_METRICS and not (card.basis or "").strip():
            missing.append("basis (where the pass and stop lines came from)")
        if missing:
            reasons.append(f"measurement missing: {', '.join(missing)}")
        else:
            reasons += measure.admission(conn, app, card)  # R83, R84: refuse what cannot be measured
    return reasons


def gate_cards(conn, app: str, scoreboard: dict) -> list[Card]:
    """One yes/no decision card for each gate that will not open soon and has had no decision card lately."""
    since = db.iso(db.utcnow() - timedelta(days=DECISION_COOLDOWN_DAYS))
    cards = []
    for g in scoreboard.get("gates", []):
        if g["open"] or (g["eta_days"] is not None and g["eta_days"] <= GATE_DEADLOCK_DAYS):
            continue
        if conn.execute("SELECT 1 FROM mission WHERE app=? AND lane='decision' AND theme=? AND created_at>=?", (app, g["key"], since)).fetchone():
            continue
        eta = "no date in sight" if g["eta_days"] is None else f"about {g['eta_days']} days"
        cards.append(Card(
            result=f"Decide what to do about the locked gate: {g['label']}",
            lane="decision", template="decision", theme=g["key"],
            why=f"The scoreboard recorded {g['have']:g} of {g['need']:g} needed for {g['label']}. The estimate at that time was {eta}.",
            steps=[],
            question=(f"The recorded sample for {g['label']} was {g['have']:g} of {g['need']:g}. "
                      f"Should we request separate proposals for lowering the required sample "
                      f"and for setting a small, fixed measurement budget?")).from_source("Scoreboard gates", g["key"],
                          snapshot_date=db.utcnow().date().isoformat(), observed=str(g["have"]), threshold=str(g["need"]),
                          estimated_wait=eta))
    return cards
