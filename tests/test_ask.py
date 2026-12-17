import json
import sqlite3

import pytest

from cc import ask, config, db, llm
from test_llm import NoTouch, reply, scripted, text, use


@pytest.fixture
def path(conn, tmp_path, monkeypatch):
    monkeypatch.setitem(config.cfg(), "examples_dir", str(tmp_path / "examples"))
    monkeypatch.setattr(config, "drive_available", lambda: False)  # prompts come from the draft file, no network
    for i in range(300):
        db.upsert_metric(conn, "demo", f"2026-01-{i % 28 + 1:02d}", "posthog", "m", i, dim=f"post:{i}")
    return config.db_path()


def test_sql_reads_and_caps_rows(path):
    out = json.loads(ask.run_sql(path, "SELECT count(*) AS n FROM metric_daily;"))
    assert out == {"columns": ["n"], "rows": [[300]], "truncated": False}
    big = json.loads(ask.run_sql(path, "WITH x AS (SELECT * FROM metric_daily) SELECT dim FROM x"))
    assert len(big["rows"]) == ask.MAX_ROWS and big["truncated"]


def test_wide_sql_results_keep_whole_rows_and_mark_the_cut(path, monkeypatch):
    monkeypatch.setattr(llm, "MAX_RESULT_CHARS", 100)
    raw = ask.run_sql(path, "SELECT dim FROM metric_daily LIMIT 12")
    result = json.loads(raw)
    assert len(raw) <= 100 and result["truncated"] and 0 < len(result["rows"]) < 12
    assert all(row[0].startswith("post:") for row in result["rows"])


@pytest.mark.parametrize("q", [
    "INSERT INTO setting VALUES('a','b')", "DELETE FROM metric_daily", "UPDATE setting SET value='x'", "DROP TABLE fact",
    "SELECT 1; SELECT 2", "SELECT 1; DELETE FROM metric_daily", "PRAGMA table_info(fact)", "ATTACH DATABASE ':memory:' AS x",
    "WITH x AS (SELECT 1) DELETE FROM setting", "-- hi\nSELECT 1", "", "VACUUM",
])
def test_sql_refuses_everything_but_one_select(path, q):
    with pytest.raises((ValueError, sqlite3.Error)):
        ask.run_sql(path, q)
    assert sqlite3.connect(path).execute("SELECT count(*) FROM metric_daily").fetchone()[0] == 300


def test_a_long_query_is_aborted(path, monkeypatch):
    monkeypatch.setattr(ask, "MAX_SECONDS", 0.2)
    with pytest.raises(ValueError, match="stopped"):
        ask.run_sql(path, "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT count(*) FROM c")


def test_the_tool_is_read_only_and_reports_errors(path):
    (t,) = ask.tools(path)
    assert t.read_only and t.name == "sql" and json.loads(t.fn({"query": "SELECT 1 AS one"}))["rows"] == [[1]]
    with pytest.raises(ValueError):
        t.fn({"query": "SELECT * FROM nope"})


def test_ask_data_end_to_end(path):
    q = "SELECT count(*) FROM metric_daily WHERE app='demo'"
    client = scripted(reply(text("checking"), use("a", "sql", query=q), stop="tool_use"),
                      reply(text("300 rows, 2026-01-01 to 2026-01-28.")))
    out = ask.ask_data("demo", "how many rows?", client=client)
    assert out["answer"].startswith("300 rows") and out["queries"] == [q] and out["cost_usd"] > 0
    system = client.calls[0]["system"][0]["text"]
    assert "CREATE TABLE IF NOT EXISTS metric_daily" in system and "installs_per_day" in system and "Ask your data" in system
    assert json.loads(client.calls[1]["messages"][-1]["content"][0]["content"])["rows"] == [[300]]
    assert client.calls[0]["tools"][0]["name"] == "sql"


def test_ask_data_dry_run_and_unknown_app(path):
    out = ask.ask_data("demo", "q", dry_run=True, client=NoTouch())
    assert out["answer"] is None and out["cost_usd"] > 0
    with pytest.raises(ValueError):
        ask.ask_data("nope", "q", client=NoTouch())
