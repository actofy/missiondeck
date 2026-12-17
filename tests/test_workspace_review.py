from types import SimpleNamespace

from fastapi.testclient import TestClient

from cc import config, db, llm, prompt_catalog, prompt_log, outreach, market, product, schedule
from cc.web import create_app
from conftest import SECRET


def test_library_uses_real_names_and_scopes_or_rejects_inputs(conn, monkeypatch):
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    names = lambda app: {r["name"] for r in client.get("/api/v1/prompts", params={"app": app}).json()["items"]}
    assert market.DECODE_PROMPT in names("demo") - names("outreach")
    assert outreach.QUALIFY_PROMPT in names("outreach") - names("demo")
    for name in names("outreach") | names("demo"):
        assert (config.ROOT / "prompts-draft" / name).is_file()
    for name in ("../.env", market.DECODE_PROMPT):
        assert client.get("/api/v1/prompts/preview", params={"app":"outreach","name":name}).status_code == 404
    monkeypatch.setattr(llm, "_from_langfuse", lambda name: ("A published prompt", 8))
    info = prompt_catalog.inspect(conn, "demo", market.DECODE_PROMPT)
    from urllib.parse import parse_qs, urlparse
    assert info["version"] == 8
    assert parse_qs(urlparse(info["version_url"]).query) == {"promptName": [market.DECODE_PROMPT], "version": ["8"]}
    db.set_setting(conn, product.PROMPT_SETTING.format(app="demo"), "Custom instructions to review the storage flow. " + SECRET)
    info = prompt_catalog.inspect(conn, "demo", product.PROMPT_NAME)
    assert info["source"] == "Workspace override" and "[REDACTED]" in info["body"] and "version_url" not in info
    assert [r["id"] for r in schedule.view(conn,"outreach")["jobs"]] == ["outreach.scout"]


def test_real_call_boundary_records_exact_system_and_version_only_after_completion(conn, monkeypatch):
    name = market.DECODE_PROMPT
    monkeypatch.setattr(llm, "_from_langfuse", lambda n: ("Original instructions " + SECRET, 7))
    msg = SimpleNamespace(content=[SimpleNamespace(type="text",text="private answer")],model="claude-haiku-5-5",
                          stop_reason="end_turn", usage=SimpleNamespace(input_tokens=10,output_tokens=3))
    mock = SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: msg))
    kw = dict(prompt_name=name, app="demo", user_content="private input", client=mock, conn=conn)
    llm.call("parse", dry_run=True, **kw)
    assert prompt_log.recent(conn, "demo") == []
    llm.call("parse", **kw)
    monkeypatch.setattr(llm, "_from_langfuse", lambda n: ("Changed instructions", 8))
    use, = prompt_log.recent(conn, "demo")
    receipt = prompt_log.snapshot(conn,"demo",use["id"])
    assert (receipt["source"],receipt["version"],receipt["body"]) == ("Langfuse",7,"Original instructions [REDACTED]")
    assert "private input" not in str(receipt) and "private answer" not in str(receipt)
    assert prompt_log.snapshot(conn,"outreach",use["id"]) is None
    assert prompt_catalog.inspect(conn,"demo",name)["version"] == 8
    assert conn.execute("SELECT COUNT(*) FROM spend").fetchone()[0] == 1


def test_scoped_archive_returns_closed_tasks_and_pages(conn):
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    for i in range(27):
        conn.execute("INSERT INTO mission(id,app,lane,title,status,card,updated_at) VALUES(?,?,'decision',?,'declined','{}',?)",
                     (f"m_{i}", "demo", f"Plan {i}", db.iso()))
    conn.execute("INSERT INTO mission(id,app,lane,title,status,card) VALUES('m_other','outreach','decision','Elsewhere','done','{}')")
    def history(**params):
        return client.get("/api/v1/history",params={"app":"demo",**params}).json()
    first, second = history(q="DECLINED"), history(q="declined", offset=25)
    assert first["total"] == second["total"] == 27 and len(first["items"]) == 25 and len(second["items"]) == 2
    assert len({r["id"] for r in first["items"]+second["items"]}) == 27
    assert history(q="Elsewhere")["total"] == 0
    assert client.get("/api/v1/runs/m_other?app=demo").status_code == 404
