"""The request bodies of the write routes in cc/web.py. Validation lives here; the engine function behind each route does the rest."""
from decimal import Decimal
from typing import Annotated, Literal

from cc import coding_findings, mix
from pydantic import BaseModel, Field, StrictBool, StringConstraints


class Decision(BaseModel):
    action: str
    sig: str
    reason: str | None = None


class DecisionRoute(BaseModel):
    app: str
    template_id: str = Field(max_length=48)
    source_signature: str = Field(pattern="^[a-f0-9]{64}$")
    plan_signature: str = Field(pattern="^[a-f0-9]{64}$")
    include_repair: StrictBool = False


class ReviewEvidence(BaseModel):
    app: str
    summary: str = Field(min_length=1, max_length=1500)
    reference: str = Field(min_length=1, max_length=500)


class PlanChange(BaseModel):
    run: dict


class TemplateChange(BaseModel):
    settings: dict
    note: str = Field("", max_length=300)


class CodingAttempt(BaseModel):
    app: str = Field(min_length=1, max_length=40)
    job_id: str = Field(min_length=1, max_length=80)
    recorded_at: str = Field(min_length=1, max_length=64)


class FindingReport(CodingAttempt):
    report: str = Field(min_length=1, max_length=coding_findings.REPORT_LIMIT)


class FindingRetry(CodingAttempt):
    evidence: str = Field(min_length=1, max_length=1000)


class Pin(BaseModel):
    app: str
    on: StrictBool = True


class Reason(BaseModel):
    reason: str = "stopped by the owner"


PART_IDS = r"part_[0-9a-f]{10}"


BOOK_SLUG = r"^\d{3}-[a-z0-9-]{1,80}$"


CHANNEL = r"[a-z0-9_]{1,20}"


class Mix(BaseModel):
    app: str
    book: str = Field(pattern=BOOK_SLUG)
    chapter: int = Field(ge=1, le=99)
    openings: list[Annotated[str, StringConstraints(pattern=f"^{PART_IDS}$")]] = Field(min_length=1, max_length=mix.MAX_PICKS)
    endings: list[Annotated[str, StringConstraints(pattern=f"^{PART_IDS}$")]] = Field(min_length=1, max_length=mix.MAX_PICKS)
    format: str = Field(pattern="^[a-z_]{1,20}$")
    channels: list[Annotated[str, StringConstraints(pattern=f"^{CHANNEL}$")]] | None = Field(None, max_length=6)


class Command(BaseModel):
    app: str
    text: str


class StudioPropose(BaseModel):
    app: str
    channels: list[str] = ["instagram"]
    engine: str = "hybrid_local"
    archetype: str = "auto"
    count: int = 2
    focus: str = ""
    confirm: bool = False


class ProductQuickFix(BaseModel):
    app: str
    signal_id: str | None = None
    title: str = ""
    kind: str = "product_fix"
    repo: str = "app"
    why: str = ""
    verify_metric: str = "install_to_trial"


class MarketDecide(BaseModel):
    app: str
    action: str


class MarketRun(BaseModel):
    app: str


class AppOnly(BaseModel):
    app: str


class KeySave(BaseModel):
    """A key the owner types on the Whiteboard. The value is written to the app's key file and never sent back."""
    value: str = Field(min_length=8, max_length=600)


class ScheduleChange(BaseModel):
    app: str
    enabled: StrictBool | None = None
    every: dict | None = None
    reset: StrictBool = False


class RaiseLimit(BaseModel, extra="forbid"):
    to_usd: Decimal = Field(gt=0, le=20, decimal_places=2, max_digits=6, allow_inf_nan=False)


class ProviderBudget(BaseModel, extra="forbid"):
    cap_usd: Decimal = Field(ge=0, decimal_places=2, max_digits=14, allow_inf_nan=False)


class PrefsChange(BaseModel):
    app: str
    values: dict | list | None = None
    reset: StrictBool = False


class MarketWrite(BaseModel):
    app: str
    book: str


class SearchRun(BaseModel):
    app: str


class SearchCard(BaseModel):
    app: str
    kind: str


class StoresRun(BaseModel):
    app: str


class StoresFetch(BaseModel):
    app: str
    topic: str = Field(max_length=40)
    accept_usd: float = Field(default=0, ge=0, le=100)   # the quote the owner saw; below the quote nothing runs


class StoresMore(BaseModel):
    app: str
    accept_usd: float = Field(default=0, ge=0, le=100)


class CppRefresh(BaseModel, extra="forbid"):
    """Registered-source refresh. The body cannot name a path or a source."""
    app: str


class CppPublish(BaseModel, extra="forbid"):
    """Publish: the plan's fingerprint as the owner saw it. A card is made only for that plan."""
    app: str
    fingerprint: str = Field(pattern=r"^[a-f0-9]{16}$")


class CppReview(BaseModel, extra="forbid"):
    app: str
    version_id: str = Field(pattern=r"^v[1-9][0-9]?-r[1-9][0-9]*-[a-f0-9]{10}$")
    family: str = Field(pattern=r"^(main|stoic|habits|mind|money|business|visual|breaks)$")
    status: str = Field(pattern=r"^(unreviewed|changes-requested|design-approved)$")
    notes: str = Field(max_length=10000)
    revision: int = Field(ge=0, le=1_000_000)


class CppCurrent(BaseModel, extra="forbid"):
    app: str
    family: str = Field(pattern=r"^(main|stoic|habits|mind|money|business|visual|breaks)$")
    version_id: str | None = Field(default=None, pattern=r"^v[1-9][0-9]?-r[1-9][0-9]*-[a-f0-9]{10}$")
    revision: int = Field(ge=0, le=1_000_000)


class SearchMention(BaseModel):
    app: str
    domain: str = Field(max_length=80)


class EditingComment(BaseModel):
    app: str
    asset_id: str | None = None
    post_id: str | None = None
    at_s: float = Field(ge=0, le=3600)
    text: str = Field(max_length=1000)


class EditingRule(BaseModel):
    app: str
    active: bool | None = None
    text: str | None = Field(None, max_length=300)


class MarketMake(BaseModel):
    """One new reel from a place on the Market screen (cc/market_make.py): a gap cell ("hook:format"), a pattern id or a market reel id."""
    app: str
    kind: Literal["gap", "pattern", "reel"]
    ref: str = Field(pattern=r"^[A-Za-z0-9_:.-]{1,80}$")
    channels: list[str] | None = Field(default=None, max_length=6)
    post_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    preview: bool = False  # true: what the card would do and cost, nothing stored


class EditingGap(BaseModel):
    app: str
    hook_type: str = Field(pattern="^[a-z_]{1,20}$")
    format: str = Field(pattern="^[a-z_]{1,20}$")


class MarkShipped(BaseModel):
    app: str | None = None
    version: str = Field("", max_length=160)
    pr_url: str = Field("", max_length=500)
    checks: str = Field("", max_length=1500)


class ProductionAcceptance(BaseModel):
    app: str
    version: str = Field(min_length=1, max_length=160)
    passed: StrictBool
    summary: str = Field(min_length=12, max_length=1500)
    reference: str = Field(min_length=1, max_length=500)


class AppScaffold(BaseModel):
    slug: str
    name: str
    kind: str = "store"  # store (iOS and Google) or outreach. The old body, with no kind, is a store app.
    posthog_project: str = ""
    app_store_id: str = ""
    repo_path: str = ""
    linear_project: str = ""


class OutreachBrief(BaseModel):
    app: str
    offer: str
    who: str
    ask: str


class OutreachPlaybook(BaseModel):
    app: str
    hour: int = Field(ge=0, le=23)
    max_people: int = Field(ge=1, le=40)
    steps: list[dict]


class OutreachOutcome(BaseModel):
    app: str
    outcome: str


class TemplateSwitch(BaseModel):
    """Move a reel card to another template of its family: a template id or `recipe:<id>`."""
    app: str = Field(min_length=1, max_length=40)
    to: str = Field(min_length=3, max_length=80, pattern=r"^[a-z0-9_.:-]+$")


class BriefChange(BaseModel):
    """Change fields of a reel card's brief (cc/pipelines.py ReelBrief checks each one)."""
    app: str = Field(min_length=1, max_length=40)
    brief: dict


class RecipeSave(BaseModel):
    """A flow built from units (a reel template or a part): cc/flows.py FlowSpec checks its name, note, kind and steps."""
    app: str = Field(min_length=1, max_length=40)
    recipe: dict


class RecipeArchive(BaseModel):
    app: str = Field(min_length=1, max_length=40)
    archived: bool = True


class BlockSave(BaseModel):
    """A block: one unit's settings under a name. cc/blocks.py BlockSpec checks it, and the unit checks the settings."""
    app: str = Field(min_length=1, max_length=40)
    block: dict


class BlockUpgrade(BaseModel):
    app: str = Field(min_length=1, max_length=40)


class BlockDraft(BaseModel):
    """The owner's words for a block they need; a model proposes it and code checks it. Nothing is saved."""
    app: str = Field(min_length=1, max_length=40)
    ask: str = Field(min_length=10, max_length=600)


class UnitAsk(BaseModel):
    """A unit no existing unit covers, as the drafter described it: it becomes an engineering card the owner approves."""
    app: str = Field(min_length=1, max_length=40)
    missing: dict


class UnitName(BaseModel):
    app: str = Field(min_length=1, max_length=40)
    name: str = Field("", max_length=60)
    note: str = Field("", max_length=300)


class UnitTry(BaseModel):
    """One unit run on its own: rehearse (free stand-ins), dry (the request it would send) or live (paid, up to `accept_usd`)."""
    app: str = Field(min_length=1, max_length=40)
    params: dict = Field(default_factory=dict)
    model: dict | None = None
    candidates: int = Field(1, ge=1, le=4)
    judge: dict | None = None
    inputs: dict | None = None
    brief: dict | None = None
    mode: Literal["rehearse", "dry", "live"] = "rehearse"
    accept_usd: float = Field(0.0, ge=0.0, le=5.0)


class FlowRun(BaseModel):
    """A flow checked (or rehearsed for $0) without saving: the flow itself, a saved one by id, or the built-in template made of units."""
    app: str = Field(min_length=1, max_length=40)
    flow: dict | None = None
    recipe: str | None = Field(None, max_length=60)
    builtin: Literal["reels.still"] | None = None
    brief: dict | None = None


class FlowTest(FlowRun):
    """A test of a whole flow (cc/flows.py): on stand-ins for $0, or live for the capabilities named in `live`, inside `accept_usd`."""
    mode: Literal["rehearse", "live"] = "rehearse"
    live: list[Literal["text", "vision", "image", "speech"]] | None = Field(None, max_length=4)
    accept_usd: float = Field(0.0, ge=0.0, le=5.0)


class PromptSave(BaseModel):
    app: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=1, max_length=60_000)
    note: str = Field("", max_length=300)


class WorkspaceSave(BaseModel):
    """One of a workspace's documents, saved as a new version (cc/workspaces.py checks it)."""
    body: dict
    note: str = Field(default="", max_length=200)
    base: int | None = Field(default=None, ge=0)  # the version the editor started from; a save over a newer one is refused


class WorkspaceRevert(BaseModel):
    version: int = Field(ge=1)


class WorkspaceImport(BaseModel):
    app: str | None = Field(default=None, max_length=40)
