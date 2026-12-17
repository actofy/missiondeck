"""Mission templates: the CEO model picks a template and fills a flat Draft; code builds the card, so a model never
invents job steps. Other modules add their own with register()."""
from dataclasses import dataclass
from typing import Callable

from pydantic import BaseModel, ConfigDict

from cc import card_brief, tplset
from cc.missions import Buy, Card, Step


class Draft(BaseModel):
    """What the CEO returns per proposal: flat and strict, no free-form dicts."""
    model_config = ConfigDict(extra="forbid")
    intake: card_brief.Intake | None = None
    template: str
    title: str
    why: str
    cites: list[str] = []
    theme: str | None = None
    books: list[str] = []
    formats: list[str] = []
    channels: list[str] = []
    per_day: int = 0
    days: int = 1
    page_key: str | None = None
    keywords: list[str] = []
    buys: list[Buy] = []
    target_metric: str | None = None
    baseline: float | None = None
    min_sample: int | None = None
    success_at: float | None = None
    kill_at: float | None = None
    decide_on: str | None = None
    question: str | None = None
    post_id: str | None = None
    hook_type: str | None = None  # a reels card that asks the writer for one hook type (cc/editing.py gap cards)
    params: dict = {}  # a store card's own settings (cc/aso_lane.py): the suggestion's store, languages, fields, keywords and review ids; a model never sets it, DraftOut has no such field
    plan: list[dict] = []  # a fixed list of videos (cc/mix.py builds it; a model never sets it, DraftOut has no such field)

    def from_source(self, area: str, reference: str | None = None, **facts: str):
        return self.model_copy(update={"intake": card_brief.Intake(area=area, reference=reference, request=self.title, facts=facts)})


class BuyOut(BaseModel):
    """A purchase as the model states it: plain required fields."""
    model_config = ConfigDict(extra="forbid")
    provider: str
    what: str
    why: str
    unit_price: str
    max_usd: float


class DraftOut(BaseModel):
    """What the model returns per proposal: lean and flat (every field required, no unions, one level of nesting) so the API
    accepts the schema. "" and 0 mean "none". No measurement fields: the templates fill target, baseline, sample,
    thresholds and decide-on date from the app's own history, so a model never sets its own pass mark."""
    model_config = ConfigDict(extra="forbid")
    template: str
    title: str
    why: str
    cites: list[str]
    theme: str
    books: list[str]
    formats: list[str]
    channels: list[str]
    per_day: int
    days: int
    page_key: str
    keywords: list[str]
    buys: list[BuyOut]
    question: str

    def to_draft(self) -> Draft:
        return Draft(template=self.template, title=self.title, why=self.why, cites=self.cites, theme=self.theme or None,
                     books=self.books, formats=self.formats, channels=self.channels, per_day=max(self.per_day, 0),
                     days=self.days if self.days >= 1 else 1, page_key=self.page_key or None, keywords=self.keywords,
                     buys=[Buy(provider=b.provider, what=b.what, why=b.why, unit_price=b.unit_price, max_usd=max(b.max_usd, 0)) for b in self.buys],
                     question=self.question or None)


@dataclass(frozen=True)
class Template:
    id: str
    what: str                 # what it does, in a line the CEO can read
    covers: str               # what the owner's yes covers
    params_used: tuple[str, ...]
    build: Callable[..., Card]  # build(conn, app, draft) -> Card; raises ValueError with a plain reason


TEMPLATES: dict[str, Template] = {}


def register(template: Template) -> None:
    TEMPLATES[template.id] = template


def catalog() -> list[dict]:
    return [{"id": t.id, "what": t.what, "draft_fields": ["template", "title", "why", "cites", *t.params_used], "a_yes_covers": t.covers}
            for t in TEMPLATES.values()]


def build_card(conn, app: str, draft: Draft) -> Card:
    """The card for a draft, or ValueError saying why it cannot be one."""
    t = TEMPLATES.get(draft.template)
    if t is None:
        raise ValueError(f"unknown template {draft.template!r}; choose one of {', '.join(TEMPLATES)}")
    card = t.build(conn, app, draft).model_copy(update={"template": t.id})
    # Retain the proposal even when the template produces a different deliverable.
    if draft.intake:
        card = card.model_copy(update={"intake": draft.intake})
    elif draft.title.strip():
        card = card.model_copy(update={"intake": card.intake.model_copy(update={"request": draft.title})})
    return stamp_card(conn, card)


def stamp_card(conn, card: Card) -> Card:
    """Freeze the same validated template settings for planner and direct Product proposals."""
    if card.steps:  # stamp the card with the template's settings as they are now: the owner's yes covers them, and the card keeps this version
        version, run = tplset.current(conn, card.template)
        card = card.model_copy(update={"template_version": version, "run": run, "show_me_first": run["show_me_first"]})
        if tplset.agent_capable(card.template):  # the agent step goes right after the handoff step when the template says the agent writes the code
            card = card.model_copy(update={"steps": [Step.model_validate(x) for x in tplset.with_agent_steps([x.model_dump() for x in card.steps], bool(run["agent"]))]})
    return card


def _decision(conn, app: str, d: Draft) -> Card:
    if not (d.question or "").strip():
        raise ValueError("a decision needs a question")
    return Card(result=d.title, lane="decision", theme=d.theme, why=d.why, cites=d.cites, steps=[], question=d.question)


register(Template("decision", "Review a question and choose the workflow that will carry out the request.",
                  "An implementation approval starts the selected plan. An answer-only decision records the answer.",
                  ("theme", "question"), _decision))
