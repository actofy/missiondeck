import pytest

from cc import agent, coding_findings, jobs, missions, states, tplset


def test_constants_equal_the_literals_in_the_code():
    assert states.ASK == tplset.ASK
    assert states.NO_CHANGE == coding_findings.NO_CHANGE == "look: " + agent.NO_CHANGE_PREFIX
    assert states.LEGACY_NO_CHANGE == agent._OLD_NO_CHANGE == coding_findings.LEGACY
    assert states.HANDOFF == coding_findings.HANDOFF == "needs a Claude session: "  # trailing space, as producers emit it
    assert states.LOOK_STOPPED == jobs.LOOK_STOPPED
    assert states.STOP == missions.STOP_REASON
    assert states.SLOT_RE.pattern == missions.SLOT_RE.pattern
    assert states.LOCK_RE.pattern == missions.LOCK_RE.pattern
    assert states.DAILY_RE.pattern == missions.DAILY_RE.pattern
    assert states.hold_error("preview") == "waiting for preview"
    assert states.hold_error("ask: x") == "waiting for your go: ask: x"
    assert states.coding_hold("j_1") == coding_findings._hold("j_1")
    assert states.REVIEW == "review: " and states.LOOK == "look: " and states.EVIDENCE == "review evidence: "
    assert states.CLAUDE_LIMIT == "Claude limit: " and states.STALLED == "stalled: "


@pytest.mark.parametrize("kind", [k for k in states.KINDS if k not in ("slot", "lock", "daily", "gmail", "plan")])
def test_split_round_trips_every_kind(kind):
    arg = "" if kind in ("preview", "stop") else "some argument"
    assert states.split(states.make(kind, arg)) == (kind, arg)


def test_new_kinds_of_the_sweep():
    assert states.split("no free slot in the next 14 days for youtube")[0] == "no_slot"
    assert states.split("both review slots are busy or cpp:x is itself in review (2 pages in review); resume when one is decided")[0] == "review_slots"
    assert states.split("Claude limit: this month's cap of $60.00 is used up")[0] == "month_cap"
    assert states.split("Claude limit: anthropic cap $60.00: spent $59.99 + worst case $0.10")[0] == "month_cap"  # fetcher wraps the provider's text
    assert states.split("Claude limit: this card has spent $1.00 of its $1.00 maximum")[0] == "claude_limit"
    assert states.split("look: pull request closed without merge: https://github.com/o/r/pull/1")[0] == "pr_closed"
    assert states.split("Delivery is unconfirmed. Check Gmail Sent before starting a new series.")[0] == "gmail"
    for plan in ("the voice would cost $3.00 and the card has $1.00 left for cartesia", "spend with apify is $5.00, card allows $4.00", "x: card allows 3 posts, all done",
                 "channel 'tiktok' is not on the card", "publishing step names no channel", "the card's maximum for apify is used up"):
        assert states.split(plan)[0] == "plan", plan
    for not_money in ("a caption is missing", "locked by another mission: web:page-cap-x", "Capture failed"):
        assert states.split(not_money)[0] != "plan", not_money  # whole words only


def test_regex_kinds_and_unknown():
    assert states.split("already 2 missions running")[0] == "slot"
    assert states.split("locked by another mission: m_1") == ("lock", "m_1")
    assert states.split("reels: daily limit of 3 posts reached")[0] == "daily"
    assert states.split("something else") == (None, "something else")
    assert states.split(None) == (None, "")


def test_longest_prefix_wins_and_exact_kinds_are_exact():
    assert states.split(states.NO_CHANGE + "why")[0] == "no_change"
    assert states.split(states.LOOK_STOPPED + " (agent.code ran past)")[0] == "look_stopped"
    assert states.split("look: other") == ("look", "other")
    assert states.split("preview later") == (None, "preview later")
    assert states.split("review evidence: do it") == ("evidence", "do it")


def test_job_holds_round_trip():
    assert states.hold_of(states.hold_error("preview")) == "preview"
    assert states.hold_of(states.hold_error("ask: a.b")) == "ask: a.b"
    assert states.hold_of("waiting for coding step j") is None and states.hold_of(None) is None
    for e, want in (("waiting for preview", "preview"), ("waiting for your go: ask: x", "ask: x"), (None, None), ("other", None)):
        assert states.hold_of(e) == want


def test_states_imports_nothing_from_cc():
    import ast
    import pathlib
    tree = ast.parse(pathlib.Path(states.__file__).read_text())
    assert not [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) and "cc" in ast.dump(n).split("alias")[0] + getattr(n, "module", "")]
