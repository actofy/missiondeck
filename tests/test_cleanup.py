"""Weekly cleanup (REVIEW R12): a dry run, never before a backup, only inside the data folder."""
import os
import time

from cc import backup, cleanup, config, db


def _make(root, now):
    old = now - 40 * 86400
    for rel in ("worktrees/m_closed/a.txt", "worktrees/m_open/a.txt", "worktrees/m_new/a.txt", "reels/m_closed/v.mp4", "reels/m_gone/v.mp4",
                "handoffs/m_gone.md", "handoffs/m_open.md", "logs/web.log", "logs/web.log.1", "logs/old.log.2"):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x" * 100)
    for rel in ("worktrees/m_closed", "worktrees/m_open", "reels/m_closed", "reels/m_gone", "handoffs/m_gone.md", "handoffs/m_open.md", "logs/web.log.1", "logs/old.log.2", "logs/web.log"):
        for p in [root / rel, *((root / rel).rglob("*") if (root / rel).is_dir() else [])]:
            os.utime(p, (old, old))


def _world(conn, tmp_path):
    now = time.time()
    root = tmp_path / "data"
    _make(root, now)
    for mid, st in (("m_closed", "done"), ("m_open", "paused"), ("m_new", "done")):
        conn.execute("INSERT INTO mission(id,app,status,card,created_at,updated_at) VALUES(?,?,?,?,?,?)", (mid, "demo", st, "{}", db.iso(), db.iso()))
    return root, now


def test_plan_lists_only_what_is_closed_orphaned_and_old(conn, tmp_path):
    root, now = _world(conn, tmp_path)
    got = {(i["kind"], os.path.relpath(i["path"], root)) for i in cleanup.plan(conn, root, now)}
    assert got == {("worktree", "worktrees/m_closed"), ("render", "reels/m_closed"), ("render", "reels/m_gone"), ("brief", "handoffs/m_gone.md"), ("log", "logs/old.log.2"),
                   ("log", "logs/web.log.1")}


def test_a_dry_run_deletes_nothing_and_apply_refuses_without_a_backup(conn, tmp_path):
    root, now = _world(conn, tmp_path)
    r = cleanup.run(conn, apply=False, root=root, now=now)
    assert r["would_remove"] == 6 and r["removed"] == 0 and (root / "worktrees/m_closed").exists()
    r = cleanup.run(conn, apply=True, root=root, now=now)
    assert r["refused"] and r["removed"] == 0 and (root / "worktrees/m_closed").exists()


def test_apply_with_a_fresh_backup_removes_them_and_keeps_the_rest(conn, tmp_path):
    root, now = _world(conn, tmp_path)
    db.set_setting(conn, "backup.last_at", db.iso())
    r = cleanup.run(conn, apply=True, root=root, now=now)
    assert r["applied"] and r["removed"] == 6
    assert not (root / "worktrees/m_closed").exists() and not (root / "reels/m_gone").exists() and not (root / "handoffs/m_gone.md").exists()
    assert (root / "worktrees/m_open").exists() and (root / "worktrees/m_new").exists()  # open card; and a closed one that is not old yet
    assert (root / "handoffs/m_open.md").exists() and (root / "logs/web.log").exists()
    assert backup.age_hours(conn) < 1


def test_it_never_reaches_outside_the_data_folder(conn, tmp_path):
    root, now = _world(conn, tmp_path)
    db.set_setting(conn, "backup.last_at", db.iso())
    outside = tmp_path / "keep"
    outside.mkdir()
    (outside / "f").write_text("x")
    os.symlink(outside, root / "worktrees" / "m_link")
    os.utime(root / "worktrees" / "m_link", (now - 40 * 86400, now - 40 * 86400), follow_symlinks=False)
    cleanup.run(conn, apply=True, root=root, now=now)
    assert (outside / "f").exists()


def test_the_default_root_is_the_test_database_folder_not_the_repo(conn, tmp_path):
    assert cleanup.run(conn)["items"] == [] and config.data_dir() == tmp_path
