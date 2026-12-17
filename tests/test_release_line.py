"""The release line: the plists, the deploy script's dry run, lazy imports, and that tests cannot reach the live data folder."""
import os
import plistlib
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from cc import config, db, registry

REAL_ROOT = Path(__file__).resolve().parent.parent   # the repo (conftest points config.ROOT at a temp copy)
OPS = REAL_ROOT / "ops"
LAUNCHD = OPS / "launchd"
LABELS = ("web", "worker", "tick", "ui")
LIVE = "__HOME__/cc-live"
NODE = "__HOME__/.nvm/versions/node/v24.16.0/bin"


def plist(name, folder=LAUNCHD):
    return plistlib.loads((folder / f"ai.missiondeck.{name}.plist").read_bytes())


@pytest.mark.parametrize("name", LABELS)
def test_every_plist_runs_from_cc_live_with_a_path_that_finds_homebrew_and_node(name):
    p = plist(name)
    assert p["Label"] == f"ai.missiondeck.{name}"
    assert p["WorkingDirectory"].startswith(LIVE)
    assert all(a.startswith((LIVE, NODE)) or not a.startswith("/") for a in p["ProgramArguments"])
    path = p["EnvironmentVariables"]["PATH"].split(":")
    assert "/opt/homebrew/bin" in path and NODE in path
    assert "Documents/command-center/.venv" not in plistlib.dumps(p).decode()


def test_the_interface_runs_the_built_app_and_the_timer_every_900_seconds():
    args = plist("ui")["ProgramArguments"]
    assert "start" in args and "dev" not in args and args[-1] == "3450"
    assert plist("tick")["StartInterval"] == 900 and plist("web")["KeepAlive"] and plist("worker")["KeepAlive"]


def test_install_and_uninstall_cover_all_four_services_and_there_is_a_legacy_way_back():
    for f in ("install.sh", "uninstall.sh"):
        assert "web worker tick ui" in (LAUNCHD / f).read_text(), f
        assert subprocess.run(["sh", "-n", str(LAUNCHD / f)]).returncode == 0
    assert "--legacy" in (LAUNCHD / "install.sh").read_text()
    for n in LABELS:
        assert plist(n, LAUNCHD / "legacy")["WorkingDirectory"].startswith("__HOME__/Documents/command-center")


@pytest.mark.skipif(not (REAL_ROOT / ".git").exists(), reason="a release folder is a git export with no .git; this runs in the repo")
def test_deploy_dry_run_prints_the_eleven_steps_in_order_and_changes_nothing(tmp_path):
    rel, live = tmp_path / "releases", tmp_path / "live"
    tags_before = subprocess.run(["git", "tag"], cwd=REAL_ROOT, capture_output=True, text=True).stdout
    (tmp_path / ".env").write_text("")
    env = {**os.environ, "CC_RELEASES": str(rel), "CC_LIVE": str(live), "CC_DATA": str(tmp_path), "CC_ENV": str(tmp_path / ".env"), "CC_LEGACY_LAUNCHD": "1"}
    r = subprocess.run([str(OPS / "deploy.sh"), "--dry-run", "HEAD"], env=env, capture_output=True, text=True, cwd=REAL_ROOT)
    assert r.returncode == 0, r.stderr
    steps = [line.split(":")[0] for line in r.stdout.splitlines() if line.startswith("== step")]
    assert steps == [f"== step {i}" for i in range(1, 12)]
    for needle in ("pytest -q -x", "git archive", "tag -a", "npm run build", "backup now", " migrate", "kickstart -k", "ai.missiondeck.web",
                   "ai.missiondeck.worker", "ai.missiondeck.tick", "ai.missiondeck.ui", "health --wait 120", "release mark", "push origin"):
        assert needle in r.stdout, needle
    assert not rel.exists() and not live.exists()
    assert subprocess.run(["git", "tag"], cwd=REAL_ROOT, capture_output=True, text=True).stdout == tags_before


def test_the_retired_launchd_scripts_refuse_without_the_legacy_switch(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "CC_LEGACY_LAUNCHD"} | {"CC_RELEASES": str(tmp_path / "r"), "CC_LIVE": str(tmp_path / "l")}
    for script in (OPS / "deploy.sh", OPS / "rollback.sh", OPS / "launchd" / "install.sh"):
        r = subprocess.run([str(script), "--dry-run", "HEAD"], env=env, capture_output=True, text=True, cwd=REAL_ROOT)
        assert r.returncode == 1 and "Retired" in r.stderr and "live.sh" in r.stderr, script
    assert not (tmp_path / "r").exists() and not (tmp_path / "l").exists()


def test_deploy_refuses_an_unknown_ref_a_missing_ref_and_skip_tests_on_a_real_deploy(tmp_path):
    env = {**os.environ, "CC_RELEASES": str(tmp_path / "r"), "CC_LIVE": str(tmp_path / "l"), "CC_LEGACY_LAUNCHD": "1"}
    run = lambda *a: subprocess.run([str(OPS / "deploy.sh"), *a], env=env, capture_output=True, cwd=REAL_ROOT).returncode  # noqa: E731
    assert run("--dry-run", "no-such-ref-xyz") != 0 and run("--dry-run") == 2 and run("--skip-tests", "HEAD") == 2
    assert not (tmp_path / "r").exists()


def test_the_scripts_parse():
    for f in ("deploy.sh", "rollback.sh"):
        assert subprocess.run(["bash", "-n", str(OPS / f)]).returncode == 0


def test_one_broken_module_costs_only_itself(tmp_path, monkeypatch):
    (tmp_path / "okmod_p1.py").write_text("LOADED = True\n")
    (tmp_path / "badmod_p1.py").write_text("def f(:\n")  # a half-saved file
    (tmp_path / "boommod_p1.py").write_text("raise RuntimeError('token sk-ant-api03-abcdefghijklmnop')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(registry, "MODULES", ("badmod_p1", "boommod_p1", "okmod_p1"))
    seen = []
    failed = registry.load(lambda stage, text: seen.append(text))
    assert set(failed) == {"badmod_p1", "boommod_p1"} and "okmod_p1" in sys.modules
    assert len(seen) == 2 and not any("sk-ant" in t for t in seen) and registry.FAILED == failed
    monkeypatch.setattr(registry, "MODULES", ("okmod_p1",))
    assert registry.load() == {}


def test_cli_imports_with_a_broken_optional_module_and_only_its_users_fail():
    code = textwrap.dedent("""
        import sys
        for m in ('cc.gmail', 'cc.brain', 'cc.youtube', 'cc.reels', 'cc.schedule'):
            sys.modules[m] = None          # as if the file were broken: importing it raises
        import cc.cli as cli
        try:
            cli.gmail.x
        except ImportError:
            print('only gmail users fail')
    """)
    r = subprocess.run([sys.executable, "-c", code], cwd=REAL_ROOT, capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REAL_ROOT)})
    assert "only gmail users fail" in r.stdout, r.stdout + r.stderr


def test_the_cli_module_pulls_in_only_core_modules_at_import():
    r = subprocess.run([sys.executable, "-c", "import sys, cc.cli; print(sorted(m for m in sys.modules if m.startswith('cc.')))"], cwd=REAL_ROOT,
                       capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(REAL_ROOT)})
    mods = set(eval(r.stdout))
    assert not {"cc.gmail", "cc.brain", "cc.youtube", "cc.schedule", "cc.llm", "cc.web"} & mods, mods


def test_tests_cannot_reach_the_live_data_folder(tmp_path):
    assert config.ROOT != REAL_ROOT and tmp_path in config.ROOT.parents
    assert tmp_path in config.db_path().parents and config.db_path() != REAL_ROOT / "data" / "cc.sqlite"
    assert tmp_path in config.env_file_path().parents and not config.env_file_path().exists()  # the real .env is not reachable
    assert (config.ROOT / "data").is_dir() and not any((config.ROOT / "data").iterdir())
    assert (config.ROOT / "apps" / "demo.yaml").is_file() and (config.ROOT / "apps").resolve() != (REAL_ROOT / "apps").resolve()
    with db.connect() as c:
        db.init_db(c)
    assert config.db_path().is_file() and not config.db_path().resolve().is_relative_to(REAL_ROOT / "data")


def test_install_waits_for_the_service_to_unload_after_bootout():
    text = (LAUNCHD / "install.sh").read_text()
    assert text.index("bootout") < text.index('launchctl print "$domain/$label" >/dev/null') < text.index("launchctl bootstrap")
    assert "sleep 0.5" in text and "sleep 2" in text and "could not bootstrap $label" in text and "set -eu" in text
    assert subprocess.run(["sh", "-n", str(LAUNCHD / "install.sh")]).returncode == 0
