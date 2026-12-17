"""PATH under launchd (REVIEW R9)."""
import shutil
import subprocess
from pathlib import Path

import pytest

from cc import cli, connections, envpath


def test_ensure_adds_tool_folders_in_front_and_keeps_the_rest(tmp_path, monkeypatch):
    nvm = tmp_path / ".nvm/versions/node/v24.16.0/bin"
    nvm.mkdir(parents=True)
    brew = tmp_path / "brew"
    brew.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(envpath, "TOOL_DIRS", (str(brew),))
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}
    out = envpath.ensure(env).split(":")
    assert out[0] == str(nvm) and out[1] == str(brew) and out[-1] == "/sbin" and out.count("/usr/bin") == 1


def test_a_real_binary_is_found_with_launchds_short_path(monkeypatch):
    """One real-binary check (REVIEW R13): not a mocked lookup. Skipped on a machine without ffmpeg."""
    here = shutil.which("ffmpeg") or next((str(Path(d) / "ffmpeg") for d in envpath.wanted() if (Path(d) / "ffmpeg").is_file()), None)
    if not here:
        pytest.skip("no ffmpeg on this machine")
    monkeypatch.setenv("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
    envpath.ensure()
    assert shutil.which("ffmpeg") and subprocess.run(["ffmpeg", "-version"], capture_output=True).returncode == 0
    assert connections.find_tool("ffmpeg")


def test_every_plist_carries_the_same_path_with_node_first():
    plists = sorted((Path(cli.__file__).parent.parent / "ops/launchd").glob("*.plist"))
    assert len(plists) >= 4
    paths = set()
    for p in plists:
        text = p.read_text()
        assert "<key>PATH</key>" in text, p.name
        paths.add(text.split("<key>PATH</key><string>")[1].split("</string>")[0])
    assert len(paths) == 1 and next(iter(paths)).split(":")[0].endswith("/node/v24.16.0/bin") and "/opt/homebrew/bin" in next(iter(paths))


def test_install_script_and_readme_describe_the_four_services():  # REVIEW R16
    root = Path(cli.__file__).parent.parent
    install, uninstall, readme = (root / "ops/launchd/install.sh").read_text(), (root / "ops/launchd/uninstall.sh").read_text(), (root / "README.md").read_text()
    for name in ("web", "worker", "tick", "ui"):
        assert f"ai.missiondeck.{name}" in "".join(p.name for p in (root / "ops/launchd").glob("*.plist"))
        assert f"`{name}`" in readme.split("Four services run from")[1].split("`cc tick` runs every 15 minutes")[0]
    assert "for name in web worker tick ui" in install and "for name in web worker tick ui" in uninstall
    assert "web, worker, tick and ui" in readme and "~/cc-live" in readme
