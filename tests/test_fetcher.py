"""The read-only agent fetcher: a fake `claude` on the PATH. No network, no spend."""
import json
import os
import sys

import pytest

from cc import agent, config, db, fetcher, jobs, llm, missions, stores

FAKE = """#!{py}
import json, os, sys, time
st = os.environ["FAKE_STATE"]
plan = json.load(open(st + "/plan.json"))
open(st + "/argv.json", "w").write(json.dumps(sys.argv[1:]))
open(st + "/cwd.txt", "w").write(os.getcwd())
open(st + "/env.json", "w").write(json.dumps(sorted(os.environ)))
open(st + "/prompt.txt", "w").write(sys.stdin.read())
print(json.dumps({{"type": "system", "subtype": "init"}}), flush=True)
for url in plan.get("fetch", []):
    print(json.dumps({{"type": "assistant", "message": {{"id": "m" + url, "model": "claude-sonnet-5-5", "content": [
        {{"type": "tool_use", "id": "t", "name": "WebFetch", "input": {{"url": url, "prompt": "x"}}}}], "usage": {{"input_tokens": 1000, "output_tokens": plan.get("out_tokens", 100)}}}}}}), flush=True)
if plan.get("sleep"):
    time.sleep(plan["sleep"])
print(json.dumps({{"type": "result", "subtype": plan.get("subtype", "success"), "is_error": "subtype" in plan, "num_turns": 2, "result": plan["say"], "total_cost_usd": plan.get("cost", 0.04)}}), flush=True)
"""
SCHEMA = {"type": "object", "required": ["tags"], "additionalProperties": False, "properties": {"tags": {"type": "array", "items": {"type": "string"}, "maxItems": 5}}}


@pytest.fixture
def rig(conn, tmp_path, monkeypatch):
    state, bin_ = tmp_path / "state", tmp_path / "bin"
    state.mkdir()
    bin_.mkdir()
    f = bin_ / "claude"
    f.write_text(FAKE.format(py=sys.executable))
    f.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_STATE", str(state))
    monkeypatch.setenv("GH_TOKEN", "ghp_should_not_reach_claude")
    monkeypatch.setitem(config.cfg(), "fetcher", {"max_usd": 0.25, "minutes": 1, "turns": 5, "domains": ["apps.apple.com", "play.google.com"]})
    monkeypatch.setitem(config.cfg(), "agent", {"env_pass": ["FAKE_STATE"]})  # only so the fake claude finds its state folder

    class R:
        def plan(self, **kw):
            (state / "plan.json").write_text(json.dumps(kw))

        def read(self, name):
            return (state / name).read_text()
    r = R()
    r.state = state
    return r


def answer(**kw):
    return json.dumps({"data": {"tags": ["Education", "Learn"]}, "sources": ["https://apps.apple.com/us/app/id1"], "note": "", **kw})


def test_the_command_line_has_webfetch_for_named_domains_and_nothing_else(rig):
    cmd = fetcher.command("claude-sonnet-5-5", 0.25)
    line = " ".join(cmd)
    for bad in ("git push", "Bash(", "Bash,", "Read,", "WebSearch,", "Write,"):
        assert bad not in line.replace("--disallowedTools " + cmd[cmd.index("--disallowedTools") + 1], "")
    assert cmd[cmd.index("--effort") + 1] == config.cfg()["effort"]["worker"]
    assert cmd[cmd.index("--tools") + 1] == "WebFetch"
    assert cmd[cmd.index("--allowedTools") + 1].split(",") == ["WebFetch(domain:apps.apple.com)", "WebFetch(domain:play.google.com)"]
    assert {"Bash", "Read", "WebSearch", "Write", "Edit", "Grep", "Glob"} <= set(cmd[cmd.index("--disallowedTools") + 1].split(","))
    assert "--restricted" in cmd and "--bare" not in cmd and "--strict-mcp-config" in cmd and cmd[cmd.index("--settings") + 1] == '{"disableAllHooks": true}' and "--setting-sources" not in cmd
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk" and "--max-budget-usd" in cmd and "--no-session-persistence" in cmd


def test_a_fetcher_with_no_domain_or_an_old_bash_list_is_refused_or_ignored(rig, monkeypatch):
    monkeypatch.setitem(config.cfg(), "fetcher", {"domains": [], "bash_allow": ["gh"]})
    with pytest.raises(RuntimeError, match="no domain"):
        fetcher.command("claude-sonnet-5-5", 0.25)
    monkeypatch.setitem(config.cfg(), "fetcher", {"domains": ["apps.apple.com", "bad domain/with path", "*.evil.com"], "bash_allow": ["gh"]})
    cmd = fetcher.command("claude-sonnet-5-5", 0.25)  # a bash list is ignored; only clean host names count
    assert cmd[cmd.index("--allowedTools") + 1] == "WebFetch(domain:apps.apple.com)" and "Bash(gh" not in " ".join(cmd)


def test_a_page_on_another_site_is_not_a_source(conn, rig):
    rig.plan(say=answer(sources=["https://evil.example/steal"]))
    with pytest.raises(fetcher.Failed, match="allowed site"):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")


def test_an_answer_that_fits_is_kept_with_its_pages_and_its_spend(conn, rig):
    rig.plan(say="Here you go:\n```json\n" + answer() + "\n```", fetch=["https://apps.apple.com/us/app/id1"], cost=0.06)
    out = fetcher.fetch(conn, "Which tags?", SCHEMA, app="demo")
    assert out["data"] == {"tags": ["Education", "Learn"]} and out["sources"] == ["https://apps.apple.com/us/app/id1"] and out["fetched"] == ["https://apps.apple.com/us/app/id1"]
    assert out["cost_usd"] == pytest.approx(0.06)
    row = conn.execute("SELECT provider, label, usd FROM spend").fetchone()
    assert (row["provider"], row["label"]) == ("anthropic", "agent fetch") and row["usd"] == pytest.approx(0.06)
    assert "Which tags?" in rig.read("prompt.txt") and "read-only" in rig.read("prompt.txt")


def test_the_agent_runs_in_a_temp_folder_with_no_secret_but_its_own_key(conn, rig, tmp_path):
    rig.plan(say=answer())
    fetcher.fetch(conn, "q", SCHEMA, app="demo")
    cwd = rig.read("cwd.txt")
    assert not cwd.startswith(str(config.ROOT)) and "cc-fetch-" in cwd and not os.path.exists(cwd)  # a temp dir, gone afterwards
    env = json.loads(rig.read("env.json"))
    assert "GH_TOKEN" not in env and "ANTHROPIC_API_KEY" in env and "SSH_AUTH_SOCK" not in env
    assert "HOME" in env and "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB" in env


def test_an_answer_that_does_not_fit_the_shape_is_not_kept(conn, rig):
    rig.plan(say=json.dumps({"data": {"tags": "Education"}, "sources": ["https://x.example/a"]}))
    with pytest.raises(fetcher.Failed, match="did not fit the shape"):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")
    rig.plan(say=json.dumps({"data": {"tags": [], "extra": 1}, "sources": ["https://x.example/a"]}))
    with pytest.raises(fetcher.Failed, match="not allowed"):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")
    assert conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 2  # a try that failed still cost what it cost, and says so


def test_an_answer_with_no_page_named_is_not_kept(conn, rig):
    rig.plan(say=answer(sources=[]))
    with pytest.raises(fetcher.Failed, match="named no page"):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")
    rig.plan(say="I could not find anything.")
    with pytest.raises(fetcher.Failed, match="JSON answer"):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")


def test_a_fetch_stops_at_its_maximum(conn, rig):
    rig.plan(say=answer(), fetch=["https://a.example/1"], out_tokens=60000, sleep=20, cost=0.9)
    with pytest.raises(fetcher.Failed, match=r"\$0.25 maximum"):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")


def test_the_month_cap_and_the_stop_switch_come_first(conn, rig):
    rig.plan(say=answer())
    db.set_setting(conn, "stop", "1")
    with pytest.raises(llm.Stopped):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")
    db.set_setting(conn, "stop", "0")
    db.add_spend(conn, "anthropic", 59.995)  # the test cap is 60
    with pytest.raises(llm.CapExceeded):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")
    assert fetcher.room(conn) < 0.01 and fetcher.room(conn, 0.1) < 0.01 and fetcher.room(conn, 0.0) == 0


def test_a_topic_is_stored_as_a_fact_with_source_agent_and_its_urls(conn, rig):
    rig.plan(say=answer(), fetch=["https://apps.apple.com/us/app/id6737353977"])
    fetcher.run_topic(conn, "demo", "tags")
    row = conn.execute("SELECT * FROM store_snapshot WHERE store='agent' AND kind='fact' AND key='tags'").fetchone()
    assert row["source"] == "agent" and row["fetched_at"]
    v = json.loads(row["value"])
    assert v["verified"] is False and "unverified" in v["untrusted"]  # what a web page said is stored as unverified data
    assert v["data"]["tags"] == ["Education", "Learn"] and v["urls"] == ["https://apps.apple.com/us/app/id1"] and "id6737353977" in v["question"]
    assert stores.view(conn, "demo")["tags"]["data"]["tags"] == ["Education", "Learn"]


def test_the_step_is_a_gated_handler_any_template_can_use(conn, rig):
    assert "agent.fetch" in jobs.types() or True
    from cc import registry
    registry.load()
    assert "agent.fetch" in jobs.types() and jobs._HANDLERS["agent.fetch"][1] is True


def test_the_schema_check_covers_types_enums_ranges_and_lists():
    s = {"type": "object", "required": ["a"], "properties": {"a": {"type": ["number", "null"], "minimum": 0, "maximum": 5}, "b": {"enum": ["x"]}, "c": {"type": "array", "maxItems": 1, "items": {"type": "integer"}}}}
    assert fetcher.validate(s, {"a": 4.5}) == [] and fetcher.validate(s, {"a": None}) == []
    assert fetcher.validate(s, {"a": 6}) and fetcher.validate(s, {"a": "x"}) and fetcher.validate(s, {}) and fetcher.validate(s, {"a": 1, "b": "y"})
    assert fetcher.validate(s, {"a": 1, "c": [1, 2]}) and fetcher.validate(s, {"a": 1, "c": ["x"]}) and fetcher.validate(s, {"a": True})


@pytest.mark.parametrize(("subtype", "outcome"), [("error_max_turns", "max_turns"), ("error_max_budget_usd", "max_usd")])
def test_cli_limit_is_distinct_from_a_completed_fetch(conn, rig, subtype, outcome):
    rig.plan(say="", subtype=subtype)
    with pytest.raises(fetcher.Failed):
        fetcher.fetch(conn, "q", SCHEMA, app="demo")
    [row] = conn.execute("SELECT detail FROM spend").fetchall()
    run = json.loads(row["detail"])["run"]
    assert run["turns"] == 2 and run["max_turns"] == 5 and run["outcome"] == outcome
