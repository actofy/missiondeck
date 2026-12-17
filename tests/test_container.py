"""cc/container.py: the container's mounts come from the settings (the user's config and env file, each workspace's documents), never from code."""
from cc import cli, config, container


HOME = "/Users/me"  # nothing is read from these paths or made there: the mounts are worked out from the settings alone
REPO = "/Users/me/code/command-center"


def setup(tmp_path, monkeypatch, env: dict | None = None, docs=None):
    home = HOME
    monkeypatch.setenv("HOME", HOME)
    monkeypatch.setenv("CC_HOST_ROOT", REPO)
    cfg = config.cfg()
    monkeypatch.setitem(cfg, "env_file", ".env")
    monkeypatch.setitem(cfg, "extra_env_files", ["~/.config/cc/more.env"])
    monkeypatch.setattr(config, "_env_pairs", lambda: dict(env or {}))
    monkeypatch.setitem(cfg, "drive_root", "/Volumes/Files")
    monkeypatch.setitem(cfg, "prompts_tools", "/Volumes/Files/prompts/tools")
    monkeypatch.setitem(cfg, "stores", {**cfg.get("stores", {}), "key_dirs": ["~/work/keys"]})
    monkeypatch.setitem(cfg, "backup", {"dirs": ["/Volumes/Files/backup/cc", "~/Cloud/backups", "~/Library/Mobile Documents/com~apple~CloudDocs/backups"],
                                        "keep": 14})
    monkeypatch.setattr(container, "workspace_docs", lambda: docs or {})
    return home


def by_target(found):
    return {m["target"]: m for m in found["mounts"]}


def test_every_mount_comes_from_a_setting_at_the_same_path_with_home_expanded(conn, tmp_path, monkeypatch):
    home = setup(tmp_path, monkeypatch, env={"ASC_KEY_PATH": "~/secrets/asc.p8", "YOUTUBE_TOKEN_PATH": "~/tokens/yt.json", "API_KEY": "not-a-path"})
    found = container.mounts()
    m = by_target(found)
    assert m["/Volumes/Files"]["write"] is False and m["/Volumes/Files"]["path"] == "/Volumes/Files"
    assert "/Volumes/Files/prompts/tools" not in m  # inside the files folder, already mounted
    assert m["/Volumes/Files/backup/cc"]["write"] is True  # a backup folder is written to, even inside a read-only folder
    assert m[f"{home}/work/keys"]["write"] is False and m[f"{home}/Cloud/backups"]["write"] is True
    skipped = {s["path"]: s["reason"] for s in found["skipped"]}
    assert "cloud-synced" in skipped[f"{home}/Library/Mobile Documents/com~apple~CloudDocs/backups"] and not any("Mobile Documents" in t for t in m)
    assert m[f"{home}/secrets/asc.p8"]["write"] is False
    assert m[f"{home}/tokens"]["write"] is True  # a token's folder: the token is rewritten when it refreshes
    assert m[f"{home}/.config/command-center"]["write"] is True  # the default sign-in token folder (console, gmail)
    assert m["/app/.env"] == {"path": f"{REPO}/.env", "target": "/app/.env", "write": False, "why": "env file (keys by name)"}  # the repo's, under /app
    assert m[f"{home}/.config/cc/more.env"]["write"] is False
    assert not any("not-a-path" in t for t in m)


def test_a_relative_path_is_the_repos_and_mounts_under_app(conn, tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, env={"PLAY_JSON_KEY_PATH": "keys/play.json"})
    m = by_target(container.mounts())
    assert m["/app/keys/play.json"] == {"path": f"{REPO}/keys/play.json", "target": "/app/keys/play.json", "write": False,
                                        "why": ".env PLAY_JSON_KEY_PATH"}


def test_workspace_folders_are_mounted_read_only_and_system_or_home_folders_never(conn, tmp_path, monkeypatch):
    home = setup(tmp_path, monkeypatch, docs={("shop", "main"): {"repos": [{"path": "~/work/shop"}], "web": {"clone": "/srv/site"},
                                                                  "notes": "/queue", "all": "~/"}})
    found = container.mounts()
    m = by_target(found)
    assert m[f"{home}/work/shop"]["write"] is False and m[f"{home}/work/shop"]["why"] == "workspace shop main: repos.0.path"
    skipped = {s["path"]: s["reason"] for s in found["skipped"]}
    assert "system or container" in skipped["/srv/site"] and "system or container" in skipped["/queue"]
    assert "home folder" in skipped[str(home)]
    assert not any(t in ("/srv/site", "/queue", str(home)) for t in m)


def test_cpp_sources_are_read_only_and_the_studio_database_is_not_a_host_mount(conn, tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch)
    monkeypatch.setitem(config.cfg(), "cpp", {"source_root": "/Users/me/designs/ios-store-assets", "catalog": "/Users/me/designs/catalog.json",
                                              "manager_data": "/Users/me/designs/ios-store-assets/cpp-manager/data", "data_dir": "/data/cpp"})
    found = container.mounts()
    m = by_target(found)
    assert m["/Users/me/designs/ios-store-assets"]["write"] is False
    assert "/Users/me/designs/ios-store-assets/cpp-manager/data" not in m  # already inside the source root
    assert m["/Users/me/designs/catalog.json"]["write"] is False
    assert "/data/cpp" not in m and not any(row["target"] == "/data/cpp" for row in found["mounts"])


def test_the_posting_folder_is_written_to_inside_a_read_only_drive_and_nothing_else_there_is(conn, tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, docs={("shop", "reels"): {"store_root": "/Volumes/Files/store", "week_dir": "social/posts",
                                                           "schedule_script": "social/schedule.mjs", "claims_scan": "/Volumes/Files/store/scan.py"}})
    m = by_target(container.mounts())
    assert m["/Volumes/Files"]["write"] is False  # the drive stays read-only
    assert m["/Volumes/Files/store/social/posts"] == {"path": "/Volumes/Files/store/social/posts", "target": "/Volumes/Files/store/social/posts",
                                                      "write": True, "why": "workspace shop reels: booking (store_root/week_dir)"}
    assert "/Volumes/Files/store" not in m and "/Volumes/Files/store/scan.py" not in m  # read through the drive's own mount


def test_the_same_folder_asked_twice_is_one_mount_written_to_if_either_writes():
    out = container._collapse([{"path": "/Users/me/a", "target": "/Users/me/a", "write": False, "why": "x"},
                               {"path": "/Users/me/a", "target": "/Users/me/a", "write": True, "why": "y"},
                               {"path": "/Users/me/a/b", "target": "/Users/me/a/b", "write": True, "why": "z"}])
    assert out == [{"path": "/Users/me/a", "target": "/Users/me/a", "write": True, "why": "x; y"}]


def test_the_command_prints_one_line_per_mount(conn, tmp_path, monkeypatch, capsys):
    setup(tmp_path, monkeypatch)
    cli.main(["container", "mounts"])
    rows = [r.split("\t") for r in capsys.readouterr().out.strip().splitlines()]
    assert all(len(r) == 4 and r[0] in ("ro", "rw", "skip") for r in rows)
    assert ["ro", "/Volumes/Files", "/Volumes/Files", "drive_root (the files folder)"] in rows
