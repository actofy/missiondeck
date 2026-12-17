"""Restart posting: one reels card, 7 days, every channel, made through the existing `reels.daily` template when the owner presses the button on Today.

Pressing it with no accepted price only returns the quote (what the card is, why it could not be made, and the critic's worst-case cost, read from the
prompt files; no model is called). Pressing it again with that price accepted makes the card exactly as `cc.mix.settle` does for any card he asks for:
the queue's room, the Constitution's review, the critic's score kept on it (it waits for his yes whatever the score). Nothing runs and nothing posts
until he says yes on the card."""
from cc import brain, constitution, mix, reels, state
from cc.missions import Room
from cc.templates import Draft, build_card

DAYS = 7
TITLE = "Restart posting: one reels card, 7 days, 4 platforms"
WHY = ("Nothing has posted since the middle of November. One card, one yes: one reel a day on every platform for 7 days, from the finished books, "
       "so the accounts post steadily again while the planner is off.")


def _card(conn, app: str):
    cfg = reels.rcfg(app)
    draft = Draft(template="reels.daily", title=TITLE, why=WHY, channels=list(cfg["channels"]), per_day=1, days=DAYS).from_source("Today", request=TITLE)
    return build_card(conn, app, draft)


def quote(conn, app: str) -> dict:
    """What pressing the button would make, and what it costs at most. Writes nothing. `blocked` is the plain reason it cannot be made now, or None."""
    try:
        card = _card(conn, app)
    except (ValueError, KeyError, OSError) as e:
        return {"app": app, "title": TITLE, "blocked": f"The card cannot be built: {e}", "max_usd": None, "channels": [], "days": DAYS}
    blocked = Room(conn, app).why_not(card)
    blocked = f"No free slot: {blocked}. Answer one of those first." if blocked else None
    if not blocked and (reasons := constitution.review(conn, app, card, state.scoreboard(conn, app), state.metric_ids(conn, app))):
        blocked = "The review turns it down: " + "; ".join(reasons)
    cost = brain._ask("critic", brain.CRITIC, {"snapshot": brain.snapshot(conn, app), "cards": [card.model_dump()]}, brain.Verdicts, conn, app=app, dry_run=True, rules=True).cost_usd
    return {"app": app, "title": TITLE, "blocked": blocked, "max_usd": round(cost, 2), "days": card.days, "per_day": card.publishes[0].count,
            "channels": [p.channel for p in card.publishes],
            "what": f"{card.result}. It waits for your yes in the Queue. Writing, rendering and booking the reels costs more later, and only after that yes.",
            "cost_note": "The price is the critic's call that scores the card. Making the card is your click; nothing is made until you accept it."}


def make(conn, app: str, accept_usd: float = 0, client=None) -> dict:
    """Without the accepted price: the quote only. With it: the card, waiting for his yes. Raises ValueError in plain words."""
    q = quote(conn, app)
    if q["blocked"]:
        raise ValueError(q["blocked"])
    if accept_usd + 1e-9 < q["max_usd"]:
        return {"ok": True, "quoted": True, **q}
    card = _card(conn, app)
    mid = mix.settle(conn, app, card, client)
    return {"ok": True, "quoted": False, "id": mid, "status": "waiting", "critic": brain.owner_critic(conn, mid), **{k: q[k] for k in ("title", "channels", "days")}}
