"""One home for pause reasons and job hold texts. Imports nothing from `cc`.
A card's `pause_reason` (and a paused job's `error`) is a plain string: a prefix that says what the owner is looking at, then an argument.
Every literal is copied exactly from the code that produces it today; `make` builds one and `split` reads one back."""
import re

PREVIEW = "preview"                              # exact: the card waits at its first look
STOP = "stop switch is on"                       # exact: authorize's answer while the stop switch is on
ASK = "ask: "                                    # + step type: the card asks before that step (same value as tplset.ASK)
HANDOFF = "needs a Claude session: "             # + path of the brief. Producers emit the trailing space; readers used to strip it
REVIEW = "review: "                              # + pull request URL
LOOK = "look: "                                  # + what to look at
NO_CHANGE = "look: no repository changes. "      # + the agent's explanation (a LOOK variant)
LEGACY_NO_CHANGE = "look: the agent made no change"  # older no-change text; may be followed by ". It said: <excerpt>"
LOOK_STOPPED = "look: stopped mid-step; check before retrying"  # a step cut off by a restart or stop; jobs.py may add " (<type> <why>)"
LOOK_OUTSIDE = "look: an outside write ("          # + key + ") started at <time> and no receipt came back; check before repeating it": jobs.external_write's HoldJob
AGENT_LOOPS = ("The registered repository or check command changed", "the repo folder for this card was not found", "the agent never changes Command Center itself",
               "the agent runs on a Claude model")  # agent.py's Look texts that come back the same on every try: only a new version of the card helps
EVIDENCE = "review evidence: "                   # + what the owner must record
CLAUDE_LIMIT = "Claude limit: "                  # + which limit
STALLED = "stalled: "                            # + step and why
BILLING_ENDED = "billing follow-up did not confirm delivery: "  # + what to do next; billing_review's follow-up ended without confirming delivery

PR_CLOSED = "look: pull request closed without merge: "  # + the URL; agent/lanes (stream E2) produce it
NO_SLOT = "no free slot in the next "            # reels.py: + "<n> days for <channels>"
REVIEW_SLOTS = "both review slots are busy"      # pages.py: "... or <page> is itself in review (...); resume when one is decided"
MONTH_CAP = "Claude limit: this month's cap of "  # agent.py: + "$X is used up"
MONTH_CAP_RAW = "Claude limit: anthropic cap"    # fetcher.py wraps the provider's own cap text in "Claude limit: "
DRIFT = "changed after your yes"                 # stamp drift text: "The model for X changed after your yes. ..."
UPSTREAM = "The upstream result changed after this step received it"  # workflow.bind_inputs
GMAIL_RE = re.compile(r"\b(gmail|not signed in)\b", re.I)
GMAIL_NO_REPLIES = "Gmail could not check for replies. Verify the connection before resuming."  # outreach.py's pauses
UNCONFIRMED = "Delivery is unconfirmed. Check Gmail Sent before starting a new series."
NO_RECEIPT = "No Gmail receipt returned. Verify delivery before starting a new series."
NOT_QUEUED = "This touch is no longer queued. Review it before continuing."
GMAIL = (GMAIL_NO_REPLIES, UNCONFIRMED, NO_RECEIPT, NOT_QUEUED)
POSTS_DONE_RE = re.compile(r"card allows \d+ posts, all done")
NO_CHANNEL_RE = re.compile(r"^(channel .* is not on the card|publishing step names no channel)$")
MONEY_RE = re.compile(r"\b(allowance|maximum|cost|cap|spend with|left to buy|budget)\b", re.I)  # whole words: "caption" is not "cap"

SLOT_RE = re.compile(r"^already \d+ missions running")
LOCK_RE = re.compile(r"^locked by another mission: (.+)$")
DAILY_RE = re.compile(r"^.+: daily limit of \d+ posts reached")

# Job hold texts: the `error` of a paused job that waits at a hold of its card.
HOLD_PREVIEW = "waiting for preview"
HOLD_GO = "waiting for your go: "                # + the mission reason ("ask: <step>")
HOLD_CODING = "waiting for coding step "         # + job id

_EXACT = {"preview": PREVIEW, "stop": STOP}
_PREFIX = {"ask": ASK, "handoff": HANDOFF, "review": REVIEW, "look": LOOK, "no_change": NO_CHANGE, "legacy_no_change": LEGACY_NO_CHANGE,
           "look_stopped": LOOK_STOPPED, "evidence": EVIDENCE, "claude_limit": CLAUDE_LIMIT, "stalled": STALLED, "billing_ended": BILLING_ENDED,
           "no_slot": NO_SLOT, "review_slots": REVIEW_SLOTS, "pr_closed": PR_CLOSED, "month_cap": MONTH_CAP}
_BY_LENGTH = sorted(_PREFIX.items(), key=lambda kv: -len(kv[1]))  # the longest prefix wins: "look: no repository changes. " beats "look: "
KINDS = (*_EXACT, *_PREFIX, "slot", "lock", "daily", "no_slot", "review_slots", "gmail", "plan", "pr_closed", "month_cap")


def make(kind: str, arg: str = "") -> str:
    """The reason for a kind (its name: "ask", "handoff", "review", "look", "no_change", ...) and its argument. "preview" and "stop" take none."""
    if kind in _EXACT:
        return _EXACT[kind]
    return _PREFIX[kind] + arg


def split(reason: str | None) -> tuple[str | None, str]:
    """(kind, arg): the kind named by the longest matching prefix, and the rest of the reason. "preview" and "stop" match only exactly.
    The slot, daily-limit, Gmail and plan (money, posts) reasons give the whole reason as arg; a lock gives the card it waits for. (None, reason) for anything else.
    "month_cap" is the month's Claude cap; "claude_limit" is every other Claude limit (the card's own)."""
    r = reason or ""
    for kind, text in _EXACT.items():
        if r == text:
            return kind, ""
    if r.startswith(MONTH_CAP_RAW):
        return "month_cap", r[len(CLAUDE_LIMIT):]
    for kind, text in _BY_LENGTH:
        if r.startswith(text):
            return kind, r[len(text):]
    if SLOT_RE.match(r):
        return "slot", r
    if m := LOCK_RE.match(r):
        return "lock", m[1]
    if DAILY_RE.match(r):
        return "daily", r
    if r.startswith(GMAIL) or GMAIL_RE.search(r):
        return "gmail", r
    if POSTS_DONE_RE.search(r) or NO_CHANNEL_RE.match(r) or MONEY_RE.search(r):
        return "plan", r  # the card's own plan or money: only a new version of the card (or Stop) helps
    return None, r


def hold_error(reason: str) -> str:
    """The `error` of a job paused at its card's hold: `reason` is "preview" or "ask: <step>" (what the card's pause_reason says)."""
    return HOLD_PREVIEW if reason == PREVIEW else HOLD_GO + reason


def hold_of(error: str | None) -> str | None:
    """The card reason a paused job is waiting at, from its error text; None when it is not waiting at a hold."""
    if error == HOLD_PREVIEW:
        return PREVIEW
    if error and error.startswith(HOLD_GO):
        return error[len(HOLD_GO):]
    return None


def coding_hold(job_id: str) -> str:
    """The `error` of a job that waits for the coding step with this id."""
    return HOLD_CODING + job_id
