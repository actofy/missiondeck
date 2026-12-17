"""Versioned task intake and the common brief read by queue cards and template handlers."""
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TITLE_LIMIT = 80
DESCRIPTION_LIMIT = 280
WRITING_GUIDE = {"title": "Lead with the action and its subject. Aim for 80 characters or fewer.",
                 "why": "In one or two sentences, explain what prompted the work and why it matters. Aim for 280 characters.",
                 "cites": "Include the evidence identifiers that support the request."}


def summary(text: str, limit: int) -> str:
    line = " ".join(text.split())
    if len(line) <= limit:
        return line
    head = line[:limit - 1]
    if line[limit - 1] != " " and " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip() + "…"


class Intake(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    area: str | None = None
    reference: str | None = None
    request: str
    facts: dict[str, str] = Field(default_factory=dict)
    title: str | None = Field(default=None, min_length=1, max_length=TITLE_LIMIT, exclude_if=lambda x: x is None)
    description: str | None = Field(default=None, min_length=1, max_length=DESCRIPTION_LIMIT, exclude_if=lambda x: x is None)


def saved_heading(title, card):
    """Older rows shortened the display title. Restore it only from text actually retained on this card."""
    ctx = next(((s.get("input") or {}).get("context") or {} for s in card.get("steps",[]) if s.get("type") == "decision.collect"), {})
    question = ctx.get("question") or card.get("question")
    full = next((s for s in (ctx.get("requested_result"), card.get("result"), question)
                 if isinstance(s,str) and title and len(s)>len(title) and s.startswith(title)), title)
    return full, question if isinstance(question,str) else None


def for_card(card: dict, title: str = "") -> dict:
    """Read only saved inputs. Older signed cards get the same view without writing anything back."""
    intake = card.get("intake") or {}
    request = intake.get("request") or saved_heading(title, card)[0] or card.get("result") or card.get("question") or ""
    why = card.get("why") or ""
    completion = card.get("completion") or {}
    return {
        "version": 1, "title": intake.get("title") or summary(request, TITLE_LIMIT),
        "description": intake.get("description") or summary(why, DESCRIPTION_LIMIT), "rationale": why,
        "source": {"area": intake.get("area"), "reference": intake.get("reference"), "facts": intake.get("facts") or {}},
        "request": request, "outcome": card.get("result"), "question": card.get("question"),
        "evidence": card.get("cites") or [],
        "template": card.get("template"), "template_version": card.get("template_version"),
        "steps": [s["type"] for s in card.get("steps") or []],
        "limits": {"days": card.get("days", 1), "purchase_usd": sum(b.get("max_usd", 0) for b in card.get("buys") or []),
                   "model_usd": (card.get("run") or {}).get("claude_max_usd"), "publishes": card.get("publishes") or []},
        "acceptance": list(dict.fromkeys([*(card.get("checks") or []), *(r["label"] for r in completion.get("checks", []))])),
    }


def for_display(conn, mission, card, heading):
    """Reviewed annotations belong to one signed revision. Workers always read the original plan via stored()."""
    row = conn.execute("SELECT intake FROM mission_display WHERE mission_id=? AND app=? AND card_sig=?",
                       (mission["id"], mission["app"], mission.get("card_sig"))).fetchone()
    intake = json.loads(row["intake"]) if row else (card.get("intake") or {})
    brief = for_card({**card, "intake": intake}, heading)
    brief["template"] = card.get("template") or mission.get("template")
    brief["template_inferred"] = bool(mission.get("template_inferred") and not card.get("template"))
    if row and (result := card.get("result")):
        # A routed legacy task sometimes used a clipped copy of the original decision as its result.
        context = next((s["input"].get("context", {}) for s in card.get("steps", []) if s["type"] == "decision.collect"), {})
        original = context.get("requested_result") or ""
        if original.startswith(result):
            brief["outcome"] = original
    return brief, intake.get("title") or heading


def stored(conn, app, mission_id):
    row = conn.execute("SELECT title, card FROM mission WHERE id=? AND app=?", (mission_id, app)).fetchone()
    if not row or not row["card"]:
        return None
    card = json.loads(row["card"])
    if not isinstance(card,dict):
        return None
    return {**for_card(card, row["title"]), "app": app, "mission_id": mission_id, "plan": card}


def writer_context(brief):
    """Supply the authored task and evidence. Do not forward raw handler arguments or runtime settings to models."""
    return {k: brief[k] for k in ("request", "outcome", "rationale", "source", "evidence", "acceptance")} if brief else None
