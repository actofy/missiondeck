import pytest
import yaml

from cc import config


def test_apps_skips_dotted_stems(tmp_path, monkeypatch):
    (tmp_path / "apps").mkdir()
    for name in ("a.yaml", "a.pages.yaml", "a.reels.yaml", "b.yaml"):
        (tmp_path / "apps" / name).write_text("name: x\n")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    assert list(config.apps()) == ["a", "b"]


def test_real_apps_have_no_dotted_ids():
    assert "demo" in config.apps() and not [a for a in config.apps() if "." in a]


def test_new_config_keys():
    c = config.cfg()
    assert c["env_file"] == ".env" and config.env_file_path() == config.ROOT / ".env"
    assert c["extra_env_files"] == []
    assert c["local"]["enabled"] is False and c["examples_dir"] == "data/examples"
    assert config.examples_dir() == config.ROOT / "data/examples"


def test_redact_hides_secret_values_but_not_harmless_words_or_ids(conn, tmp_path, monkeypatch):
    from conftest import SECRET
    env = tmp_path / "env2"
    env.write_text(f"ANTHROPIC_API_KEY={SECRET}\nAPP_NAME=demo\nPOSTHOG_PROJECT_ID=project-12345\nDB_PASSWORD=hunter2hunter2\n")
    monkeypatch.setitem(config.cfg(), "env_file", str(env))
    out = config.redact(f"key {SECRET}, app demo, project project-12345, pw hunter2hunter2, Bearer abcdefghijklmnop")
    assert SECRET not in out and "hunter2" not in out and "abcdefghijkl" not in out
    assert "app demo" in out and "project project-12345" in out


def test_app_yaml_reads_each_time_and_has_app_yaml_checks_the_file(tmp_path, monkeypatch):
    (tmp_path / "apps").mkdir()
    monkeypatch.setattr(config, "ROOT", tmp_path)
    assert not config.has_app_yaml("a", "lanes")
    (tmp_path / "apps" / "a.lanes.yaml").write_text("active: [x]\n")
    assert config.has_app_yaml("a", "lanes") and not config.has_app_yaml("a", "market")
    assert config.app_yaml("a", "lanes") == {"active": ["x"]}
    (tmp_path / "apps" / "a.lanes.yaml").write_text("active: [y]\n")  # not cached: the loaders it replaces re-read the file
    assert config.app_yaml("a", "lanes") == {"active": ["y"]}
    with pytest.raises(OSError):
        config.app_yaml("a", "market")


def test_real_app_yaml_matches_the_old_loaders():
    import yaml
    from cc import lanes, market, pages, search
    raw_lanes = config.app_yaml("demo", "lanes")
    loaded = lanes.lcfg("demo")
    assert loaded["active"] == raw_lanes["active"]
    assert loaded["web"]["clone"] == str(config.resolve_path(raw_lanes["web"]["clone"]))
    assert config.app_yaml("demo", "market") == market.mcfg("demo")
    raw_pages = config.app_yaml("demo", "pages")
    loaded_pages = pages.pcfg("demo")
    assert loaded_pages["custom_pages"] == str(config.resolve_path(raw_pages["custom_pages"]))
    assert loaded_pages["scripts"]["release"] == str(config.resolve_path(raw_pages["scripts"]["release"]))
    assert {"python", "client_dir"} <= set(loaded_pages["scripts"])  # engine defaults layered on
    assert config.app_yaml("demo", "search") == search.scfg("demo")
    assert config.app_yaml("demo", "reels") == yaml.safe_load((config.ROOT / "apps" / "demo.reels.yaml").read_text())


def test_handoffs_and_worktrees_are_resolved_under_the_data_folder(conn, tmp_path):
    assert config.handoffs_dir() == (tmp_path / "handoffs").resolve()
    assert config.worktrees_dir() == (tmp_path / "worktrees").resolve()


def test_data_folder_symlink_is_resolved(conn, tmp_path, monkeypatch):
    real = tmp_path / "shared"
    real.mkdir()
    link = tmp_path / "release" / "data"
    link.parent.mkdir()
    link.symlink_to(real)
    monkeypatch.setitem(config.cfg(), "db_path", str(link / "cc.sqlite"))
    assert config.data_dir() == link  # as written
    assert config.handoffs_dir() == real.resolve() / "handoffs" and config.worktrees_dir() == real.resolve() / "worktrees"


def test_cc_config_lays_a_second_file_over_config_yaml(tmp_path, monkeypatch):
    """The container sandbox's overlay: its own database, port and keys; a nested setting merges key by key; the cached dict is untouched."""
    over = tmp_path / "sandbox.yaml"
    over.write_text("db_path: /data/cc.sqlite\nport: 3540\nenv_file: /data/sandbox.env\nstores: {key_dirs: [/data/keys]}\n")
    monkeypatch.setenv("CC_CONFIG", str(over))
    c = config.cfg.__wrapped__()
    base = yaml.safe_load((config.ROOT / "config.yaml").read_text())  # read afresh: the cached dict may hold keys code added at run time
    assert (c["db_path"], c["port"], c["env_file"]) == ("/data/cc.sqlite", 3540, "/data/sandbox.env")
    assert c["stores"]["key_dirs"] == ["/data/keys"] and set(c["stores"]) == set(base["stores"])  # the rest of stores kept
    assert c["models"] == base["models"] and base["port"] == 3440
    over.write_text("- not a mapping\n")
    with pytest.raises(ValueError, match="not a mapping"):
        config.cfg.__wrapped__()
    monkeypatch.delenv("CC_CONFIG")
    assert config.cfg.__wrapped__() == base


def test_the_sandbox_overlay_keeps_every_write_out_of_the_repo(monkeypatch):
    monkeypatch.setenv("CC_CONFIG", str(config.ROOT / "ops" / "container" / "sandbox.yaml"))
    c = config.cfg.__wrapped__()
    for key in ("db_path", "env_file", "examples_dir"):
        assert c[key].startswith("/data/"), key
    assert c["extra_env_files"] == [] and c["stores"]["key_dirs"] == []


def test_each_workspace_names_its_own_prompts(monkeypatch):
    """No workspace's prompt is named in code: the default space is the workspace's own, and its file can move or name each prompt."""
    files = {"acme": {"name": "Acme"}, "moved": {"prompts": {"space": "teams/moved/prompts/"}},
             "named": {"prompts": {"space": "teams/named", "reel-still": "shared/reel-writer.md"}}, "bad": {"prompts": ["reel-still"]}}
    monkeypatch.setattr(config, "apps", lambda: files)
    assert config.prompt_name("acme", "reel-still") == "projects/acme/command-center/reel-still.md"
    assert config.prompt_name("moved", "reel-judge") == "teams/moved/prompts/reel-judge.md"
    assert config.prompt_name("named", "reel-still") == "shared/reel-writer.md" and config.prompt_name("named", "reel-judge") == "teams/named/reel-judge.md"
    assert config.prompt_name("unknown", "reel-still") == "projects/unknown/command-center/reel-still.md"
    for app, key in (("bad", "reel-still"), ("", "reel-still"), ("acme", "../up"), ("acme", "Reel Still")):
        with pytest.raises(ValueError):
            config.prompt_name(app, key)
    from cc import prompt_catalog, units
    assert units.SCRIPT_PROMPT not in config.prompt_name("acme", units.SCRIPT_PROMPT).split("/")[:-1]
    names = {row[0] for row in prompt_catalog.named("acme")}
    assert {"projects/acme/command-center/reel-still.md", "projects/acme/command-center/reel-judge.md"} <= names
    assert not any(n in names for n in (units.SCRIPT_PROMPT, units.JUDGE_PROMPT))
