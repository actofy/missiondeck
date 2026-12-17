import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from cc import config, db, llm
from conftest import SECRET


class NoTouch:
    def __getattr__(self, name):
        raise AssertionError(f"client touched: {name}")


def fake_client(text="hello", usage=None, stop_reason="end_turn", boom=None):
    def create(**kw):
        if boom:
            raise boom
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=text)], model="claude-haiku-5-5", stop_reason=stop_reason,
            usage=SimpleNamespace(**(usage or dict(input_tokens=1000, output_tokens=500, cache_read_input_tokens=0, cache_creation_input_tokens=0))))
    api = SimpleNamespace(create=create, parse=create)
    return SimpleNamespace(messages=api, beta=SimpleNamespace(messages=api))


def call(conn, **kw):
    return llm.call("parse", user_content="hi", prompt_text="be brief", conn=conn, **kw)


def test_cap_zero_blocks_before_the_client(conn, monkeypatch):
    monkeypatch.setitem(config.cfg()["caps_monthly_usd"], "anthropic", 0)
    with pytest.raises(llm.CapExceeded):
        call(conn, client=NoTouch())


def test_cap_counts_month_spend(conn, monkeypatch):
    monkeypatch.setitem(config.cfg()["caps_monthly_usd"], "anthropic", 1)
    db.add_spend(conn, "anthropic", 0.99999)
    with pytest.raises(llm.CapExceeded):
        call(conn, client=NoTouch(), max_tokens=100000)


def test_stop_switch_blocks(conn):
    db.set_setting(conn, "stop", "1")
    with pytest.raises(llm.Stopped):
        call(conn, client=NoTouch())


def test_dry_run_makes_no_call_and_no_spend(conn):
    r = call(conn, client=NoTouch(), dry_run=True)
    assert r.dry_run and r.text is None and r.cost_usd > 0
    assert db.month_spend(conn, "anthropic") == 0


def test_images_go_out_as_base64_blocks(conn):
    import base64
    seen = {}

    def create(**kw):
        seen.update(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], model="claude-haiku-5-5", stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=0))
    api = SimpleNamespace(create=create, parse=create)
    client = SimpleNamespace(messages=api, beta=SimpleNamespace(messages=api))
    call(conn, client=client, images=[("image/jpeg", b"\xff\xd8hi")], max_tokens=100)
    blocks = seen["messages"][0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/jpeg"
    assert blocks[0]["source"]["data"] == base64.standard_b64encode(b"\xff\xd8hi").decode()
    assert blocks[1] == {"type": "text", "text": "hi"}


def test_call_records_spend_from_usage(conn):
    r = call(conn, client=fake_client(), label="t")
    assert r.text == "hello" and r.model == "claude-haiku-5-5"
    assert r.cost_usd == pytest.approx((1000 * 0.10 + 500 * 0.50) / 1e6)
    assert db.month_spend(conn, "anthropic") == pytest.approx(r.cost_usd)


def test_schema_result_is_validated(conn):
    class Out(BaseModel):
        n: int
    r = call(conn, client=fake_client(text='{"n": 3}'), schema=Out)
    assert r.parsed == Out(n=3)


def test_refusal_and_truncation_raise_but_are_billed(conn):
    with pytest.raises(llm.Refused):
        call(conn, client=fake_client(stop_reason="refusal"))
    with pytest.raises(llm.Truncated):
        call(conn, client=fake_client(stop_reason="max_tokens"))
    assert db.month_spend(conn, "anthropic") > 0


def test_secret_never_appears_in_a_raised_error(conn):
    client = fake_client(boom=ValueError(f"auth failed for key {SECRET} and Bearer abcdefghijklmnop123"))
    with pytest.raises(RuntimeError) as e:
        call(conn, client=client)
    assert SECRET not in str(e.value) and "abcdefghijklmnop123" not in str(e.value)
    assert e.value.__cause__ is None and e.value.__suppress_context__


def test_redact_and_missing_secret(conn):
    assert SECRET not in config.redact(f"x {SECRET} y")
    with pytest.raises(config.MissingSecret) as e:
        config.secret("NOPE")
    assert "NOPE" in str(e.value)


# ---- examples, local provider, tool loop, web search ----
from cc.llm import Tool


@pytest.fixture(autouse=True)
def examples_tmp(tmp_path, monkeypatch):
    monkeypatch.setitem(config.cfg(), "examples_dir", str(tmp_path / "examples"))


def text(t):
    return SimpleNamespace(type="text", text=t)


def use(id, name, **inp):
    return SimpleNamespace(type="tool_use", id=id, name=name, input=inp)


def reply(*blocks, stop="end_turn", out=500, searches=0):
    usage = SimpleNamespace(input_tokens=1000, output_tokens=out, cache_read_input_tokens=0, cache_creation_input_tokens=0,
                            server_tool_use=SimpleNamespace(web_search_requests=searches))
    return SimpleNamespace(content=list(blocks), model="claude-haiku-5-5", stop_reason=stop, usage=usage)


def scripted(*msgs):
    calls = []

    def create(**kw):
        calls.append(kw)
        return msgs[len(calls) - 1]
    api = SimpleNamespace(create=create, parse=create)
    return SimpleNamespace(messages=api, beta=SimpleNamespace(messages=api), calls=calls)


def echo(fn=None):
    return Tool("echo", "echoes", {"type": "object", "properties": {}}, fn or (lambda a: f"got {a}"))


def run_ask(conn, client, tools=None, **kw):
    return llm.ask("parse", user_content="q", prompt_text="sys", tools=tools or [echo()], conn=conn, client=client, **kw)


def spend_rows(conn):
    return conn.execute("SELECT * FROM spend").fetchall()


def test_example_is_saved_with_full_input_and_output(conn):
    r = call(conn, client=fake_client(text='{"n": 3}'), label="t", app="demo")
    d = json.loads(open(r.example).read())
    assert d["role"] == "parse" and d["user_content"] == "hi" and d["output_text"] == '{"n": 3}' and d["system_chars"] == 8
    assert d["label"] == "t" and d["app"] == "demo" and d["cost_usd"] == r.cost_usd and d["parsed"] is None
    assert call(conn, client=NoTouch(), dry_run=True).example is None


def test_saving_an_example_never_raises(conn, tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setitem(config.cfg(), "examples_dir", str(blocker / "sub"))
    assert call(conn, client=fake_client()).example is None


def local_setup(monkeypatch, enabled=True):
    cfg = config.cfg()
    monkeypatch.setitem(cfg["models"], "parse", "local:qwen")
    monkeypatch.setitem(cfg, "local", {"enabled": enabled, "url": "http://local.test/v1", "timeout_s": 5})


def local_client(*replies):
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": replies[len(seen) - 1]}}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}})
    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_local_happy_path_skips_the_anthropic_cap_and_records_a_zero_spend(conn, monkeypatch):
    local_setup(monkeypatch)
    monkeypatch.setitem(config.cfg()["caps_monthly_usd"], "anthropic", 0)
    http, seen = local_client("hello")
    r = call(conn, client=http)
    assert r.text == "hello" and r.cost_usd == 0 and r.model == "local:qwen" and seen[0]["model"] == "qwen"
    assert seen[0]["messages"][0] == {"role": "system", "content": "be brief"} and "response_format" not in seen[0]
    row = spend_rows(conn)[0]
    assert row["provider"] == "local" and row["usd"] == 0 and "seconds" in json.loads(row["detail"])


def test_local_schema_is_sent_and_a_bad_reply_is_retried_once_with_the_error(conn, monkeypatch):
    class Out(BaseModel):
        n: int
    local_setup(monkeypatch)
    http, seen = local_client("not json", '{"n": 4}')
    r = call(conn, client=http, schema=Out)
    assert r.parsed == Out(n=4) and len(seen) == 2
    assert seen[0]["response_format"]["json_schema"]["schema"]["properties"]["n"]
    assert "failed validation" in seen[1]["messages"][-1]["content"]
    http, _ = local_client("bad", "still bad")
    with pytest.raises(RuntimeError, match="validation twice"):
        call(conn, client=http, schema=Out)


def test_local_disabled_and_stop_switch(conn, monkeypatch):
    local_setup(monkeypatch, enabled=False)
    with pytest.raises(llm.LocalDisabled):
        call(conn, client=NoTouch())
    local_setup(monkeypatch)
    db.set_setting(conn, "stop", "1")
    with pytest.raises(llm.Stopped):
        call(conn, client=NoTouch())


def test_two_tool_calls_in_one_turn_are_answered_in_one_user_message(conn):
    client = scripted(reply(use("a", "echo", x=1), use("b", "echo", x=2), stop="tool_use"), reply(text("done")))
    r = run_ask(conn, client)
    results = client.calls[1]["messages"][-1]["content"]
    assert [x["tool_use_id"] for x in results] == ["a", "b"] and client.calls[1]["messages"][-1]["role"] == "user"
    assert client.calls[0]["tool_choice"] == {"type": "auto"}
    assert r.text == "done" and [c["input"] for c in r.usage["tool_calls"]] == [{"x": 1}, {"x": 2}]
    assert r.usage["tool_calls"][0]["result_preview"] == "got {'x': 1}"
    assert len(spend_rows(conn)) == 2 and r.cost_usd == pytest.approx(2 * (1000 * 0.10 + 500 * 0.50) / 1e6)


def test_a_failing_or_unknown_tool_is_marked_is_error(conn):
    def boom(a):
        raise ValueError(f"bad {SECRET}")
    client = scripted(reply(use("a", "echo"), use("b", "nope"), stop="tool_use"), reply(text("ok")))
    r = run_ask(conn, client, tools=[echo(boom)])
    a, b = client.calls[1]["messages"][-1]["content"]
    assert a["is_error"] and "bad" in a["content"] and SECRET not in a["content"] and b["is_error"] and "unknown tool" in b["content"]
    assert r.text == "ok"


def test_step_limit_stops_the_loop(conn):
    client = scripted(*[reply(use(f"t{i}", "echo"), stop="tool_use") for i in range(5)])
    r = run_ask(conn, client, max_steps=3)
    assert len(client.calls) == 3 and r.usage["stopped"] == "max_steps" and len(r.usage["tool_calls"]) == 3


def test_max_usd_stops_the_loop_and_a_tiny_budget_refuses_up_front(conn):
    client = scripted(reply(use("a", "echo"), stop="tool_use", out=4000), reply(text("never")))
    r = run_ask(conn, client, max_usd=0.006)
    assert len(client.calls) == 1 and r.usage["stopped"] == "max_usd"
    with pytest.raises(llm.CapExceeded):
        run_ask(conn, NoTouch(), max_usd=0.0001)


def test_a_tool_that_is_not_read_only_is_refused_before_anything_runs(conn):
    t = Tool("write", "w", {"type": "object"}, lambda a: "x", read_only=False)
    with pytest.raises(ValueError, match="write"):
        run_ask(conn, NoTouch(), tools=[echo(), t])


def test_the_cap_is_checked_before_every_request(conn, monkeypatch):
    monkeypatch.setitem(config.cfg()["caps_monthly_usd"], "anthropic", 0.01)
    client = scripted(reply(use("a", "echo"), stop="tool_use", out=15000), reply(text("never")))
    with pytest.raises(llm.CapExceeded):
        run_ask(conn, client)
    assert len(client.calls) == 1


def test_the_stop_switch_is_checked_before_every_request(conn):
    client = scripted(reply(use("a", "echo"), stop="tool_use"), reply(text("never")))
    with pytest.raises(llm.Stopped):
        run_ask(conn, client, tools=[echo(lambda a: db.set_setting(conn, "stop", "1") or "x")])
    assert len(client.calls) == 1


def test_structured_output_rides_with_tools_and_is_validated(conn):
    class Out(BaseModel):
        n: int
    client = scripted(reply(text('{"n": 3}')))
    r = run_ask(conn, client, schema=Out)
    kw = client.calls[0]
    assert kw["output_config"]["format"]["type"] == "json_schema" and kw["tools"][0]["name"] == "echo"
    assert r.parsed == Out(n=3)


def test_ask_dry_run_makes_no_call(conn):
    r = run_ask(conn, NoTouch(), dry_run=True)
    assert r.dry_run and r.cost_usd > 0 and db.month_spend(conn, "anthropic") == 0


def test_web_search_adds_the_tool_and_prices_each_search(conn):
    client = scripted(reply(text("found"), searches=2))
    r = call(conn, client=client, web_search={"max_uses": 3, "allowed_domains": ["a.com"]})
    tool = client.calls[0]["tools"][0]
    assert tool["type"] == llm.WEB_SEARCH_TOOL and tool["max_uses"] == 3 and tool["allowed_domains"] == ["a.com"]
    assert r.cost_usd == pytest.approx((1000 * 0.10 + 500 * 0.50) / 1e6 + 2 * llm.WEB_SEARCH_USD)
    assert json.loads(spend_rows(conn)[0]["detail"])["usage"]["web_searches"] == 2 and r.usage["web_searches"] == 2


def test_web_search_worst_case_counts_max_uses_and_pause_turn_continues(conn):
    plain = call(conn, client=NoTouch(), dry_run=True).cost_usd
    searched = call(conn, client=NoTouch(), dry_run=True, web_search={"max_uses": 4}).cost_usd
    assert searched - plain >= 4 * llm.WEB_SEARCH_USD
    server = SimpleNamespace(type="server_tool_use")
    client = scripted(reply(text("part1 "), server, stop="pause_turn", searches=1), reply(text("part2")))
    r = call(conn, client=client, web_search={})
    assert r.text == "part1 part2" and len(client.calls) == 2 and len(spend_rows(conn)) == 2
    assert client.calls[1]["messages"][-1] == {"role": "assistant", "content": [text("part1 "), server]}
    assert client.calls[0]["tools"][0]["max_uses"] == llm.DEFAULT_MAX_USES


def test_prompt_text_tries_langfuse_then_the_prompt_store_then_the_draft(monkeypatch, tmp_path):
    name = "core/command-center/lesson.md"
    store = tmp_path / "store" / name
    monkeypatch.setattr(llm, "store_path", lambda n: store if n == name else tmp_path / "none" / n)
    monkeypatch.setattr(llm, "_from_langfuse", lambda n: ("from langfuse", 7))
    assert llm.prompt_text(name) == ("from langfuse", 7)
    assert llm.prompt_text(name, offline=True)[0] != "from langfuse"  # offline never asks Langfuse

    def missing(n):
        raise llm.PromptUnavailable("not in Langfuse")
    monkeypatch.setattr(llm, "_from_langfuse", missing)
    draft = llm.prompt_text(name)
    assert draft[1] is None and draft[0]                               # neither Langfuse nor the store: the draft in this repo
    store.parent.mkdir(parents=True)
    store.write_text("from the store")
    assert llm.prompt_text(name) == ("from the store", None) == llm.prompt_text(name, offline=True)
    with pytest.raises(llm.PromptUnavailable):
        llm.prompt_text("no/such/prompt.md")


def test_explicit_model_ceiling_refuses_before_dispatch(conn):
    with pytest.raises(llm.CapExceeded, match="approved"):
        call(conn, client=NoTouch(), max_usd=0.000001)
    assert not conn.execute("SELECT 1 FROM spend").fetchone()


@pytest.mark.parametrize("tool_loop", [False, True])
@pytest.mark.parametrize("blocks", [[], [text(" \n")], [SimpleNamespace(type="thinking")]])
def test_empty_final_is_billed_and_never_saved_as_success(conn, tool_loop, blocks):
    class Out(BaseModel):
        n: int
    client = scripted(reply(*blocks))
    with pytest.raises(llm.EmptyReply, match="empty reply"):
        if tool_loop:
            run_ask(conn, client)
        else:
            call(conn, client=client, schema=Out)
    [row] = spend_rows(conn)
    assert row["usd"] > 0 and json.loads(row["detail"])["run"]["outcome"] == "empty_reply"
    assert not list(config.examples_dir().rglob("*.json"))


def test_sdk_cut_off_structured_output_is_settled_before_validation(conn):
    import anthropic
    import httpx2

    class Out(BaseModel):
        n: int

    def respond(req):
        body = json.loads(req.content)
        assert body["output_config"]["format"]["type"] == "json_schema"
        return httpx2.Response(200, json={"id": "msg_1", "role": "assistant", "type": "message", "model": body["model"],
            "content": [{"type": "text", "text": '{"n":'}], "stop_reason": "max_tokens", "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 300}})

    with anthropic.Anthropic(api_key="test", http_client=httpx2.Client(transport=httpx2.MockTransport(respond))) as client:
        with pytest.raises(llm.Truncated):
            call(conn, client=client, schema=Out, max_tokens=300)
    [row] = spend_rows(conn)
    detail = json.loads(row["detail"])
    assert "provisional" not in detail and detail["run"]["outcome"] == "max_tokens"
    assert detail["run"]["max_tokens"] == 300 and row["usd"] == pytest.approx(.00016)


def test_invalid_reply_does_not_surface_model_output(conn):
    class Out(BaseModel):
        n: int
    with pytest.raises(llm.InvalidReply) as error:
        run_ask(conn, scripted(reply(text(SECRET))), schema=Out)
    assert SECRET not in str(error.value)
    assert json.loads(spend_rows(conn)[0]["detail"])["run"]["outcome"] == "invalid_reply"


def test_tool_cut_is_visible_and_not_an_error(conn, monkeypatch):
    monkeypatch.setattr(llm, "MAX_RESULT_CHARS", 5)
    client = scripted(reply(use("a", "echo", size=5), use("b", "echo", size=8), stop="tool_use"), reply(text("done")))
    run_ask(conn, client, tools=[echo(lambda args: "x" * args["size"])])
    a, b = client.calls[1]["messages"][-1]["content"]
    assert a["content"] == "xxxxx" and b["content"] == "xxxxx\n[truncated: 3 more characters]"
    assert "is_error" not in b


def test_run_stats_count_continuations_once_and_keep_limits_separate(conn):
    from cc import ai_usage
    kw = dict(app="demo", label="ask_data")
    run_ask(conn, scripted(reply(stop="pause_turn"), reply(text("ok"))), **kw)
    capped = run_ask(conn, scripted(reply(text("looking"), use("a", "echo"), stop="tool_use")), max_steps=1, **kw)
    assert capped.text is None and capped.usage["stopped"] == "max_steps"
    run_ask(conn, scripted(reply(use("a", "echo"), stop="tool_use", out=4000)), max_usd=.006, **kw)
    with pytest.raises(llm.Truncated):
        run_ask(conn, scripted(reply(stop="max_tokens")), **kw)
    assert len(spend_rows(conn)) == 5
    [g] = ai_usage.view(conn, "demo")["reliability"]["groups"]
    assert g["runs"] == 4 and g["completed"] == 1 and g["percentiles"] == [1, 2, 2]
    assert g["outcomes"] == {"max_steps": 1, "max_usd": 1, "max_tokens": 1}
    assert g["cost_per_completion"] == pytest.approx(db.month_spend(conn, "anthropic"))


def test_api_reports_the_settled_outcome_without_replaying_a_request(conn):
    from fastapi.testclient import TestClient
    from cc import api
    from cc.web import create_app

    before = api.fingerprint("demo")["ai-usage"]
    with pytest.raises(llm.EmptyReply):
        call(conn, client=scripted(reply()), app="demo", label="hook labels")
    assert before != api.fingerprint("demo")["ai-usage"]
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    changes = conn.total_changes
    response = client.get("/api/v1/ai-usage?app=demo")
    [group] = response.json()["reliability"]["groups"]
    assert group["outcomes"] == {"empty_reply": 1} and group["completed"] == 0
    assert group["cost_per_completion"] is None and group["title"] == "Hook labels"
    assert len(spend_rows(conn)) == 1 and changes == conn.total_changes


def test_cli_explains_a_failed_model_reply(conn):
    from cc import cli
    with pytest.raises(SystemExit, match="empty reply"):
        cli._model_call(lambda: call(conn, client=scripted(reply())))
