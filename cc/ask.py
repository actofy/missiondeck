"""Ask your data: a model with ONE read-only SQL tool over the local database.

    python -m cc.ask --app demo "how many installs did we get last week?" [--dry-run]

The read-only guarantee is enforced here, not in the prompt: a `mode=ro` connection, a SQLite authorizer that allows
only reads, one statement starting with SELECT or WITH, a row cap and a time limit.
"""
import argparse
import json
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote

from cc import config, llm

PROMPT = "core/command-center/ask.md"
MAX_ROWS = 200
MAX_SECONDS = 5.0
_START = re.compile(r"(select|with)\b", re.I)
_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def _authorizer(action, *_):
    return sqlite3.SQLITE_OK if action in _ALLOWED else sqlite3.SQLITE_DENY  # denies PRAGMA, ATTACH and every write


def run_sql(db_path: str | Path, query: str) -> str:
    """Compact JSON {columns, rows, truncated}. Raises ValueError (or sqlite3.Error) with text the model can act on."""
    q = query.strip().removesuffix(";").strip()
    if not _START.match(q):
        raise ValueError("only a single SELECT or WITH ... SELECT statement is allowed")
    conn = sqlite3.connect(f"file:{quote(str(db_path))}?mode=ro", uri=True, timeout=2)
    try:
        conn.set_authorizer(_authorizer)
        deadline = time.monotonic() + MAX_SECONDS
        conn.set_progress_handler(lambda: time.monotonic() > deadline, 10000)  # truthy return aborts the query
        try:
            cur = conn.execute(q)  # a second statement raises "You can only execute one statement at a time"
            rows = cur.fetchmany(MAX_ROWS + 1)
        except sqlite3.OperationalError as e:
            raise ValueError(f"query stopped after {MAX_SECONDS:.0f}s or failed: {e}") from None
        except sqlite3.Error as e:
            raise ValueError(str(e)) from None
        cols = [d[0] for d in cur.description or []]
    finally:
        conn.close()
    # Cut at a row boundary so a wide result still parses as JSON in the tool loop.
    result = {"columns": cols, "rows": [], "truncated": len(rows) > MAX_ROWS}
    remaining = llm.MAX_RESULT_CHARS - len(json.dumps(result, separators=(",", ":")))
    for row in rows[:MAX_ROWS]:
        size = len(json.dumps(row, separators=(",", ":"), default=str)) + bool(result["rows"])
        if size > remaining:
            result["truncated"] = True
            break
        result["rows"].append(row)
        remaining -= size
    return json.dumps(result, separators=(",", ":"), default=str)


def tools(conn_path: str | Path) -> list[llm.Tool]:
    """The read-only `sql` tool, bound to one database file, for any role."""
    return [llm.Tool(
        name="sql", read_only=True, fn=lambda a: run_sql(conn_path, str(a.get("query", ""))),
        description=f"Run one read-only SQLite SELECT (or WITH ... SELECT) and get up to {MAX_ROWS} rows as JSON. "
                    "If truncated is true, request fewer columns or aggregate the rows. On an error, fix the query and call again.",
        input_schema={"type": "object", "properties": {"query": {"type": "string", "description": "one SELECT statement"}},
                      "required": ["query"], "additionalProperties": False})]


def system_prompt(dry_run: bool) -> str:
    """The prompt by name (llm.prompt_text; no network in a dry run), then the schema and metric definitions."""
    base = llm.prompt_text(PROMPT, offline=dry_run)[0]
    code = Path(__file__).parent
    return f"{base}\n\n## schema.sql\n\n{(code / 'schema.sql').read_text()}\n\n## definitions.yaml\n\n{(code / 'definitions.yaml').read_text()}"


def ask_data(app: str, question: str, *, dry_run: bool = False, client=None) -> dict:
    if app not in config.apps():
        raise ValueError(f"unknown app {app!r}")
    r = llm.ask("worker", user_content=json.dumps({"app": app, "question": question}), tools=tools(config.db_path()),
                prompt_text=system_prompt(dry_run), prompt_name=PROMPT, app=app, label="ask_data", dry_run=dry_run, client=client)
    if stopped := r.usage.get("stopped"):
        raise llm.Truncated(f"Data query stopped at {stopped} before an answer was ready.")
    queries = [c["input"].get("query", "") for c in r.usage.get("tool_calls", []) if c["name"] == "sql"]
    return {"answer": r.text, "queries": queries, "cost_usd": r.cost_usd}


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m cc.ask")
    p.add_argument("--app", required=True)
    p.add_argument("question")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args()
    out = ask_data(a.app, a.question, dry_run=a.dry_run)
    print(json.dumps(out, indent=2) if a.dry_run else out["answer"])
    for q in out["queries"]:
        print(f"-- sql: {q}")
    print(f"-- cost ${out['cost_usd']:.4f}")


if __name__ == "__main__":
    main()
