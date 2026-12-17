import json
import re
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from test_llm import NoTouch
from test_market import CFG, add_item

from cc import cli, config, db, judge, llm, market

NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
JC = {"model": "local:gemma4:31b", "pass_at": 0.6, "min_pairs": 4, "win_x": 10, "lose_x": 1.0}


@pytest.fixture(autouse=True)
def fixed(monkeypatch):
    monkeypatch.setattr(db, "utcnow", lambda: NOW)
    monkeypatch.setattr(market, "mcfg", lambda app: {**CFG, "judge": JC})


@pytest.fixture
def market_items(conn):
    """Phrase 'a': six clear winners and six ordinary reels; phrase 'b': two of each. Plus ones the exam must leave out."""
    for n in range(1, 7):
        add_item(conn, n, query="a", outlier=20.0 + n, title=f"WIN {n} #books #habits \U0001F525 the thing")
        add_item(conn, 10 + n, query="a", outlier=0.5, title=f"plain {n} line about books")
    for n in range(21, 23):
        add_item(conn, n, query="b", outlier=15.0, title=f"WIN {n} second phrase")
        add_item(conn, 60 + n, query="b", outlier=0.9, title=f"plain {n} second phrase")
    add_item(conn, 50, query="a", outlier=50.0, title="नमस्ते दुनिया केवल हिंदी")  # not English
    add_item(conn, 51, query="a", outlier=5.0, title="in between")  # neither a winner nor an ordinary reel
    add_item(conn, 52, query="a", outlier=None, title="no number")
    return conn


def endpoint(rule, calls: list | None = None):
    """A fake OpenAI-compatible endpoint: `rule(a, b)` returns the reply text."""
    def handler(r: httpx.Request) -> httpx.Response:
        body = json.loads(r.content)
        if calls is not None:
            calls.append((str(r.url), body))
        user = json.loads(body["messages"][-1]["content"])
        return httpx.Response(200, json={"choices": [{"message": {"content": rule(user["A"], user["B"])}}]})
    return httpx.Client(transport=httpx.MockTransport(handler))


real = lambda a, b: "A - clearer" if a.startswith("WIN") else "B - clearer"  # noqa: E731  (always the real outlier)
always_a = lambda a, b: "A"  # noqa: E731


def test_pairs_are_same_phrase_winner_against_ordinary_cleaned_and_reproducible(market_items):
    ps = judge.pairs(market_items, "demo", 50)
    assert ps and all(p["winner"]["outlier"] >= 10 and p["loser"]["outlier"] <= 1.0 for p in ps)
    ids = {r["id"]: r["query"] for r in market_items.execute("SELECT id, query FROM market_item")}
    assert all(ids[p["winner"]["id"]] == ids[p["loser"]["id"]] == p["query"] for p in ps)
    used = [i for p in ps for i in (p["winner"]["id"], p["loser"]["id"])]
    assert max(used.count(i) for i in set(used)) <= 3 and len({(p["winner"]["id"], p["loser"]["id"]) for p in ps}) == len(ps)
    assert not {market.item_id("x", "x")} & set(used) and "mi_0000000050" not in used and "mi_0000000051" not in used and "mi_0000000052" not in used
    assert all("#" not in p["winner"]["text"] and "\U0001F525" not in p["winner"]["text"] for p in ps) and any(p["winner"]["text"] == "WIN 1 the thing" for p in ps)
    assert judge.pairs(market_items, "demo", 50) == ps and judge.pairs(market_items, "demo", 50, seed=1) != ps
    assert len(judge.pairs(market_items, "demo", 3)) == 3 and len(ps) == 22  # phrase a: 6 winners x 3 uses; phrase b: only 2 x 2 different pairs exist


def test_a_decoded_opening_is_shown_instead_of_the_title(market_items):
    market_items.execute("UPDATE market_item SET dna=? WHERE id='mi_0000000021'", (json.dumps({"opening": "WIN The decoded opening"}),))
    texts = {p["winner"]["text"] for p in judge.pairs(market_items, "demo", 50)}
    assert "WIN The decoded opening" in texts and "WIN 21 second phrase" not in texts


def test_ask_sends_the_rubric_and_both_lines_to_the_local_endpoint_and_reads_the_pick(conn):
    calls: list = []
    out = judge.ask("local:gemma4:31b", "Line one", "Line two", http=endpoint(lambda a, b: "**B** - sharper", calls))
    url, body = calls[0]
    assert out == {"pick": "B", "reason": "sharper", "usd": 0.0}
    assert url == "http://127.0.0.1:11434/v1/chat/completions" and body["model"] == "gemma4:31b" and body["temperature"] == 0 and body["max_tokens"] == judge.LOCAL_TOKENS  # room for a thinking model's thinking and its answer
    assert body["messages"][0]["role"] == "system" and "stop more people scrolling" in body["messages"][0]["content"]
    assert json.loads(body["messages"][1]["content"]) == {"A": "Line one", "B": "Line two"}
    assert not config.cfg()["local"]["enabled"] and conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 0  # allowed while disabled; costs nothing, writes no spend


@pytest.mark.parametrize("reply,pick", [("A", "A"), ("Answer: B. Because it is clearer", "B"), ("(A) x", "A"), ('{"pick": "b", "reason": "r"}', "B"), ("I prefer Option B", "B"),
                                        ("A good line wins", None), ("", None), ("Neither is better", None), ("a", None)])
def test_ask_parses_tolerantly_and_says_none_when_unreadable(reply, pick):
    assert judge.ask("local:m", "x", "y", http=endpoint(lambda a, b: reply))["pick"] == pick


def test_a_dead_endpoint_is_a_plain_error():
    def boom(r):
        raise httpx.ConnectError("refused")
    with pytest.raises(RuntimeError, match="local call failed"):
        judge.ask("local:m", "x", "y", http=httpx.Client(transport=httpx.MockTransport(boom)))


def fake_reply(text: str, seen: list | None = None):
    def create(**kw):
        if seen is not None:
            seen.append(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], model="claude-haiku-5-5", stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=500, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0))
    api_ = SimpleNamespace(create=create, parse=create)
    return SimpleNamespace(messages=api_, beta=SimpleNamespace(messages=api_))


def test_a_role_goes_through_llm_billed_and_recorded(conn):
    seen: list = []
    out = judge.ask("parse", "x", "y", client=fake_reply("B - because", seen), conn=conn, app="demo")
    assert out["pick"] == "B" and out["usd"] > 0 and conn.execute("SELECT COUNT(*) FROM spend WHERE provider='anthropic' AND app='demo'").fetchone()[0] == 1
    assert "stop more people scrolling" in seen[0]["system"][0]["text"]


def test_exam_scores_both_orders_stores_the_result_and_says_so_in_the_trace(market_items):
    out = judge.exam(market_items, "demo", n=20, http=endpoint(real))
    assert (out["pairs"], out["consistent"], out["correct"], out["correct_all"], out["unreadable"], out["usd"], out["passed"]) == (20, 1.0, 1.0, 1.0, 0, 0.0, True)
    assert 0 <= out["baseline_shorter"] <= 1 and out["model"] == "local:gemma4:31b" and out["at"] == "2026-12-05T12:00:00Z" and out["pass_at"] == 0.6
    assert json.loads(db.get_setting(market_items, "judge.exam.local:gemma4:31b")) == out and judge.passed(market_items, "demo") == out
    assert market_items.execute("SELECT title, text FROM market_event").fetchone()["text"] == ("local:gemma4:31b gave the same answer both ways round in 100% of 20 pairs and "
                                                                                              "picked the real outlier in 100% of those (needs 60%), so it is switched on")


def test_a_judge_that_always_says_a_is_consistent_with_nothing_and_stays_off(market_items):
    out = judge.exam(market_items, "demo", n=20, http=endpoint(always_a))
    assert (out["consistent"], out["correct"], out["correct_all"], out["passed"]) == (0.0, 0.0, 0.0, False)
    assert judge.passed(market_items, "demo") is None and "stays off" in market_items.execute("SELECT text FROM market_event").fetchone()[0]


def test_unreadable_answers_are_counted_and_never_correct(market_items):
    flip = iter(range(10 ** 6))
    out = judge.exam(market_items, "demo", n=10, http=endpoint(lambda a, b: "no idea" if next(flip) % 2 else real(a, b)))
    assert out["unreadable"] == 10 and out["correct"] == 0.0 and out["passed"] is False  # every pair had one unreadable order


def test_the_pass_rule_needs_both_the_share_and_enough_pairs(market_items, monkeypatch):
    monkeypatch.setattr(market, "mcfg", lambda app: {**CFG, "judge": {**JC, "min_pairs": 100}})
    out = judge.exam(market_items, "demo", n=20, http=endpoint(real))
    assert out["correct"] == 1.0 and out["pairs"] == 20 and out["passed"] is False  # perfect, but only 20 pairs of the 100 needed
    assert "only 20 pairs, 100 needed" in market_items.execute("SELECT text FROM market_event").fetchone()[0]
    monkeypatch.setattr(market, "mcfg", lambda app: {**CFG, "judge": {**JC, "pass_at": 0.9}})
    sloppy = lambda a, b: real(a, b) if int(re.search(r"WIN (\d+)", a + b).group(1)) % 2 == 0 else "A"  # noqa: E731  (right for even-numbered winners only)
    out = judge.exam(market_items, "demo", n=20, http=endpoint(sloppy))
    assert out["correct_all"] < 0.9 and out["consistent"] < 0.7 and out["passed"] is False  # right when it is steady, but it changes its pick with the order too often


def test_a_billed_exam_stops_before_its_maximum_and_a_dead_endpoint_stops_it(market_items):
    out = judge.exam(market_items, "demo", "parse", n=20, max_usd=0.0000001, client=NoTouch())
    assert out["pairs"] == 0 and "maximum" in out["stopped"] and out["passed"] is False
    out = judge.exam(market_items, "demo", "parse", n=4, max_usd=1.0, client=fake_reply("A"))
    assert out["pairs"] == 4 and out["usd"] > 0 and out["correct"] == 0.0
    db.set_setting(market_items, "stop", "1")
    assert "stop switch" in judge.exam(market_items, "demo", "parse", n=4, client=NoTouch())["stopped"]
    db.set_setting(market_items, "stop", "0")

    def boom(r):
        raise httpx.ConnectError("refused")
    out = judge.exam(market_items, "demo", n=4, http=httpx.Client(transport=httpx.MockTransport(boom)))
    assert out["pairs"] == 0 and "local call failed" in out["stopped"]


def test_rank_is_a_knockout_judged_in_both_orders_and_the_earlier_line_stays_on_a_disagreement():
    score = lambda t: int(t.rsplit(" ", 1)[1])  # noqa: E731
    high = lambda a, b: "A" if score(a) > score(b) else "B"  # noqa: E731  (a judge that likes the bigger number)
    lines = ["l 3", "l 9", "l 5", "l 7"]
    calls: list = []
    ranked, usd = judge.rank(lines, "local:m", http=endpoint(high, calls))
    assert ranked == ["l 9", "l 7", "l 3", "l 5"] and usd == 0.0 and len(calls) == 6  # three pairs, each in both orders
    assert judge.rank(lines, "local:m", http=endpoint(always_a))[0] == ["l 3", "l 5", "l 9", "l 7"]  # every pair disagrees across the orders: the earlier line stays
    assert judge.rank(["only"], "local:m", http=NoTouch())[0] == ["only"]
    assert judge.rank(["a 1", "b 2", "c 3"], "local:m", http=endpoint(high))[0] == ["c 3", "b 2", "a 1"]  # an odd line gets a bye


def test_status_and_the_cli(market_items, capsys, monkeypatch):
    assert judge.status(market_items, "demo") == {"model": "local:gemma4:31b", "state": "off", "exam": None}
    seen = []
    monkeypatch.setattr(judge, "exam", lambda conn, app, model=None, n=150, max_usd=0.5, **k: seen.append((model, n, max_usd)) or {"passed": False})
    assert cli.main(["judge", "exam", "--app", "demo", "--model", "parse", "--pairs", "20", "--max-usd", "0.2"]) == 0
    assert cli.main(["judge", "exam", "--app", "demo"]) == 0 and cli.main(["judge", "status", "--app", "demo"]) == 0
    assert seen == [("parse", 20, 0.2), (None, 150, 0.5)] and '"state": "off"' in capsys.readouterr().out
    with pytest.raises(SystemExit, match="go with exam"):
        cli.main(["judge", "status", "--pairs", "3"])
