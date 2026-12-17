"""Logs that run for months (REVIEW R15)."""
import io

import pytest

from cc import cli, logs


def test_every_line_gets_a_time_unless_it_has_one():
    buf = io.StringIO()
    s = logs.Stamped(buf)
    s.write("hello\n2026-12-07T10:00:00Z already\npart")
    s.write("ial\n\nlast\n")
    lines = buf.getvalue().splitlines()
    assert lines[0].endswith("Z hello") and lines[0][:2] == "20" and lines[1] == "2026-12-07T10:00:00Z already"
    assert lines[2][:2] == "20" and lines[2].endswith("partial") and lines[3] == "" and lines[4].endswith("last")


def test_trace_carries_the_whole_traceback_and_hides_secrets():
    try:
        raise ValueError("boom sk-ant-test-0123456789abcdef")
    except ValueError as e:
        t = logs.trace(e)
    assert "Traceback" in t and "test_logs.py" in t and "boom" in t and "0123456789abcdef" not in t


def test_rotation_keeps_five_and_empties_the_open_file_in_place(tmp_path):
    f = tmp_path / "web.log"
    inode = None
    for n in range(8):
        f.write_text(f"gen{n}" * 10)
        inode = inode or f.stat().st_ino
        assert logs.rotate(f, max_bytes=5, keep=5)
        assert f.stat().st_size == 0 and f.stat().st_ino == inode  # truncated, not replaced: launchd keeps writing to it
    names = sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("web"))
    assert names == ["web.log", "web.log.1", "web.log.2", "web.log.3", "web.log.4", "web.log.5"]
    assert "gen7" in (tmp_path / "web.log.1").read_text() and "gen3" in (tmp_path / "web.log.5").read_text()
    f.write_text("tiny")
    assert not logs.rotate(f, max_bytes=100)


def test_clear_and_rotate_all(tmp_path):
    (tmp_path / "a.log").write_text("x" * 50)
    (tmp_path / "a.log.1").write_text("old")
    (tmp_path / "b.log").write_text("y")
    assert logs.rotate_all(tmp_path, max_bytes=10) == ["a.log"]
    assert logs.clear(tmp_path, "a.log.1".replace(".1", "")) and not (tmp_path / "a.log.1").exists()
    with pytest.raises(ValueError):
        logs.clear(tmp_path, "../x.log")


def test_the_tick_rotates_and_the_cli_has_the_logs_command(conn, tmp_path, capsys):
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "web.log").write_text("z" * (logs.MAX_BYTES + 1))
    cli._rotate_logs()
    assert (tmp_path / "logs" / "web.log").stat().st_size == 0 and (tmp_path / "logs" / "web.log.1").exists()
    cli.main(["logs", "clear", "web.log"])
    assert "cleared" in capsys.readouterr().out
