import json

from cc import config, connections, db

REAL_HAS_KEY = connections._has_key  # the conftest says every key is there; these tests look at the real lookup
REAL_OLLAMA_TAGS = connections.ollama_tags


def by_id(conn):
    return {r["id"]: r for r in connections.listing(conn)}


def test_a_key_is_found_by_name_and_its_value_is_never_returned(conn, tmp_path, monkeypatch):
    env = tmp_path / "env"
    env.write_text("ANTHROPIC_API_KEY=sk-ant-test-0123456789abcdef\nPOSTIZ_API_KEY=postiz-secret-value\nAPPLE_ADS_CLIENT_ID=abc\n")
    monkeypatch.setitem(config.cfg(), "env_file", str(env))
    monkeypatch.setattr(connections, "ollama_tags", lambda: [])
    monkeypatch.setattr(connections, "_has_key", REAL_HAS_KEY)
    rows = by_id(conn)
    assert rows["POSTIZ_API_KEY"]["state"] in ("live", "idle") and rows["APIFY_TOKEN"]["state"] == "missing"
    assert rows["APIFY_TOKEN"]["note"] == "no APIFY_TOKEN saved" and rows["APPLE_ADS_CLIENT_ID"]["state"] != "missing" and rows["APPLE_ADS_KEY_ID"]["state"] == "missing"
    dump = json.dumps(connections.listing(conn))
    assert "postiz-secret-value" not in dump and "sk-ant-test" not in dump
    assert {r["kind"] for r in rows.values()} <= {"model", "local model", "tool", "key", "sign-in"}
    assert {"id", "name", "kind", "check", "state", "note", "fix", "used_by"} == set(rows["ffmpeg"])


def test_a_tool_is_found_on_the_path(conn, monkeypatch):
    monkeypatch.setattr(connections, "ollama_tags", lambda: None)
    monkeypatch.setattr(connections, "_which", lambda name: "/bin/x" if name == "ffmpeg" else None)
    rows = by_id(conn)
    assert rows["ffmpeg"]["state"] == "live" and rows["ffmpeg"]["used_by"]
    assert rows["yt-dlp"]["state"] == "missing" and rows["yt-dlp"]["note"] == "not installed, free" and rows["yt-dlp"]["fix"] == "Install it: brew install yt-dlp."


def test_local_models_follow_ollama_and_the_local_switch(conn, monkeypatch):
    monkeypatch.setattr(connections, "ollama_tags", lambda: ["gemma4:31b"])
    monkeypatch.setitem(config.cfg()["local"], "enabled", False)
    rows = by_id(conn)
    assert rows["local:gemma4:31b"]["state"] == "locked" and "local.enabled" in rows["local:gemma4:31b"]["note"]
    monkeypatch.setitem(config.cfg()["local"], "enabled", True)
    assert by_id(conn)["local:gemma4:31b"]["state"] == "idle"  # there, and no template uses it yet
    monkeypatch.setattr(connections, "ollama_tags", lambda: None)  # Ollama is not running: the model the apps name is missing, with the reason
    rows = by_id(conn)
    assert rows["local:gemma4:31b"]["state"] == "missing" and rows["local:gemma4:31b"]["note"] == "Ollama is not running"


def test_ollama_is_asked_on_the_server_the_local_setting_names_so_the_container_reaches_this_mac(monkeypatch):
    asked = []

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self, *a): return json.dumps({"models": [{"name": "gemma4:31b"}]}).encode()

    monkeypatch.setattr(connections.urllib.request, "urlopen", lambda url, timeout: asked.append(url) or R())
    monkeypatch.setitem(config.cfg()["local"], "url", "http://host.docker.internal:11434/v1")
    assert connections._ollama_probe() == (True, ["gemma4:31b"]) and asked == ["http://host.docker.internal:11434/api/tags"]
    monkeypatch.setitem(config.cfg()["local"], "url", "")  # no address: not reachable, no crash
    monkeypatch.setattr(connections.urllib.request, "urlopen", lambda url, timeout: (_ for _ in ()).throw(ValueError(url)))
    monkeypatch.setattr(connections, "_which", lambda name: None)
    assert connections._ollama_probe() == (False, None)


def test_ollama_list_is_kept_for_a_minute_and_a_failure_is_none(monkeypatch):
    calls = []

    class R:
        returncode, stdout = 0, "NAME ID SIZE MODIFIED\ngemma4:31b abc 19 GB now\nqwen2.5vl:7b def 5 GB now\n"

    ollama_tags = REAL_OLLAMA_TAGS
    monkeypatch.setattr(connections.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("no api")))  # the binary is the fallback under test
    monkeypatch.setattr(connections, "ollama_tags", ollama_tags)
    monkeypatch.setattr(connections, "_which", lambda name: "/bin/ollama")
    monkeypatch.setattr(connections.subprocess, "run", lambda *a, **k: calls.append(1) or R())
    monkeypatch.setitem(connections._OLLAMA, "at", 0.0)
    assert connections.ollama_tags() == ["gemma4:31b", "qwen2.5vl:7b"] and connections.ollama_tags() and len(calls) == 1
    monkeypatch.setitem(connections._OLLAMA, "at", 0.0)
    R.returncode = 1  # the server is not running
    assert connections.ollama_tags() is None
    monkeypatch.setitem(connections._OLLAMA, "at", 0.0)
    monkeypatch.setattr(connections, "_which", lambda name: None)
    assert connections.ollama_tags() is None
    monkeypatch.setitem(connections._OLLAMA, "at", 0.0)


def test_a_sign_in_is_a_token_file(conn, tmp_path, monkeypatch):
    from cc import youtube
    monkeypatch.setattr(connections, "ollama_tags", lambda: [])
    monkeypatch.setattr(youtube, "token_path", lambda: tmp_path / "yt.json")
    assert by_id(conn)["signin:youtube"]["state"] == "missing" and "cc youtube auth" in by_id(conn)["signin:youtube"]["note"]
    (tmp_path / "yt.json").write_text("{}")
    assert by_id(conn)["signin:youtube"]["state"] == "live"


def test_what_a_template_needs_follows_its_roles_and_overrides():
    assert ("claude-sonnet-5-5",) in connections.needs("reels.daily") and ("ffmpeg",) in connections.needs("reels.daily")
    assert ("local:gemma4:31b",) in connections.needs("reels.daily", {"models": {"worker": "local:gemma4:31b"}})
    assert ("CARTESIA_API_KEY",) in connections.needs("studio.reel")  # one voice, no stand-in
    assert connections.needs("decision") == [] and connections.needs(None) == []
    assert not db.iso() == ""  # keep the db import honest


def test_tools_are_found_in_the_newest_nvm_node(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(connections.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(connections.shutil, "which", lambda n: None)
    for v in ("v9.9.0", "v24.16.0", "v22.1.0"):
        b = tmp_path / ".nvm" / "versions" / "node" / v / "bin"
        b.mkdir(parents=True)
        (b / "npm").write_text("#!/bin/sh\n")
        (b / "npm").chmod(0o755)
    assert connections.nvm_bin() == str(tmp_path / ".nvm/versions/node/v24.16.0/bin")
    assert connections.find_tool("npm") == str(tmp_path / ".nvm/versions/node/v24.16.0/bin/npm")
    from cc import agent
    assert str(tmp_path / ".nvm/versions/node/v24.16.0/bin") in agent.env_for(claude=False)["PATH"].split(os.pathsep)
