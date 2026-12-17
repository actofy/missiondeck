"""Workspace settings in the database: saved documents win over the seed files, every save is a version, and code reads them through config."""
import pytest

from cc import config, identity, workspaces


@pytest.fixture
def seeds(tmp_path, monkeypatch):
    """A seed folder of our own, so a test never depends on the repo's apps/*.yaml."""
    root = tmp_path / "seeded"
    (root / "apps").mkdir(parents=True)
    (root / "apps" / "acme.yaml").write_text("name: Acme\nids: {app_store_id: '1'}\nprompts: {space: acme/prompts}\n")
    (root / "apps" / "acme.market.yaml").write_text("max_usd: 1\n")
    monkeypatch.setattr(config, "ROOT", root)
    return root / "apps"


def test_a_seed_file_is_read_until_the_workspace_is_saved(conn, seeds):
    assert config.apps()["acme"]["name"] == "Acme"
    assert workspaces.doc(conn, "acme", "main")["source"] == "file"
    saved = workspaces.save(conn, "acme", "main", {"name": "Acme Two", "ids": {"app_store_id": "2"}}, note="renamed")
    assert saved["source"] == "saved" and saved["version"] == 1
    assert config.apps()["acme"]["name"] == "Acme Two"
    assert identity.row(conn, "acme")["name"] == "Acme Two"
    (seeds / "acme.yaml").write_text("name: Changed File\n")
    assert config.apps()["acme"]["name"] == "Acme Two"  # the database wins once saved


def test_helper_documents_and_prompt_names_come_from_the_database(conn, seeds):
    assert config.app_yaml("acme", "market") == {"max_usd": 1}
    workspaces.save(conn, "acme", "market", {"max_usd": 3})
    assert config.app_yaml("acme", "market") == {"max_usd": 3} and config.has_app_yaml("acme", "market")
    assert not config.has_app_yaml("acme", "reels")
    workspaces.save(conn, "acme", "main", {"name": "Acme", "prompts": {"space": "elsewhere"}})
    assert config.prompt_name("acme", "reel-still") == "elsewhere/reel-still.md"


def test_every_save_is_a_version_and_an_old_one_comes_back(conn, seeds):
    workspaces.save(conn, "acme", "main", {"name": "One"})
    workspaces.save(conn, "acme", "main", {"name": "Two"})
    assert workspaces.save(conn, "acme", "main", {"name": "Two"})["version"] == 2  # unchanged: no new version
    back = workspaces.revert(conn, "acme", "main", 1)
    assert back["version"] == 3 and back["body"] == {"name": "One"} and back["note"] == "back to version 1"
    assert [h["version"] for h in workspaces.history(conn, "acme", "main")] == [3, 2, 1]


def test_import_copies_each_seed_once_and_never_over_a_saved_part(conn, seeds):
    made = workspaces.import_files(conn)
    assert {(m["app"], m["part"]) for m in made} == {("acme", "main"), ("acme", "market")}
    workspaces.save(conn, "acme", "market", {"max_usd": 9})
    assert workspaces.import_files(conn) == []
    assert config.app_yaml("acme", "market") == {"max_usd": 9}
    listed = {w["app"]: w for w in workspaces.listing(conn)}
    assert listed["acme"]["parts"]["market"] == {"source": "saved", "version": 2}


def test_bad_settings_are_refused(conn, seeds):
    with pytest.raises(ValueError, match="name"):
        workspaces.save(conn, "acme", "main", {"ids": {}})
    with pytest.raises(ValueError, match="environment variable"):
        workspaces.save(conn, "acme", "main", {"name": "Acme", "credential_keys": {"openai": "sk-live key"}})
    with pytest.raises(ValueError, match="no 'secrets'"):
        workspaces.save(conn, "acme", "secrets", {})
    with pytest.raises(ValueError, match="kind"):
        workspaces.save(conn, "acme", "main", {"name": "Acme", "kind": "newsletter"})
    with pytest.raises(KeyError):
        workspaces.save(conn, "ghost", "market", {"max_usd": 1})  # a helper needs its workspace first


def test_a_new_workspace_lives_only_in_the_database(conn, seeds):
    workspaces.create(conn, "beta", {"name": "Beta"}, {"lanes": {"active": []}})
    assert config.apps()["beta"] == {"name": "Beta"} and config.app_yaml("beta", "lanes") == {"active": []}
    assert not (seeds / "beta.yaml").exists()
    with pytest.raises(ValueError, match="already exists"):
        workspaces.create(conn, "acme", {"name": "Acme"})


def test_the_api_lists_saves_and_reverts_a_workspace(conn, seeds):
    from fastapi.testclient import TestClient
    from cc.web import create_app
    c = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    h = {"X-CC-Token": (config.db_path().parent / "web.token").read_text().strip()}
    listed = c.get("/api/v1/workspaces").json()
    assert "acme" in {w["app"] for w in listed["workspaces"]} and "main" in listed["parts"]
    assert c.post("/api/workspaces/import", json={"app": "acme"}, headers=h).json()["imported"] == [{"app": "acme", "part": "main"}, {"app": "acme", "part": "market"}]
    saved = c.post("/api/workspaces/acme/main", json={"body": {"name": "Acme New"}, "note": "rename"}, headers=h).json()
    assert saved["doc"]["version"] == 2 and config.apps()["acme"]["name"] == "Acme New"
    got = c.get("/api/v1/workspaces/acme/main").json()
    assert [h["version"] for h in got["history"]] == [2, 1]
    assert c.get("/api/v1/workspaces/acme/main/1").json()["body"]["name"] == "Acme"
    assert c.post("/api/workspaces/acme/main/revert", json={"version": 1}, headers=h).json()["doc"]["body"]["name"] == "Acme"
    assert c.post("/api/workspaces/acme/main", json={"body": {"ids": {}}}, headers=h).status_code == 409
    assert c.post("/api/workspaces/acme/nope", json={"body": {}}, headers=h).status_code == 409
    assert c.get("/api/v1/workspaces/ghost/main").status_code == 404


def test_paths_are_checked_and_a_stale_save_is_refused(conn, seeds, tmp_path):
    there = tmp_path / "there"
    there.mkdir()
    workspaces.save(conn, "acme", "main", {"name": "Acme", "sources": {"dir": str(there), "gone": "/no/such/folder", "url": "https://x.test/a"}})
    found = {p["at"]: p for p in workspaces.doc(conn, "acme", "main")["paths"]}
    assert found["sources.dir"]["exists"] and found["sources.dir"]["kind"] == "folder"
    assert not found["sources.gone"]["exists"] and "sources.url" not in found
    with pytest.raises(ValueError, match="changed since you opened them"):
        workspaces.save(conn, "acme", "main", {"name": "Late"}, base=0)
    assert workspaces.save(conn, "acme", "main", {"name": "On time"}, base=1)["version"] == 2
    assert {s["id"] for s in workspaces.SECTIONS} >= {"folders", "code", "search", "other"}
