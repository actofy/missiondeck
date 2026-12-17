"""CPP Studio registry, mascot library, migration and local API. No store credentials and no network."""
import hashlib
import json
import sqlite3
import struct
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cc import config, cpp_migrate, cpp_studio, stores
from cc.web import create_app


def png(path: Path, color: int = 100) -> str:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 6, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress((b"\0" + bytes([color]) * 12) * 6)) + chunk(b"IEND", b"")
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def rgba_png(path: Path, color: int) -> str:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    pixels = b"\0" + bytes([color, 100, 50, 0, 100, color, 50, 255])
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def studio(tmp_path):
    source = tmp_path / "source"
    root = source / "redesign-book-discovery-v4"
    root.mkdir(parents=True)
    sha = png(root / "art.png")
    page = {"path": "art.png", "sha256": sha, "dimensions": [4, 6], "position": 1, "label": "A concept", "role": "opening"}
    manifest = {"version": 4, "created_at": "2026-12-09T12:00:00Z", "publish_eligible": False,
                "surfaces": [{"surface": "Default", "page_id": None, "intent_key": "main"}],
                "families": {"main": {"sequences": {"iphone": [page], "ipad": [page]},
                                      "books": [{"title": "A book", "author": "An author", "category": "Ideas", "cover": "art.png", "sha256": sha}]}}}
    (root / "final-output-manifest.json").write_text(json.dumps(manifest))
    registry = cpp_studio.Registry(tmp_path / "data", source)
    return {"registry": registry, "root": root, "sha": sha, "manifest": manifest, "source": source, "base": tmp_path}


def write_manifest(studio):
    (studio["root"] / "final-output-manifest.json").write_text(json.dumps(studio["manifest"]))


def imported(studio):
    write_manifest(studio)
    return studio["registry"].import_one("redesign-book-discovery-v4")["id"]


def test_import_is_idempotent_and_a_changed_manifest_is_a_new_revision(studio):
    one = imported(studio)
    assert studio["registry"].import_one("redesign-book-discovery-v4")["result"] == "unchanged"
    assert len(studio["registry"].model()["history"]) == 1
    studio["manifest"]["families"]["main"]["sequences"]["iphone"][0]["label"] = "New headline"
    two = imported(studio)
    model = studio["registry"].model()
    assert one != two and len(model["versions"]) == 2
    assert model["versions"][0]["payload"]["families"]["main"]["sequences"]["iphone"][0]["label"] == "A concept"


def test_notes_survive_restart_and_a_stale_revision_conflicts(studio):
    ident = imported(studio)
    body = {"version_id": ident, "family": "main", "status": "changes-requested", "notes": "Make the topic illustration larger.", "revision": 0}
    studio["registry"].review(body)
    restarted = cpp_studio.Registry(studio["base"] / "data", studio["source"])
    saved = restarted.model()["reviews"][ident + "/main"]
    assert saved["notes"] == body["notes"] and saved["revision"] == 1
    with pytest.raises(FileExistsError):
        restarted.review(body)
    assert len(restarted.model()["history"]) == 2


def test_history_cannot_be_updated_or_deleted(studio):
    imported(studio)
    with studio["registry"].connect() as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM events")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE events SET kind='other'")


def test_bad_hash_traversal_and_symlink_are_rejected(studio):
    studio["manifest"]["families"]["main"]["sequences"]["iphone"][0]["sha256"] = "0" * 64
    write_manifest(studio)
    with pytest.raises(ValueError):
        imported(studio)
    assert studio["registry"].model()["versions"] == []
    for rel in ("../secret.png", "/etc/passwd", "folder\\file.png"):
        with pytest.raises(ValueError):
            cpp_studio.safe_file(studio["root"], rel)
    outside = studio["base"] / "secret.png"
    png(outside)
    (studio["root"] / "link.png").symlink_to(outside)
    with pytest.raises(ValueError):
        cpp_studio.safe_file(studio["root"], "link.png")


def test_current_design_demote_and_stale_write(studio):
    ident = imported(studio)
    studio["registry"].review({"version_id": ident, "family": "main", "status": "unreviewed", "notes": "Keep this note", "revision": 0})
    before = studio["registry"].model()["reviews"]
    studio["registry"].set_current_design({"family": "main", "version_id": ident, "revision": 0})
    state = cpp_studio.Registry(studio["base"] / "data", studio["source"]).model()
    assert state["current_designs"]["main"]["version_id"] == ident
    assert state["reviews"] == before and state["history"][0]["detail"]["review_approval_changed"] is False
    studio["registry"].set_current_design({"family": "main", "version_id": None, "revision": 1})
    after = studio["registry"].model()
    assert after["current_designs"]["main"]["version_id"] is None and after["current_designs"]["main"]["revision"] == 2
    with pytest.raises(FileExistsError):
        studio["registry"].set_current_design({"family": "main", "version_id": ident, "revision": 1})
    with pytest.raises(ValueError):
        studio["registry"].set_current_design({"family": "stoic", "version_id": ident, "revision": 0})


def test_feedback_is_scoped_and_not_rewritten(studio):
    ident = imported(studio)
    entry = {"id": "owner-v4-main-opener", "version_id": ident, "family": "main", "scope": "opener", "sentiment": "liked", "notes": "Opener liked; other screens remain unreviewed."}
    assert studio["registry"].record_feedback(entry)["result"] == "recorded"
    assert studio["registry"].record_feedback(entry)["result"] == "unchanged"
    entry["notes"] = "Rewrite old feedback"
    with pytest.raises(ValueError):
        studio["registry"].record_feedback(entry)
    assert studio["registry"].model()["reviews"] == {}


def test_planned_feature_frames_do_not_replace_the_other_device(studio):
    frame = {"path": "art.png", "sha256": studio["sha"], "dimensions": [4, 6], "label": "Example response", "duration_ms": 1800}
    studio["manifest"]["families"]["main"]["planned_features"] = [{"id": "ask-demo", "title": "Ask Demo", "description": "A designed lesson question flow.", "status": "concept-ready", "frames": {"iphone": [frame, frame]}}]
    imported(studio)
    family = studio["registry"].model()["versions"][0]["payload"]["families"]["main"]
    assert len(family["sequences"]["iphone"]) == 1
    assert "ipad" not in family["planned_features"][0]["frames"]
    assert family["planned_features"][0]["live_integration"] is False


def test_public_urls_are_rewritten_without_changing_stored_rows(studio):
    imported(studio)
    public = studio["registry"].public_model()
    image = public["versions"][0]["payload"]["families"]["main"]["sequences"]["iphone"][0]
    assert image["url"].startswith("/api/cpp/asset/") and "download=1" in image["download"]
    with studio["registry"].connect() as conn:
        stored = json.loads(conn.execute("SELECT payload FROM versions").fetchone()[0])
    assert stored["families"]["main"]["sequences"]["iphone"][0]["url"].startswith("/asset/")
    assert str(studio["source"]) not in json.dumps(public)


def test_mascot_originals_zip_and_restart(tmp_path):
    source = tmp_path / "sources"
    root = source / "redesign-mascot-poses-v7"
    root.mkdir(parents=True)
    assets = []
    for index, pose in enumerate(cpp_studio.POSES):
        sha = rgba_png(root / f"{pose}.png", index * 20)
        assets.append({"id": pose, "name": pose.title(), "role": "Learning guide", "purpose": "A purposeful action.", "path": f"{pose}.png", "sha256": sha, "dimensions": [2, 1]})
    provenance = {"source_character_sha256": assets[0]["sha256"], "assets": [{"pose": item["id"], "sha256": item["sha256"]} for item in assets[1:]]}
    refs = {}
    for name, text in (("pose-prompts.json", json.dumps({"prompts": {pose: "Preserve identity; " + pose for pose in cpp_studio.POSES[1:]}})),
                       ("pose-provenance.json", json.dumps(provenance)), ("mascot-prompt.txt", "The original reading character.")):
        path = root / name
        path.write_text(text)
        refs[name] = {"path": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    manifest = {"schema": 1, "title": "Mascot library", "source": "redesign-mascot-poses-v7", "source_version": 7, "references": refs, "assets": assets, "guidance": ["Use one guide."]}
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    registry = cpp_studio.Registry(tmp_path / "data", source)
    assert registry.import_mascots(manifest_path)["result"] == "imported"
    before = registry.model()["history"]
    assert registry.import_mascots(manifest_path)["result"] == "unchanged"
    assert registry.model()["history"] == before and registry.model()["versions"] == []
    for path in list(root.iterdir()):
        path.unlink()
    restarted = cpp_studio.Registry(tmp_path / "data", source)
    library = restarted.model()["mascot_library"]
    assert len(library["assets"]) == 6
    for item in library["assets"]:
        path, _info = restarted.mascot_file(item["pose"])
        assert hashlib.sha256(path.read_bytes()).hexdigest() == item["id"]
        assert cpp_studio.alpha_range(path) == [0, 255]
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(restarted.mascot_zip())) as archive:
        assert set(archive.namelist()) == {f"demo-mascot-{pose}.png" for pose in cpp_studio.POSES} | {"mapping.json", "prompt-reference.json"}
        assert archive.testzip() is None
        mapping = json.loads(archive.read("mapping.json"))
        for item in mapping["assets"]:
            assert hashlib.sha256(archive.read(item["file"])).hexdigest() == item["sha256"]
        assert str(source).encode() not in archive.read("mapping.json")


def test_migration_preserves_rows_and_a_rerun_does_not_duplicate(studio):
    ident = imported(studio)
    studio["registry"].review({"version_id": ident, "family": "main", "status": "unreviewed", "notes": "Keep", "revision": 0})
    src = studio["base"] / "data"
    dest = studio["base"] / "dest"
    first = cpp_migrate.migrate(src, dest, backup_root=studio["base"] / "backups")
    assert first["result"] == "copied"
    assert cpp_migrate.inventory(dest)["digest"] == cpp_migrate.inventory(src)["digest"]
    again = cpp_migrate.migrate(src, dest)
    assert again["result"] == "unchanged"
    assert cpp_migrate.inventory(dest)["report"]["counts"]["events"] == cpp_migrate.inventory(src)["report"]["counts"]["events"] == 2


def test_migration_refuses_a_diverged_destination_until_resync(studio):
    imported(studio)
    src, dest = studio["base"] / "data", studio["base"] / "dest"
    cpp_migrate.migrate(src, dest, backup_root=studio["base"] / "backups")
    registry = cpp_studio.Registry(dest, studio["source"])
    ident = registry.model()["versions"][0]["id"]
    registry.review({"version_id": ident, "family": "main", "status": "changes-requested", "notes": "Local edit", "revision": 0})
    held = cpp_migrate.migrate(src, dest)
    assert held["result"] == "diverged"
    assert cpp_studio.Registry(dest, studio["source"]).model()["reviews"][ident + "/main"]["notes"] == "Local edit"
    replaced = cpp_migrate.migrate(src, dest, resync=True, backup_root=studio["base"] / "backups")
    assert replaced["result"] == "copied"
    assert cpp_migrate.inventory(dest)["digest"] == cpp_migrate.inventory(src)["digest"]


def test_a_missing_asset_leaves_no_destination(studio):
    imported(studio)
    (studio["base"] / "data" / "assets" / (studio["sha"] + ".png")).unlink()
    dest = studio["base"] / "dest"
    with pytest.raises(cpp_migrate.MigrateError):
        cpp_migrate.migrate(studio["base"] / "data", dest)
    assert not dest.exists()


def test_source_change_during_copy_is_detected(studio, monkeypatch):
    imported(studio)
    real_copy = cpp_migrate.copy_dataset

    def copy_then_change(src, dest):
        copied = real_copy(src, dest)
        if dest.name.startswith(".cpp-staging"):
            conn = sqlite3.connect(src / "manager.sqlite3")
            conn.execute("INSERT INTO events(at,kind,version_id,family,detail) VALUES('2026-12-09T00:00:00+00:00','import',NULL,NULL,'{}')")
            conn.commit()
            conn.close()
        return copied

    monkeypatch.setattr(cpp_migrate, "copy_dataset", copy_then_change)
    with pytest.raises(cpp_migrate.MigrateError, match="Source changed"):
        cpp_migrate.migrate(studio["base"] / "data", studio["base"] / "dest", backup_root=studio["base"] / "backups")
    assert not (studio["base"] / "dest").exists()


@pytest.fixture
def api(conn, tmp_path, monkeypatch):
    source = tmp_path / "source"
    root = source / "redesign-book-discovery-v4"
    root.mkdir(parents=True)
    sha = png(root / "art.png")
    page = {"path": "art.png", "sha256": sha, "dimensions": [4, 6], "position": 1, "label": "A concept", "role": "opening"}
    manifest = {"version": 4, "created_at": "2026-12-09T12:00:00Z", "publish_eligible": False,
                "surfaces": [{"surface": "Default", "page_id": None, "intent_key": "main"}],
                "families": {"main": {"sequences": {"iphone": [page], "ipad": [dict(page)]}, "books": []}}}
    (root / "final-output-manifest.json").write_text(json.dumps(manifest))
    data = tmp_path / "data"
    registry = cpp_studio.Registry(data, source)
    ident = registry.import_one("redesign-book-discovery-v4")["id"]
    monkeypatch.setitem(config.cfg(), "cpp", {"app": "demo", "data_dir": str(data), "source_root": str(source)})
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    token = (config.db_path().parent / "web.token").read_text().strip()
    headers = {"X-CC-Token": token, "Origin": f"http://127.0.0.1:{config.cfg()['port']}"}
    return {"client": client, "headers": headers, "ident": ident, "sha": sha, "data": data}


def test_state_is_scoped_and_does_not_read_the_stores(api, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("store client used")
    monkeypatch.setattr(stores, "view", boom)
    client = api["client"]
    own = client.get("/api/v1/cpp/state?app=demo")
    assert own.status_code == 200 and own.json()["ready"] is True and own.json()["store_writes"] is False
    assert own.json()["versions"][0]["payload"]["publish_eligible"] is False
    other = client.get("/api/v1/cpp/state?app=outreach")
    assert other.status_code == 200 and other.json()["ready"] is False and other.json()["versions"] == [] and other.json()["mascot_library"] is None
    assert "Demo" in other.json()["message"]
    asset = client.get(f"/api/v1/cpp/asset/{api['sha']}?app=demo")
    assert asset.status_code == 200 and asset.headers["content-type"] == "image/png"
    assert asset.content[:8] == b"\x89PNG\r\n\x1a\n"
    downloaded = client.get(f"/api/v1/cpp/asset/{api['sha']}?app=demo&download=1")
    assert "attachment" in downloaded.headers["content-disposition"] and api["sha"][:12] in downloaded.headers["content-disposition"]
    assert client.get(f"/api/v1/cpp/asset/{api['sha']}?app=outreach").status_code == 404
    assert client.get("/api/v1/cpp/asset/" + ("a" * 64) + "?app=demo").status_code == 404
    assert client.get("/api/v1/cpp/mascot/reading.png?app=demo").json()["detail"] == "Unknown mascot"
    assert client.get("/api/v1/cpp/mascot/../reading.png?app=demo").status_code == 404
    assert client.get("/api/v1/cpp/mascots.zip?app=outreach").status_code == 404
    assert client.get("/api/v1/cpp/state?app=demo", headers={"Host": "evil.example"}).status_code == 403


def test_review_conflict_and_refresh_reject_a_path(api):
    client, headers, ident = api["client"], api["headers"], api["ident"]
    body = {"app": "demo", "version_id": ident, "family": "main", "status": "design-approved", "notes": "Concept only.", "revision": 0}
    assert client.post("/api/cpp/review", json=body).status_code == 403
    saved = client.post("/api/cpp/review", json=body, headers=headers)
    assert saved.status_code == 200 and saved.json()["revision"] == 1
    stale = client.post("/api/cpp/review", json=body, headers=headers)
    assert stale.status_code == 409 and "another tab" in stale.json()["detail"]
    assert client.post("/api/cpp/refresh", json={"app": "demo", "path": "/etc"}, headers=headers).status_code == 422
    refreshed = client.post("/api/cpp/refresh", json={"app": "demo"}, headers=headers)
    assert refreshed.status_code == 200
    assert any(row["source"] == "redesign-book-discovery-v4" and row["result"] == "unchanged" for row in refreshed.json()["results"])
    assert client.post("/api/cpp/current-design", json={"app": "outreach", "family": "main", "version_id": ident, "revision": 0}, headers=headers).status_code == 404
    chosen = client.post("/api/cpp/current-design", json={"app": "demo", "family": "main", "version_id": ident, "revision": 0}, headers=headers)
    assert chosen.status_code == 200 and chosen.json()["version_id"] == ident
    demoted = client.post("/api/cpp/current-design", json={"app": "demo", "family": "main", "version_id": None, "revision": chosen.json()["revision"]}, headers=headers)
    assert demoted.status_code == 200 and demoted.json()["version_id"] is None
    kept = cpp_studio.Registry(api["data"], api["data"]).model()
    assert kept["reviews"][ident + "/main"]["notes"] == "Concept only."
    assert kept["current_designs"]["main"]["version_id"] is None
