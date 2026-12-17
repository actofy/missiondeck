import json
import sys
import types

import pytest

from cc import backup, cli, db, ledger, migrate

MID = "m_7434ced65e"
QUESTION = {"question": "Should fixing install source attribution be done before we add more growth channels? I recommend yes.", "steps": [], "lane": "decision",
            "result": "Decide whether to fix install source tagging", "cites": ["installs"], "days": 1}


def mission(conn, mid, status, card=None, result=None, template="decision"):
    conn.execute("INSERT INTO mission(id,app,lane,title,status,card,approved_sig,approved_at,result,template,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                 (mid, "demo", "decision", "t", status, json.dumps(card if card is not None else QUESTION), "sig" if status != "waiting" else None,
                  "2026-12-04T21:38:36Z", json.dumps(result) if result else None, template, "2026-12-04T00:00:00Z", "2026-12-04T00:00:00Z"))


def test_init_db_only_creates_it_never_repairs_data(conn):
    mission(conn, "m_x", "running", result=None, template=None)  # a zero-step answered question, and no template: the two old start-up repairs
    db.init_db(conn)
    db.init_db(conn)
    r = conn.execute("SELECT status, template FROM mission WHERE id='m_x'").fetchone()
    assert (r["status"], r["template"]) == ("running", None)


def test_every_migration_file_is_numbered_in_order_and_has_a_name():
    nums = [v for v, _ in migrate.available()]
    assert nums == sorted(nums) and nums[:2] == ["0001", "0002"] and len(set(nums)) == len(nums)


def test_a_fresh_database_gets_all_and_a_second_run_does_nothing(conn):
    assert migrate.pending(conn) == [s for _, s in migrate.available()]
    done = migrate.apply(conn)
    assert [r["version"] for r in done] == [v for v, _ in migrate.available()]
    assert migrate.pending(conn) == [] and migrate.apply(conn) == []
    assert db.get_setting(conn, "schema_version") == migrate.latest()
    assert {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")} >= {"0001", "0002"}


def test_0001_records_the_old_repairs_without_running_them(conn):
    mission(conn, "m_x", "running", template=None)
    migrate.apply(conn)
    r = conn.execute("SELECT status, template FROM mission WHERE id='m_x'").fetchone()
    assert (r["status"], r["template"]) == ("running", None)


def test_0002_reopens_the_closed_yes_for_its_work_plan(conn):
    mission(conn, MID, "done", result={"answered": "yes", "summary": "Answered yes on 2026-12-04"})
    db.set_setting(conn, f"decision.answeronly.{MID}", "old")
    done = migrate.apply(conn)
    assert any("waiting for its work plan" in line for r in done for line in r["lines"])
    m = conn.execute("SELECT status, approved_sig, result FROM mission WHERE id=?", (MID,)).fetchone()
    assert (m["status"], m["approved_sig"], m["result"]) == ("waiting", None, None)
    assert db.get_setting(conn, f"decision.answeronly.{MID}") is None
    lines = [e["text"] for e in ledger.events(conn, MID)]
    assert "Reopened: a repair in the CEO session's 12-06 build closed your 12-04 yes as done. Pick the work for it." in lines
    from cc import decision_work
    assert decision_work.preview(conn, MID)  # the owner can pick the work for it


def test_0002_leaves_a_card_that_is_not_closed_alone_and_survives_a_missing_one(conn):
    mission(conn, MID, "waiting")
    migrate.apply(conn)
    assert conn.execute("SELECT status FROM mission WHERE id=?", (MID,)).fetchone()[0] == "waiting"
    assert ledger.events(conn, MID) == []


def test_a_failing_migration_is_rolled_back_and_not_recorded(conn, monkeypatch):
    mod = types.ModuleType("cc.migrations.0099_boom")
    mod.NAME = "boom"

    def run(c):
        c.execute("INSERT INTO setting(key,value) VALUES('half','done')")
        raise RuntimeError("boom")
    mod.run = run
    monkeypatch.setitem(sys.modules, "cc.migrations.0099_boom", mod)
    monkeypatch.setattr(migrate, "available", lambda: [("0099", "0099_boom")])
    with pytest.raises(RuntimeError):
        migrate.apply(conn)
    assert db.get_setting(conn, "half") is None and migrate.applied(conn) == {}


def test_cc_migrate_backs_up_first_and_prints_what_it_changed(conn, capsys, tmp_path):
    mission(conn, MID, "done", result={"answered": "yes"})
    assert migrate.run_cmd(dry_run=True) == 0
    assert "would run 0001" in capsys.readouterr().out and migrate.pending(conn)
    assert migrate.run_cmd() == 0
    out = capsys.readouterr().out
    assert "backed up to" in out and "applied 0002" in out and f"{MID}: done -> waiting" in out
    assert list((tmp_path / "backup-a").glob("cc-*-pre-migrate.sqlite"))
    assert migrate.run_cmd() == 0 and "no migrations pending" in capsys.readouterr().out


def test_cc_migrate_stops_when_the_backup_fails(conn, capsys, monkeypatch):
    monkeypatch.setattr(backup, "to_folder", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("drive gone")))
    assert migrate.run_cmd() == 1
    assert "backup failed" in capsys.readouterr().out and migrate.pending(conn)


def test_the_cli_commands_exist(conn, capsys):
    assert cli.main(["migrate", "--dry-run"]) == 0
    assert cli.main(["backup", "now"]) == 0
    assert db.get_setting(conn, "backup.last_at")
