"""The sandbox of the agent's checks and of the Claude process (REVIEW R37). Real `sandbox-exec` on small scripts: no model, no network, no spend."""
import os
import shutil
import socket
import subprocess
import sys
import textwrap
import threading
import uuid
from pathlib import Path

import pytest

from cc import config, sandbox

pytestmark = pytest.mark.skipif(not sandbox.available(), reason="needs macOS sandbox-exec")

PROBE = textwrap.dedent("""
    import json, os, socket, sys
    out = {}
    def attempt(name, fn):
        try:
            fn(); out[name] = "allowed"
        except Exception as e:
            out[name] = type(e).__name__
    port = int(os.environ.get("PROBE_PORT", "0"))
    def connect():
        s = socket.create_connection(("127.0.0.1", port), timeout=3); s.close()
    attempt("net", connect)
    attempt("read_secret", lambda: open(sys.argv[1]).read())
    attempt("read_env_file", lambda: open(sys.argv[2]).read())
    attempt("write_outside", lambda: open(sys.argv[3], "w").write("x"))
    attempt("write_worktree", lambda: open("inside.txt", "w").write("x"))
    attempt("write_temp", lambda: open(os.path.join(os.environ["TMPDIR"], "t.txt"), "w").write("x"))
    out["env"] = sorted(k for k in os.environ if k in ("SSH_AUTH_SOCK", "GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "POSTIZ_API_KEY"))
    out["home"] = os.environ["HOME"]
    print(json.dumps(out))
""")


@pytest.fixture
def listener():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    def accept():
        try:
            for _ in range(5):
                srv.accept()
        except OSError:
            pass
    threading.Thread(target=accept, daemon=True).start()
    yield srv.getsockname()[1]
    srv.close()


@pytest.fixture
def world(tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    wt.mkdir()
    keys = tmp_path / "fake-home" / ".ssh"
    keys.mkdir(parents=True)
    (keys / "id_ed25519").write_text("PRIVATE KEY")
    (tmp_path / "script.py").write_text(PROBE)
    envfile = wt / ".env"
    envfile.write_text("SECRET=1\n")
    outside = Path.home() / f".cc-sandbox-probe-{uuid.uuid4().hex}"  # under the real home, which is not writable inside the sandbox
    monkeypatch.setattr(sandbox, "secret_paths", lambda: [str(keys.resolve())])
    yield {"wt": wt, "secret": str(keys / "id_ed25519"), "env": str(envfile), "outside": str(outside), "script": str(tmp_path / "script.py")}
    outside.unlink(missing_ok=True)


def run_probe(world, listener, **kw):
    env = {**os.environ, "PROBE_PORT": str(listener), "SSH_AUTH_SOCK": "/tmp/x.sock", "GH_TOKEN": "ghp_x", "ANTHROPIC_API_KEY": "sk-x", "TMPDIR": str(world["wt"])}
    with sandbox.home() as h:
        env2 = {**sandbox.clean_env(h), "PROBE_PORT": str(listener)}
        r = subprocess.run(sandbox.wrap([sys.executable, world["script"], world["secret"], world["env"], world["outside"]], world["wt"], **kw), cwd=world["wt"], capture_output=True,
                           text=True, env=env2, timeout=60)
    assert r.returncode == 0, r.stderr
    import json
    out = json.loads(r.stdout.strip().splitlines()[-1])
    out["parent_env_had_secrets"] = bool(env["GH_TOKEN"])
    return out


def test_a_check_script_cannot_read_keys_reach_the_network_or_write_outside_its_worktree(world, listener):
    out = run_probe(world, listener, net="none")
    assert out["net"] != "allowed"                       # not even the loopback
    assert out["read_secret"] == "PermissionError"       # the fake ~/.ssh
    assert out["read_env_file"] == "PermissionError"     # a .env file, even inside the worktree
    assert out["write_outside"] == "PermissionError"     # the real home
    assert out["write_worktree"] == "allowed" and out["write_temp"] == "allowed"
    assert out["env"] == [] and out["home"] != str(Path.home())


def test_the_claude_profile_allows_the_web_only_on_its_ports(world, listener):
    assert run_probe(world, listener, net="web", ports=(listener,))["net"] == "allowed"
    assert run_probe(world, listener, net="web", ports=(443,))["net"] != "allowed"
    assert run_probe(world, listener, net="web", ports=(listener,))["read_secret"] == "PermissionError"


def test_the_default_deny_list_covers_the_owners_keys_and_our_own_secrets():
    paths = sandbox.secret_paths()
    home = str(Path.home().resolve())
    for p in (".ssh", ".config/gh", ".gnupg", ".aws", "Library/Keychains", ".claude", "Documents/ops-hq"):
        assert os.path.realpath(os.path.join(home, p)) in paths, p
    assert os.path.realpath(config.ROOT / "data") in paths
    prof = sandbox.profile("/tmp/wt")
    assert "(deny network*)" in prof and "(deny file-write*)" in prof and "web\\.token" in prof and ".ssh" in prof


def test_the_real_ssh_folder_is_unreadable_inside_a_check(tmp_path):
    ssh = Path.home() / ".ssh"
    if not ssh.exists():
        pytest.skip("no ~/.ssh on this machine")
    r = subprocess.run(sandbox.wrap(["/bin/ls", str(ssh)], tmp_path), capture_output=True, text=True, timeout=30)
    assert r.returncode != 0 and "not permitted" in r.stderr.lower()


def test_clean_env_has_no_agent_socket_no_tokens_and_a_throwaway_home(monkeypatch):
    for k, v in {"SSH_AUTH_SOCK": "/s", "GH_TOKEN": "t", "GITHUB_TOKEN": "t", "OPENAI_API_KEY": "k", "POSTIZ_API_KEY": "k", "AWS_SECRET_ACCESS_KEY": "k"}.items():
        monkeypatch.setenv(k, v)
    with sandbox.home() as h:
        env = sandbox.clean_env(h)
        assert Path(env["HOME"]) == h and h.exists() and env["TMPDIR"].startswith(str(h))
    assert not h.exists()
    assert not [k for k in env if k in ("SSH_AUTH_SOCK", "GH_TOKEN", "GITHUB_TOKEN", "OPENAI_API_KEY", "POSTIZ_API_KEY", "AWS_SECRET_ACCESS_KEY") or "TOKEN" in k or "SECRET" in k]
    assert env["GIT_CONFIG_GLOBAL"] == "/dev/null" and env["GIT_TERMINAL_PROMPT"] == "0"


def test_a_missing_sandbox_stops_the_run_it_never_runs_unsandboxed(monkeypatch, tmp_path):
    monkeypatch.setattr(sandbox, "SANDBOX_EXEC", str(tmp_path / "nope"))
    with pytest.raises(sandbox.Unavailable):
        sandbox.run_checked("true", tmp_path, timeout=5)


# ---- toolchains per job, caches never writable, git in linked worktrees (R37 follow-up) ----------------------------------------

def test_no_real_cache_is_in_the_writable_list_but_the_real_ones_stay_readable():
    prof = sandbox.profile("/tmp/x-wt")
    write = next(ln for ln in prof.splitlines() if ln.startswith("(allow file-write* (subpath"))
    for cache in ("~/.npm", "~/.pub-cache", "~/.cache", "~/.gradle", "~/Library/Caches/pip"):
        assert f'(subpath "{sandbox._real(cache)}")' not in write
    assert f'(subpath "{sandbox._real("~/.pub-cache")}")' in next(ln for ln in prof.splitlines() if ln.startswith("(allow file-read* "))


def test_toolchains_clone_into_a_job_folder_point_the_env_at_it_and_delete_it(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".npm").mkdir(parents=True)
    (home / ".npm" / "pkg").write_text("cached")
    (home / ".pub-cache").mkdir()
    sdk = tmp_path / "sdk"
    (sdk / "bin").mkdir(parents=True)
    (sdk / "bin" / "flutter").write_text("#!/bin/sh\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(sandbox, "flutter_sdk", lambda: sdk)
    with sandbox.toolchains("flutter analyze && npm run x") as tc:
        root = Path(tc.root)
        env = sandbox.clean_env(tmp_path / "h")
        assert env["PUB_CACHE"] == sandbox._real(root / "pub-cache") and env["FLUTTER_ROOT"] == sandbox._real(root / "flutter")
        assert env["npm_config_cache"] == sandbox._real(root / "npm") and env["PATH"].startswith(sandbox._real(root / "flutter" / "bin"))
        assert (root / "npm" / "pkg").read_text() == "cached" and (root / "flutter" / "bin" / "flutter").exists()
        assert sandbox._real(root) in sandbox.profile(tmp_path / "wt")  # writable for the job
        assert "PUB_CACHE" not in sandbox.clean_env(tmp_path / "h", cache_env=False)  # the Claude process gets none of it
    assert not root.exists() and sandbox.ACTIVE.get() is None
    assert "PUB_CACHE" not in sandbox.clean_env(tmp_path / "h")


def test_a_command_that_needs_no_toolchain_gets_no_clones():
    with sandbox.toolchains(".venv/bin/pytest -q") as tc:
        assert tc is None


def test_a_failed_clone_raises_and_leaves_nothing_and_never_uses_the_real_cache(tmp_path, monkeypatch):
    (tmp_path / ".npm").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(sandbox, "_clone", lambda src, dst: (_ for _ in ()).throw(sandbox.CloneFailed("no space")))
    made = []
    real_mkdtemp = sandbox.tempfile.mkdtemp
    monkeypatch.setattr(sandbox.tempfile, "mkdtemp", lambda **kw: made.append(real_mkdtemp(**kw)) or made[-1])
    with pytest.raises(sandbox.CloneFailed):
        with sandbox.toolchains("npm run lint"):
            pytest.fail("the body must not run")
    assert made and not Path(made[0]).exists() and sandbox.ACTIVE.get() is None
    assert "npm_config_cache" not in sandbox.clean_env(tmp_path / "h")


def test_git_works_in_a_linked_worktree_whose_repo_is_in_a_denied_folder_and_files_beside_dot_git_stay_hidden(tmp_path, monkeypatch):
    base = Path(sandbox.real_home()) / f".cc-test-gitrepo-{uuid.uuid4().hex[:8]}"
    repo, linked = base / "repo", tmp_path / "linked"
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    try:
        repo.mkdir(parents=True)
        (repo / "a.txt").write_text("one\n")
        (repo / "beside.txt").write_text("hidden\n")
        for args in (["init", "-q", "-b", "main"], ["add", "a.txt"], ["commit", "-q", "-m", "i"], ["worktree", "add", "-q", "-b", "cc/t", str(linked)]):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)
        (linked / "a.txt").write_text("two\n")
        assert sandbox.git_readable(linked) == [sandbox._real(repo / ".git")]
        assert "a.txt" in sandbox.run_checked(["git", "status", "--short"], linked, timeout=60).stdout
        assert "+two" in sandbox.run_checked(["git", "diff"], linked, timeout=60).stdout
        r = sandbox.run_checked(["/bin/cat", str(repo / "beside.txt")], linked, timeout=60)
        assert r.returncode != 0 and "hidden" not in r.stdout
        w = sandbox.run_checked(["/bin/sh", "-c", f"echo x > {repo}/.git/planted"], linked, timeout=60)  # read only, never writable
        assert w.returncode != 0 and not (repo / ".git" / "planted").exists()
        assert not sandbox.git_readable(tmp_path)  # not a repo: nothing added
    finally:
        shutil.rmtree(base, ignore_errors=True)


def test_the_real_caches_cannot_be_written_under_the_profile(tmp_path):
    target = Path.home() / ".npm" / f".cc-test-write-{uuid.uuid4().hex[:8]}"
    if not target.parent.is_dir():
        pytest.skip("no ~/.npm here")
    try:
        r = sandbox.run_checked(["/bin/sh", "-c", f"echo x > {target}"], tmp_path, timeout=60)
        assert r.returncode != 0 and not target.exists()
    finally:
        target.unlink(missing_ok=True)
