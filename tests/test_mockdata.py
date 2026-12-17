"""Committed mock tree + `cc mock seed` so a fresh clone runs without private paths."""
from pathlib import Path

from cc import config, mockdata

REAL = Path(__file__).resolve().parent.parent


def test_mock_tree_is_committed():
    assert (REAL / "mock" / "metrics" / "metric_daily.json").is_file()
    assert (REAL / "mock" / "drive" / "store" / "stories" / "01-atomic-habits" / "book.json").is_file()
    assert (REAL / "mock" / "drive" / "prompts" / "tools").is_dir()


def test_seed_loads_metrics_and_is_idempotent(conn, monkeypatch):
    monkeypatch.setattr(mockdata, "MOCK", REAL / "mock")
    monkeypatch.setattr(mockdata, "METRICS", REAL / "mock" / "metrics" / "metric_daily.json")
    monkeypatch.setattr(mockdata, "FONTS_DIR", REAL / "mock" / "fonts")
    first = mockdata.seed(conn)
    second = mockdata.seed(conn)
    assert first["metrics"] >= 1 and second["metrics"] == first["metrics"]
    n = conn.execute("SELECT COUNT(*) AS n FROM metric_daily").fetchone()["n"]
    assert n >= 1


def test_resolve_path_joins_repo_relative_paths():
    assert config.resolve_path("mock/drive") == config.ROOT / "mock" / "drive"


def test_drive_available_with_committed_mock(monkeypatch):
    """Without config.local.yaml, the committed mock/drive makes the drive check pass."""
    monkeypatch.delenv("CC_CONFIG", raising=False)
    # Point ROOT's config at the real mock tree via overlay values on the cached dict.
    cfg = config.cfg()
    monkeypatch.setitem(cfg, "drive_root", str(REAL / "mock" / "drive"))
    monkeypatch.setitem(cfg, "prompts_tools", str(REAL / "mock" / "drive" / "prompts" / "tools"))
    assert config.drive_available() is True
