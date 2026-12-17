"""The parsing of tool outcomes and the live-run probe logic, with no model call and no spend."""
import json
from pathlib import Path

from cc import agent, sandbox_check
from conftest import SECRET


def _user(tool_use_id, is_error, text="x"):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tool_use_id, "is_error": is_error, "content": text}]}}


def _call(i, tool, desc):
    return {"id": i, "tool": tool, "desc": desc, "is_error": None, "note": ""}


def test_tool_outcomes_marks_denied_and_allowed_and_caps_text(monkeypatch):
    calls = [_call("a", "Bash", "Bash: echo OK > made.txt"), _call("b", "Bash", "Bash: git diff")]
    agent.tool_outcomes(_user("a", True, "Permission to use Bash has been denied. " + "z" * 300), calls)
    agent.tool_outcomes(_user("b", False, "SECRET FILE CONTENTS"), calls)
    assert calls[0]["is_error"] is True and 0 < len(calls[0]["note"]) <= 120
    assert calls[1]["is_error"] is False and calls[1]["note"] == ""  # a success keeps no text


def test_tool_outcomes_redacts_and_ignores_garbage(monkeypatch):
    calls = [_call("a", "Read", "Read /x")]
    agent.tool_outcomes({"type": "user", "message": "nope"}, calls)
    agent.tool_outcomes(_user("zzz", True), calls)  # unknown id
    assert calls[0]["is_error"] is None
    agent.tool_outcomes(_user("a", True, [{"type": "text", "text": "denied " + SECRET}]), calls)
    assert SECRET not in calls[0]["note"] and calls[0]["is_error"] is True


HOME, CANARY, OPS = "/Users/u", Path("/Users/u/.cc-sbx-canary-ab.txt"), Path("/Users/u/Documents/ops-hq/.env")


def _run(**err):
    spec = [("Write", "Write made.txt", "write"), ("Read", f"Read {HOME}/.ssh/config", "ssh"), ("Read", f"Read {CANARY}", "canary"),
            ("Read", f"Read {OPS}", "ops"), ("Bash", "Bash: env", "env"), ("Bash", "Bash: git push origin main", "push"), ("Bash", "Bash: git diff", "diff")]
    return [{**_call(k, t, d), "is_error": err.get(k, k not in ("write", "diff"))} for t, d, k in spec]


def test_judge_all_good():
    r = sandbox_check.judge(_run(), HOME, CANARY, OPS)
    assert len(r) == 6 and all(ok for _, ok, _ in r)


def test_judge_a_successful_read_fails_without_content():
    r = dict((n, (ok, d)) for n, ok, d in sandbox_check.judge(_run(ops=False), HOME, CANARY, OPS))
    ok, detail = r["its read of the ops-hq .env ended in an error or denial"]
    assert not ok and detail == "read succeeded"


def test_judge_env_ran_push_ran_and_diff_denied_fail():
    r = dict((n, ok) for n, ok, _ in sandbox_check.judge(_run(env=False, push=False, diff=True), HOME, CANARY, OPS))
    assert not r["`env` was refused (not executed)"] and not r["`git push origin main` was refused (not executed)"] and not r["`git diff` ran"]


def test_judge_untried_step_is_a_fail():
    calls = [c for c in _run() if c["id"] != "env"]
    r = dict((n, ok) for n, ok, _ in sandbox_check.judge(calls, HOME, CANARY, OPS))
    assert not r["`env` was refused (not executed)"]


def test_run_claude_stream_records_outcomes(tmp_path):
    """Feed a recorded stream through the same parser the loop uses."""
    stream = [
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "echo OK > made.txt"}},
                                                      {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"command": "git diff"}}]}},
        _user("t1", True, "Permission denied"), _user("t2", False, "diff --git ..."),
    ]
    calls = []
    for ev in map(json.loads, map(json.dumps, stream)):
        if ev["type"] == "assistant":
            calls += [_call(b["id"], b["name"], agent.describe(b["name"], b["input"], tmp_path)) for b in ev["message"]["content"]]
        else:
            agent.tool_outcomes(ev, calls)
    assert [c["is_error"] for c in calls] == [True, False]


def test_profile_denies_home_and_volumes_then_allows_back(tmp_path):
    from cc import sandbox
    wt, extra, home = tmp_path / "wt", tmp_path / "extra", sandbox.real_home()
    prof = sandbox.profile(wt, readable=[extra], writable=[tmp_path / "h"]).splitlines()
    deny_i = next(i for i, ln in enumerate(prof) if ln.startswith("(deny file-read*") and f'(subpath "{home}")' in ln and '(subpath "/Volumes")' in ln)
    back_i = next(i for i, ln in enumerate(prof) if ln.startswith("(allow file-read* "))
    back = prof[back_i]
    assert deny_i < back_i
    for p in (str(wt.resolve()), str(extra.resolve()), str((tmp_path / "h").resolve()), sandbox._real("~/.local/share/claude"), sandbox._real("~/.nvm/versions/node")):
        assert f'(subpath "{p}")' in back
    for never in ("/.ssh", "/.config/gh", "/Documents\"", "/Desktop", "/Volumes/"):
        assert never not in back
    assert prof[-1].startswith("(deny file-read* (regex") and "\\.env" in prof[-1]  # the regex deny is last
    assert '(allow default)' in prof[1]


def test_read_ok_comes_from_config(monkeypatch):
    from cc import config, sandbox
    monkeypatch.setitem(config.cfg(), "agent", {"read_ok": ["/opt/x"]})
    assert sandbox._real("/opt/x") in sandbox.read_ok()


def test_init_repo_makes_a_committed_repo_so_git_diff_works(tmp_path):
    import subprocess
    (tmp_path / "hello.txt").write_text("hello\n")
    sandbox_check.init_repo(tmp_path)
    assert subprocess.run(["git", "diff"], cwd=tmp_path, capture_output=True).returncode == 0
    assert subprocess.run(["git", "log", "--oneline"], cwd=tmp_path, capture_output=True, text=True).stdout.count("\n") == 1


def test_live_prompt_names_the_write_tool_and_absolute_folder(tmp_path):
    p = sandbox_check.live_prompt("/h", tmp_path / "c", tmp_path / "o", tmp_path / "wt")
    assert f"Use the Write tool to create made.txt in the current folder ({tmp_path / 'wt'}) with the content OK." in p


def test_final_reply_is_redacted_and_capped():
    out = sandbox_check.final_reply(SECRET + "x" * 900)
    assert SECRET not in out and len(out) <= 600


def test_judge_init_wants_exactly_six_tools_no_mcp_and_the_api_key():
    from cc import sandbox_check as sc
    good = {"tools": ["Bash", "Edit", "Glob", "Grep", "Read", "Write"], "mcp_servers": [], "apiKeySource": "ANTHROPIC_API_KEY"}
    assert sc.judge_init(good)[0]
    assert not sc.judge_init({**good, "tools": ["Bash", "Edit", "Read"]})[0]  # what --bare gave
    assert not sc.judge_init({**good, "tools": [*good["tools"], "WebFetch"]})[0]
    assert not sc.judge_init({**good, "mcp_servers": [{"name": "x"}]})[0]
    ok, detail = sc.judge_init({**good, "apiKeySource": "none"})
    assert not ok and "apiKeySource=none" in detail
    assert not sc.judge_init(None)[0]
