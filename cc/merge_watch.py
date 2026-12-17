"""One yes per card (R60): the pieces outside the agent worker.
- A pull request the agent opened is watched with `gh pr view` (read only). When GitHub says it is merged, the card moves on as if he had pressed "I merged it".
  The merge itself stays his: nothing here merges, pushes, releases or submits.
- The release evidence form is filled in from what is already known: the pull request, the merge commit and the checks the agent ran."""
import json
import subprocess

from cc import ledger, links, missions, states


def pr_state(url: str, run=subprocess.run) -> dict | None:
    """{merged, state, commit, merged_at, merge_commit, head_oid, base, cross_repo, files} for a GitHub pull request URL, read only; None when it
    cannot be read (no gh, no network, not signed in). `commit` is the merge commit (same as `merge_commit`); `files` is a list of paths."""
    if not (url := links.canonical_pr(url)):
        return None
    try:
        out = run(["gh", "pr", "view", url, "--json", "state,mergedAt,mergeCommit,headRefOid,baseRefName,isCrossRepository,files"], capture_output=True, text=True, timeout=20)
        if out.returncode != 0:
            return None
        d = json.loads(out.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    commit = (d.get("mergeCommit") or {}).get("oid")
    return {"merged": d.get("state") == "MERGED" and bool(d.get("mergedAt")), "state": d.get("state"), "commit": commit,
            "merged_at": d.get("mergedAt"), "merge_commit": commit, "head_oid": d.get("headRefOid"), "base": d.get("baseRefName"),
            "cross_repo": bool(d.get("isCrossRepository")), "files": [f["path"] for f in d.get("files") or [] if isinstance(f, dict) and f.get("path")]}


def note_merged_head(conn, mission_id: str, st: dict) -> None:
    """The merge may hold later commits than the head the checks ran on: then the proof no longer says the checks passed, and says which head was merged."""
    for r in conn.execute("SELECT id, output FROM job WHERE mission_id=? AND type IN ('agent.code','agent.adopt') AND output LIKE '%pull/%'", (mission_id,)).fetchall():
        out = json.loads(r["output"] or "{}")
        tested = out.get("head_oid") or out.get("commit")
        if out.get("pr_url") and out.get("checks_passed") and tested and st["head_oid"] and tested != st["head_oid"]:
            conn.execute("UPDATE job SET output=? WHERE id=?", (json.dumps({**out, "checks_passed": False, "merged_head": st["head_oid"]}), r["id"]))


def check_merged(conn, run=subprocess.run) -> list[str]:
    """Cards paused on `review: <pull request>` whose pull request is now merged go on by themselves. Returns the ids moved on.
    A pull request that was closed without a merge stops the wait: the card pauses at `look: pull request closed without merge: <url>` (and the step
    that held the review with it), where the owner can adopt another pull request or replan."""
    moved = []
    for m in conn.execute("SELECT id, pause_reason FROM mission WHERE status='paused' AND pause_reason LIKE 'review: %'").fetchall():
        url = m["pause_reason"].removeprefix("review:").strip()
        st = pr_state(url, run)
        if st and st["state"] == "CLOSED" and not st["merged"]:
            look = states.make("look", f"pull request closed without merge: {url}")
            conn.execute("UPDATE job SET error=? WHERE mission_id=? AND status='paused' AND error=?", (look, m["id"], m["pause_reason"]))
            missions.pause(conn, m["id"], look)
            continue
        if not st or not st["merged"]:
            continue
        note_merged_head(conn, m["id"], st)
        ledger.emit(conn, m["id"], "note", f"GitHub shows {url} as merged: continuing (checked read only with gh).", data={"pr_url": url, "commit": st["commit"], "actor": "gh"})
        missions.resume(conn, m["id"])
        moved.append(m["id"])
    return moved


def proof(conn, mission_id: str) -> dict:
    """What the card's reviewed pull request proves: the newest finished `agent.code` or `agent.adopt` output that names a pull request
    ({pr_url, commit, checks_passed, check_command, files, adopted, ...} and `done_at`, when it finished); {} when there is none."""
    for r in conn.execute("SELECT output, updated_at FROM job WHERE mission_id=? AND type IN ('agent.code','agent.adopt') AND status='done' AND dry_run=0 ORDER BY updated_at DESC", (mission_id,)):
        out = json.loads(r["output"] or "{}")
        if out.get("pr_url"):
            return {**out, "done_at": r["updated_at"]}
    return {}


def release_prefill(conn, mission_id: str, run=subprocess.run) -> dict:
    """What the release form can already say: {version, pr_url, checks}. Empty strings where nothing is known; he only confirms."""
    proof_ = proof(conn, mission_id)
    url = proof_.get("pr_url") or ""
    st = pr_state(url, run) if url else None
    commit = (st or {}).get("commit") or proof_.get("commit") or ""
    return {"version": commit, "pr_url": url, "checks": proof_.get("check_command") or ("Configured repository checks passed" if proof_.get("checks_passed") else ""),
            "merged": bool(st and st["merged"])}
