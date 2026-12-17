"""The merge watch and the proof it reads: a merged pull request moves a card on, one closed without a merge stops the wait."""
import json
from types import SimpleNamespace

from cc import jobs, merge_watch, missions

URL = "https://github.com/owner/repo/pull/7"


def gh(state, merged_at=None):
    def run(cmd, **kw):
        return SimpleNamespace(returncode=0, stdout=json.dumps({"state": state, "mergedAt": merged_at, "mergeCommit": {"oid": "a" * 40} if merged_at else None}))
    return run


def review_card(conn, reason=f"review: {URL}"):
    card = {"result": "r", "lane": "product", "why": "w", "steps": [{"type": "agent.code"}]}
    mid = missions.create(conn, app="demo", lane="product", title="t", card=card, status="paused")
    conn.execute("UPDATE mission SET pause_reason=? WHERE id=?", (reason, mid))
    jid = jobs.enqueue(conn, "agent.code", {}, app="demo", mission_id=mid, idem_key=f"{mid}:review")
    conn.execute("UPDATE job SET status='paused', error=?, output=? WHERE id=?", (reason, json.dumps({"pr_url": URL}), jid))
    return mid, jid


def test_a_pull_request_closed_without_a_merge_stops_the_wait_at_a_look(conn):
    mid, jid = review_card(conn)
    assert merge_watch.check_merged(conn, gh("CLOSED")) == []  # not moved on
    m = missions._get(conn, mid)
    want = f"look: pull request closed without merge: {URL}"
    assert (m["status"], m["pause_reason"]) == ("paused", want)
    assert conn.execute("SELECT error FROM job WHERE id=?", (jid,)).fetchone()["error"] == want  # the step holds the same text, so the owner can adopt another
    assert merge_watch.check_merged(conn, gh("CLOSED")) == []  # and it does not repeat every tick


def test_open_and_unreadable_pull_requests_keep_waiting(conn):
    mid, _ = review_card(conn)
    assert merge_watch.check_merged(conn, gh("OPEN")) == []
    assert merge_watch.check_merged(conn, lambda cmd, **kw: SimpleNamespace(returncode=1, stdout="")) == []
    assert missions._get(conn, mid)["pause_reason"] == f"review: {URL}"


def test_the_proof_is_the_newest_finished_step_that_names_a_pull_request(conn):
    mid, jid = review_card(conn)
    assert merge_watch.proof(conn, mid) == {}  # not finished: no proof yet
    conn.execute("UPDATE job SET status='done' WHERE id=?", (jid,))
    got = merge_watch.proof(conn, mid)
    assert got["pr_url"] == URL and got["done_at"]
    adopt = jobs.enqueue(conn, "agent.adopt", {}, app="demo", mission_id=mid, idem_key=f"{mid}:adopt:1")
    conn.execute("UPDATE job SET status='done', output=?, updated_at='2999-01-01T00:00:00Z' WHERE id=?", (json.dumps({"pr_url": URL + "/files", "adopted": True}), adopt))
    assert merge_watch.proof(conn, mid)["adopted"] is True


def test_only_canonical_github_pull_request_links_are_asked_about():
    run = gh("MERGED", "2026-12-07T01:00:00Z")
    assert merge_watch.pr_state(URL + "/files", run)["merged"] is True  # the same pull request
    assert merge_watch.pr_state("https://github.com/owner/repo/issues/7", run) is None


def test_a_merge_of_later_commits_than_the_tested_ones_does_not_claim_the_checks_passed(conn):
    def merged_with_head(head):
        return lambda cmd, **kw: SimpleNamespace(returncode=0, stdout=json.dumps({"state": "MERGED", "mergedAt": "2026-12-07T01:00:00Z", "mergeCommit": {"oid": "a" * 40}, "headRefOid": head}))
    same, _ = review_card(conn)
    conn.execute("UPDATE job SET output=? WHERE mission_id=?", (json.dumps({"pr_url": URL, "head_oid": "b" * 40, "checks_passed": True}), same))
    assert merge_watch.check_merged(conn, merged_with_head("b" * 40)) == [same]
    conn.execute("UPDATE job SET status='done' WHERE mission_id=?", (same,))
    assert merge_watch.proof(conn, same)["checks_passed"] is True
    later, _ = review_card(conn)
    conn.execute("UPDATE job SET output=? WHERE mission_id=?", (json.dumps({"pr_url": URL, "head_oid": "b" * 40, "checks_passed": True}), later))
    assert merge_watch.check_merged(conn, merged_with_head("c" * 40)) == [later]
    conn.execute("UPDATE job SET status='done' WHERE mission_id=?", (later,))
    got = merge_watch.proof(conn, later)
    assert got["checks_passed"] is False and got["merged_head"] == "c" * 40
    assert merge_watch.release_prefill(conn, later, merged_with_head("c" * 40))["checks"] == ""
