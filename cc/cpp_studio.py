"""Demo CPP Studio: local design concepts and the mascot library.

Versions, reviews, current-design choices and image bytes live in a separate SQLite database
(`cpp.data_dir`). Nothing here reads store credentials, calls a store API, or publishes a design.
"Design approved" and "current design" are local review marks only.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import struct
import threading
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from cc import config

FAMILIES = {
    "main": ("Main", "Big ideas, beautifully discovered"),
    "stoic": ("Stoicism", "Perspective for everyday life"),
    "habits": ("Habits & Focus", "Small steps and lasting change"),
    "mind": ("Mind & Relationships", "New ways to understand yourself"),
    "money": ("Money & Investing", "Understand your money choices"),
    "business": ("Business & Leadership", "Ideas for your next move"),
    "visual": ("Visual Learning", "Ideas made easier to see"),
    "breaks": ("Learning Breaks", "A little curiosity, every day"),
}
SOURCES = ["redesign-topic-led", "redesign-topic-led-v2", "redesign-book-discovery-v3", "redesign-book-discovery-v4"]
LABELS = ["Opening idea", "Quick reflection", "Guided path", "Saved insights", "Daily practice"]
STATUSES = {"unreviewed", "changes-requested", "design-approved"}
POSES = ("reading", "explaining", "thinking", "celebrating", "stepping", "practicing")
LOCK = threading.RLock()
ASSET_URL = "/api/cpp/asset/"
HASH = re.compile(r"[a-f0-9]{64}")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def settings() -> dict:
    raw = config.cfg().get("cpp") or {}
    return raw if isinstance(raw, dict) else {}


def studio_app() -> str:
    app = str(settings().get("app") or "demo")
    return app if re.fullmatch(r"[a-z0-9_-]{1,40}", app) else "demo"


def _path(key: str) -> Path | None:
    raw = settings().get(key)
    if not raw:
        return None
    return Path(str(raw)).expanduser()


def data_dir() -> Path:
    raw = settings().get("data_dir") or "data/cpp"
    path = Path(str(raw)).expanduser()
    return path if path.is_absolute() else config.ROOT / path


def source_root() -> Path | None:
    return _path("source_root")


def catalog_file() -> Path | None:
    return _path("catalog")


def manager_data() -> Path | None:
    named = _path("manager_data")
    if named:
        return named
    root = source_root()
    return root / "cpp-manager" / "data" if root else None


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def safe_file(root: Path, rel: str) -> Path:
    """A regular file inside `root`. Symlinks and `..` are rejected before the file is opened."""
    if not isinstance(rel, str) or "\\" in rel or "\x00" in rel:
        raise ValueError("Invalid asset path")
    pure = PurePosixPath(rel)
    if pure.is_absolute() or not pure.parts or any(part in ("..", ".") for part in pure.parts):
        raise ValueError("Asset path escapes its source")
    if root.is_symlink():
        raise ValueError("Source symlink forbidden")
    target = root
    for part in pure.parts:
        target = target / part
        if target.is_symlink():
            raise ValueError("Asset symlink forbidden")
    if not target.is_file() or not target.resolve().is_relative_to(root.resolve()):
        raise ValueError("Asset unavailable")
    return target


def dimensions(path: Path) -> tuple[list[int], str]:
    with open(path, "rb") as f:
        head = f.read(26)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return list(struct.unpack(">II", head[16:24])), ".png"
        if head[:2] != b"\xff\xd8":
            raise ValueError("Only PNG and JPEG image assets are allowed")
        f.seek(2)
        while True:
            marker = f.read(1)
            if not marker:
                raise ValueError("Malformed JPEG")
            if marker != b"\xff":
                continue
            kind = f.read(1)
            while kind == b"\xff":
                kind = f.read(1)
            if kind in (b"\xd8", b"\xd9"):
                continue
            size = struct.unpack(">H", f.read(2))[0]
            if size < 2:
                raise ValueError("Malformed JPEG")
            if kind[0] in (0xC0, 0xC1, 0xC2):
                data = f.read(5)
                height, width = struct.unpack(">HH", data[1:])
                return [width, height], ".jpg"
            f.seek(size - 2, 1)


def alpha_range(path: Path) -> list[int]:
    """Read original 8-bit RGBA alpha values without modifying the image."""
    raw = path.read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("Mascots must be original PNG images")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", raw[16:29])
    if (depth, color, compression, filtering, interlace) != (8, 6, 0, 0, 0) or not 0 < width * height <= 16_000_000:
        raise ValueError("Expected a non-interlaced RGBA original")
    compressed = []
    offset = 8
    while offset < len(raw):
        size = struct.unpack(">I", raw[offset:offset + 4])[0]
        kind = raw[offset + 4:offset + 8]
        if kind == b"IDAT":
            compressed.append(raw[offset + 8:offset + 8 + size])
        offset += size + 12
    expected = height * (width * 4 + 1)
    decoder = zlib.decompressobj()
    pixels = decoder.decompress(b"".join(compressed), expected + 1)
    if len(pixels) != expected or not decoder.eof:
        raise ValueError("Malformed PNG pixels")
    previous = [0] * width
    low, high = 255, 0
    stride = width * 4 + 1
    for y in range(height):
        start = y * stride
        method = pixels[start]
        line = []
        if method not in range(5):
            raise ValueError("Invalid PNG filter")
        for x in range(width):
            a = line[x - 1] if x else 0
            b = previous[x]
            c = previous[x - 1] if x else 0
            predictor = 0
            if method == 1:
                predictor = a
            elif method == 2:
                predictor = b
            elif method == 3:
                predictor = (a + b) // 2
            elif method == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                predictor = a if pa <= pb and pa <= pc else b if pb <= pc else c
            line.append((pixels[start + 4 + x * 4] + predictor) & 255)
        low, high = min(low, min(line)), max(high, max(line))
        previous = line
    return [low, high]


def _rewrite(value, app: str):
    """Browser URLs are same-origin Command Center paths. Stored payloads keep the original /asset form."""
    if isinstance(value, dict):
        return {k: _rewrite(v, app) for k, v in value.items()}
    if isinstance(value, list):
        return [_rewrite(v, app) for v in value]
    if not isinstance(value, str):
        return value
    if value.startswith("/asset/"):
        path, _, query = value.partition("?")
        extra = f"&{query}" if query else ""
        return f"{ASSET_URL}{path.removeprefix('/asset/')}?app={app}{extra}"
    if value.startswith("/mascot/") and value.endswith(".png"):
        return f"/api/cpp{value}?app={app}"
    if value == "/download/mascots.zip":
        return f"/api/cpp/mascots.zip?app={app}"
    return value


class Registry:
    def __init__(self, data: Path | None = None, source: Path | None = None, catalog: Path | None = None):
        self.data = Path(data or data_dir())
        self.source = Path(source if source is not None else (source_root() or self.data))
        self.catalog = Path(catalog) if catalog else catalog_file()
        self.data.mkdir(parents=True, exist_ok=True)
        self.assets = self.data / "assets"
        self.assets.mkdir(exist_ok=True)
        if self.data.is_symlink() or self.assets.is_symlink():
            raise ValueError("Data directories cannot be symlinks")
        self.db = self.data / "manager.sqlite3"
        if self.db.is_symlink():
            raise ValueError("Database symlink forbidden")
        with self.connect() as c:
            c.executescript("""
CREATE TABLE IF NOT EXISTS versions(id TEXT PRIMARY KEY, version INTEGER, revision INTEGER, fingerprint TEXT UNIQUE, label TEXT, source TEXT, source_time TEXT, imported_at TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, ext TEXT, bytes INTEGER, width INTEGER, height INTEGER, name TEXT);
CREATE TABLE IF NOT EXISTS mascot_libraries(fingerprint TEXT PRIMARY KEY, imported_at TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS reviews(version_id TEXT, family TEXT, status TEXT, notes TEXT, revision INTEGER, updated_at TEXT, PRIMARY KEY(version_id, family));
CREATE TABLE IF NOT EXISTS feedback(id TEXT PRIMARY KEY, version_id TEXT, family TEXT, at TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS current_designs(family TEXT PRIMARY KEY, version_id TEXT, revision INTEGER, updated_at TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT, kind TEXT, version_id TEXT, family TEXT, detail TEXT);
CREATE TRIGGER IF NOT EXISTS immutable_events_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'History is append-only');END;
CREATE TRIGGER IF NOT EXISTS immutable_events_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'History is append-only');END;
""")

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def sources(self) -> list:
        path = self.data / "sources.json"
        if not path.exists():
            return list(SOURCES)
        if path.is_symlink():
            raise ValueError("Sources symlink forbidden")
        found = json.loads(path.read_text())
        if not isinstance(found, list) or not all(isinstance(name, str) for name in found):
            raise ValueError("Sources file is not a list of concept names")
        return found

    def register(self, name: str) -> None:
        if not re.fullmatch(r"redesign-[a-z0-9-]+", name):
            raise ValueError("Use a concept directory name, not a path")
        safe_file(self.source, name + "/final-output-manifest.json")
        names = self.sources()
        if name not in names:
            names.append(name)
            (self.data / "sources.json").write_text(json.dumps(names, indent=2) + "\n")

    def manifest_path(self, name: str) -> Path:
        leaf = "delivery-manifest.json" if name == "redesign-topic-led" else "final-output-manifest.json"
        return safe_file(self.source, f"{name}/{leaf}")

    def legacy_v1(self, root: Path, delivery: dict) -> dict:
        indexed = {item["archive_path"]: item for item in delivery["files"]}
        parsed = {}
        for name in ("family-concept-manifest.json", "concept-manifest.json"):
            path = safe_file(root, "portable-manifests/" + name)
            if digest(path) != indexed[name]["sha256"]:
                raise ValueError("Frozen V1 metadata checksum mismatch")
            parsed[name] = json.loads(path.read_text())
            if parsed[name].get("no_store_upload") is not True:
                raise ValueError("V1 must be explicitly a non-publishable concept")
        family = parsed["family-concept-manifest.json"]
        outputs = []
        for row in family["screenshots"]:
            outputs.append(dict(row, kind="cpp", device=row["device_canvas"], label=row.get("copy", {}).get("headline", "Concept screen").replace("\n", " ")))
        for row in family["creative_assets"]:
            outputs.append(dict(row, creative_key=row["key"]))
        covers = parsed["concept-manifest.json"]["approved_cover_masters"]
        for image in outputs + covers:
            if image["sha256"] != indexed[image["path"]]["sha256"]:
                raise ValueError("V1 asset differs from frozen delivery manifest")
        return {"version": 1, "publish_eligible": False, "surfaces": family["surfaces"], "outputs": outputs, "approved_covers": covers,
                "change_summary": "Original topic-led concepts, before the V2 feature refinement"}

    def asset(self, conn, root: Path, item: dict) -> dict:
        rel = item.get("path") or item.get("cover")
        path = safe_file(root, rel)
        claimed = item.get("sha256")
        if not isinstance(claimed, str) or not HASH.fullmatch(claimed):
            raise ValueError("Image requires a manifest SHA256")
        actual = digest(path)
        if actual != claimed:
            raise ValueError("Image checksum mismatch: " + path.name)
        dims, ext = dimensions(path)
        if item.get("dimensions") and list(item["dimensions"]) != dims:
            raise ValueError("Image dimensions mismatch")
        target = self.assets / (actual + ext)
        if target.exists():
            if target.is_symlink() or digest(target) != actual:
                raise ValueError("Imported image integrity failure")
        else:
            temp = self.assets / (actual + ".partial")
            if temp.is_symlink():
                raise ValueError("Temporary image symlink forbidden")
            with path.open("rb") as src, temp.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            if digest(temp) != actual:
                temp.unlink()
                raise ValueError("Source changed during import")
            os.replace(temp, target)
        conn.execute("INSERT OR IGNORE INTO assets VALUES(?,?,?,?,?,?)", (actual, ext, target.stat().st_size, *dims, path.name))
        return {"id": actual, "url": "/asset/" + actual, "download": "/asset/" + actual + "?download=1",
                "name": path.name, "dimensions": dims, "bytes": target.stat().st_size}

    def surfaces(self, manifest: dict) -> list:
        raw = manifest.get("surfaces")
        if raw is None:
            path = safe_file(self.source, "redesign-topic-led-v2/cpp-intent-map.json")
            raw = json.loads(path.read_text())["surfaces"]
        if isinstance(raw, dict):
            raw = list(raw.values())
        out = []
        for row in raw:
            intent = row.get("intent_key") or row.get("intent")
            if intent not in FAMILIES:
                raise ValueError("Unknown target family")
            out.append({"name": row.get("surface") or row.get("name"), "page_id": row.get("page_id"), "intent": intent})
        return out

    def planned_features(self, conn, root: Path, entries) -> list:
        if not isinstance(entries, list) or len(entries) > 12:
            raise ValueError("Expected a small list of planned feature concepts")
        out, seen = [], set()
        for entry in entries:
            ident, title = entry.get("id"), entry.get("title")
            description, status = entry.get("description", ""), entry.get("status", "planned")
            if not isinstance(ident, str) or not re.fullmatch(r"[a-z0-9_-]{1,64}", ident) or ident in seen:
                raise ValueError("Feature concepts require unique simple IDs")
            if not isinstance(title, str) or not 1 <= len(title) <= 120 or not isinstance(description, str) or len(description) > 1500 or status not in {"planned", "concept-ready"}:
                raise ValueError("Feature concepts must be explicitly planned or concept-ready")
            seen.add(ident)
            frames = {}
            for device, images in entry.get("frames", {}).items():
                if device not in {"iphone", "ipad"} or not isinstance(images, list) or len(images) > 12:
                    raise ValueError("Invalid concept frames")
                frames[device] = []
                for image in images:
                    duration = image.get("duration_ms", 1600)
                    if type(duration) is not int or not (500 <= duration <= 8000 or duration == 0 and len(images) == 1):
                        raise ValueError("Motion duration must be 500–8000 ms; static frames may use zero")
                    saved = self.asset(conn, root, image)
                    saved.update(label=image.get("label") or title, duration_ms=duration)
                    frames[device].append(saved)
            out.append({"id": ident, "title": title, "description": description, "status": status, "frames": frames,
                        "native_implementation": "pending", "live_integration": False})
        return out

    def _catalog(self) -> list:
        path = self.catalog or (self.source.parent / "catalog.json")
        return json.loads(safe_file(path.parent, path.name).read_text())

    def normalized(self, conn, root: Path, manifest: dict, version: int) -> dict:
        families: dict = {}
        surfaces = self.surfaces(manifest)

        def page(item, label=None):
            saved = self.asset(conn, root, item)
            saved.update(label=item.get("label") or label or item.get("role") or "Concept screen", role=item.get("role") or "screen", position=item.get("position"))
            return saved

        if version in (1, 2):
            catalog = {row["slug"]: row for row in self._catalog()}
            covers = []
            for item in manifest.get("approved_covers", []):
                info = catalog.get(Path(item["path"]).stem, {})
                covers.append({"title": info.get("title", Path(item["path"]).stem), "author": info.get("author") or "Author not listed",
                               "category": info.get("category", ""), "cover": self.asset(conn, root, item), "slug": Path(item["path"]).stem})
            picks = {"stoic": ["011-"], "habits": ["001-"], "money": ["003-", "015-"], "business": ["010-"], "mind": ["018-"], "main": [], "visual": [], "breaks": []}
            for key in FAMILIES:
                seq = {device: [page(item, LABELS[int(item["position"]) - 1]) for item in sorted(manifest["outputs"], key=lambda row: row.get("position", 0))
                                if item.get("kind") == "cpp" and item.get("intent") == key and item.get("device") == device] for device in ("iphone", "ipad")}
                extra = [page(item, item.get("creative_key", "") + " · " + item["kind"]) for item in manifest["outputs"] if item.get("intent") == key and item.get("kind") in ("header", "search")]
                books = [book for book in covers if not picks[key] or any(book["slug"].startswith(prefix) for prefix in picks[key])]
                families[key] = {"sequences": seq, "books": books, "extras": extra, "book_page": False}
        elif version == 3:
            base = conn.execute("SELECT payload FROM versions WHERE version=2 ORDER BY revision DESC LIMIT 1").fetchone()
            if not base:
                raise ValueError("Import V2 before V3")
            main = json.loads(base["payload"])["families"]["main"]
            seq = {}
            for device in ("iphone", "ipad"):
                old = main["sequences"][device]
                item = next(row for row in manifest["new_outputs"] if row["path"].endswith("-" + device + ".png"))
                new = page(item, "Book discovery")
                new.update(role="book-discovery", position=2)
                seq[device] = [old[0], new, *old[1:]]
            books = [{"title": book["title"], "author": book["author"], "category": book.get("category", ""), "cover": self.asset(conn, root, book)} for book in manifest["books"]]
            families = {"main": {"sequences": seq, "books": books, "extras": main["extras"], "book_page": True}}
        else:
            for key, entry in manifest.get("families", {}).items():
                if key not in FAMILIES:
                    raise ValueError("Unknown concept family")
                seq = {}
                for device in ("iphone", "ipad"):
                    items = entry["sequences"][device]
                    if [item["position"] for item in items] != list(range(1, len(items) + 1)):
                        raise ValueError("Sequence positions must be contiguous and ordered")
                    seq[device] = [page(item) for item in items]
                books = [{"title": book["title"], "author": book["author"], "category": book.get("category", ""), "cover": self.asset(conn, root, book)} for book in entry.get("books", [])]
                families[key] = {"sequences": seq, "books": books, "extras": [page(item) for item in entry.get("extras", [])], "book_page": True}
            if not families:
                raise ValueError("Manifest has no design families")
        for key, family in families.items():
            if not all(family["sequences"].get(device) for device in ("iphone", "ipad")):
                raise ValueError("Both device sequences are required")
            family.update(name=FAMILIES[key][0], description=FAMILIES[key][1], targets=[row for row in surfaces if row["intent"] == key])
            for seq in family["sequences"].values():
                for index, item in enumerate(seq, 1):
                    item["position"] = index
            family["change_summary"] = manifest.get("families", {}).get(key, {}).get("change_summary", "")
            family["planned_features"] = self.planned_features(conn, root, manifest.get("families", {}).get(key, {}).get("planned_features", []))
        summary = manifest.get("change_summary") or {2: "Eight topic-led design families", 3: "Main book discovery added as page 2", 4: "Book discovery added to all eight families"}.get(version, f"V{version} concept sequences imported")
        if not isinstance(summary, str) or len(summary) > 1000:
            raise ValueError("Change summary must be a short text description")
        return {"families": families, "surfaces": surfaces, "status": "Concept · native implementation pending", "publish_eligible": False, "change_summary": summary}

    def import_one(self, name: str) -> dict:
        if name not in self.sources():
            raise ValueError("Unregistered concept source")
        root = self.source / name
        manifest_path = self.manifest_path(name)
        raw = manifest_path.read_bytes()
        fingerprint = hashlib.sha256(raw).hexdigest()
        manifest = json.loads(raw)
        if name == "redesign-topic-led":
            manifest = self.legacy_v1(root, manifest)
        version = manifest.get("version") or (3 if name.endswith("-v3") else None)
        if not isinstance(version, int) or version < 1 or version > 99 or manifest.get("publish_eligible") is not False:
            raise ValueError("Expected a versioned, non-publishable concept manifest")
        with LOCK, self.connect() as conn:
            old = conn.execute("SELECT id FROM versions WHERE fingerprint=?", (fingerprint,)).fetchone()
            if old:
                return {"source": name, "result": "unchanged", "id": old["id"]}
            payload = self.normalized(conn, root, manifest, version)
            if manifest_path.read_bytes() != raw:
                raise ValueError("Manifest changed during import")
            revision = conn.execute("SELECT COALESCE(MAX(revision),0)+1 FROM versions WHERE version=?", (version,)).fetchone()[0]
            ident = f"v{version}-r{revision}-{fingerprint[:10]}"
            label = f"V{version}" + (f" · revision {revision}" if revision > 1 else "")
            timestamp = now()
            source_time = manifest.get("created_at") or datetime.fromtimestamp(manifest_path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
            conn.execute("INSERT INTO versions VALUES(?,?,?,?,?,?,?,?,?)", (ident, version, revision, fingerprint, label, name, source_time, timestamp, json.dumps(payload)))
            detail = {"label": label, "families": list(payload["families"]), "summary": payload["change_summary"], "source_time": source_time}
            conn.execute("INSERT INTO events(at,kind,version_id,family,detail) VALUES(?,?,?,?,?)", (timestamp, "import", ident, None, json.dumps(detail)))
            if version == 3:
                notes = "Owner feedback on the Main book-discovery concept: “looks good”. Design feedback only; native implementation is pending."
                conn.execute("INSERT INTO reviews VALUES(?,?,?,?,?,?)", (ident, "main", "design-approved", notes, 1, timestamp))
                conn.execute("INSERT INTO events(at,kind,version_id,family,detail) VALUES(?,?,?,?,?)", (timestamp, "review", ident, "main", json.dumps({"status": "design-approved", "notes": notes, "revision": 1})))
        return {"source": name, "result": "imported", "id": ident, "families": len(payload["families"])}

    def refresh(self) -> list:
        results = []
        for name in self.sources():
            leaf = "delivery-manifest.json" if name == "redesign-topic-led" else "final-output-manifest.json"
            if not (self.source / name / leaf).exists():
                results.append({"source": name, "result": "not-ready"})
                continue
            try:
                results.append(self.import_one(name))
            except (ValueError, KeyError, OSError, json.JSONDecodeError, StopIteration) as exc:
                message = str(exc)[:160] if isinstance(exc, ValueError) else "Manifest or image set incomplete; previous versions preserved."
                results.append({"source": name, "result": "error", "message": message})
        return results

    def model(self) -> dict:
        with self.connect() as conn:
            versions = []
            for row in conn.execute("SELECT * FROM versions ORDER BY version, revision"):
                item = dict(row)
                item["payload"] = json.loads(item.pop("payload"))
                item.pop("source", None)
                versions.append(item)
            reviews = {row["version_id"] + "/" + row["family"]: dict(row) for row in conn.execute("SELECT * FROM reviews")}
            current = {row["family"]: dict(row) for row in conn.execute("SELECT * FROM current_designs")}
            feedback = []
            for row in conn.execute("SELECT * FROM feedback ORDER BY at, id"):
                item = dict(row)
                item["detail"] = json.loads(item["detail"])
                feedback.append(item)
            history = []
            for row in conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 500"):
                item = dict(row)
                item["detail"] = json.loads(item["detail"])
                history.append(item)
            library = _library_row(conn)
        return {"versions": versions, "reviews": reviews, "current_designs": current, "feedback": feedback, "history": history,
                "mascot_library": library, "families": [{"key": key, "name": value[0], "description": value[1]} for key, value in FAMILIES.items()],
                "status": "Concepts only · native implementation pending", "publish_eligible": False, "built_at": now()}

    def public_model(self) -> dict:
        """The screen payload. Asset URLs point at this app; the stored rows are not rewritten."""
        return _rewrite(self.model(), studio_app())

    def set_current_design(self, body: dict) -> dict:
        if not isinstance(body, dict) or set(body) != {"family", "version_id", "revision"} or body["family"] not in FAMILIES or type(body["revision"]) is not int:
            raise ValueError("Invalid current design selection")
        ident = body["version_id"]
        if ident is not None and not isinstance(ident, str):
            raise ValueError("Invalid version identifier")
        with LOCK, self.connect() as conn:
            if ident is not None:
                version = conn.execute("SELECT payload FROM versions WHERE id=?", (ident,)).fetchone()
                if not version or body["family"] not in json.loads(version["payload"])["families"]:
                    raise ValueError("Unknown family/version")
            old = conn.execute("SELECT * FROM current_designs WHERE family=?", (body["family"],)).fetchone()
            revision = old["revision"] if old else 0
            previous = old["version_id"] if old else None
            if revision != body["revision"]:
                raise FileExistsError("Current design changed in another tab. Reload before choosing again.")
            if previous == ident:
                return {"family": body["family"], "version_id": ident, "revision": revision, "updated_at": old["updated_at"] if old else None, "result": "unchanged"}
            at = now()
            revision += 1
            conn.execute("INSERT OR REPLACE INTO current_designs VALUES(?,?,?,?)", (body["family"], ident, revision, at))
            detail = {"action": "set" if ident else "demote", "previous_version_id": previous, "version_id": ident, "review_approval_changed": False, "store_publication": False}
            conn.execute("INSERT INTO events(at,kind,version_id,family,detail) VALUES(?,?,?,?,?)", (at, "current_design", ident or previous, body["family"], json.dumps(detail)))
        return {"family": body["family"], "version_id": ident, "revision": revision, "updated_at": at, "result": "saved"}

    def record_feedback(self, entry: dict) -> dict:
        required = {"id", "version_id", "family", "scope", "sentiment", "notes"}
        if not isinstance(entry, dict) or set(entry) != required or entry["scope"] != "opener" or entry["sentiment"] not in {"liked", "revise"} or not isinstance(entry["notes"], str) or not 1 <= len(entry["notes"]) <= 3000:
            raise ValueError("Expected scoped opener feedback")
        if not re.fullmatch(r"[a-z0-9-]{1,100}", entry["id"]):
            raise ValueError("Invalid feedback identifier")
        detail = {key: entry[key] for key in ("scope", "sentiment", "notes")}
        with LOCK, self.connect() as conn:
            version = conn.execute("SELECT payload FROM versions WHERE id=?", (entry["version_id"],)).fetchone()
            if not version or entry["family"] not in json.loads(version["payload"])["families"]:
                raise ValueError("Unknown feedback target")
            old = conn.execute("SELECT * FROM feedback WHERE id=?", (entry["id"],)).fetchone()
            if old:
                if old["version_id"] != entry["version_id"] or old["family"] != entry["family"] or json.loads(old["detail"]) != detail:
                    raise ValueError("Existing feedback cannot be rewritten; append a new record")
                return {"result": "unchanged", "id": entry["id"]}
            at = now()
            conn.execute("INSERT INTO feedback VALUES(?,?,?,?,?)", (entry["id"], entry["version_id"], entry["family"], at, json.dumps(detail)))
            conn.execute("INSERT INTO events(at,kind,version_id,family,detail) VALUES(?,?,?,?,?)", (at, "feedback", entry["version_id"], entry["family"], json.dumps(detail)))
        return {"result": "recorded", "id": entry["id"]}

    def review(self, body: dict) -> dict:
        if not isinstance(body, dict) or set(body) != {"version_id", "family", "status", "notes", "revision"}:
            raise ValueError("Invalid review fields")
        if body["status"] not in STATUSES or not isinstance(body["notes"], str) or len(body["notes"]) > 10000 or type(body["revision"]) is not int:
            raise ValueError("Invalid review content")
        with LOCK, self.connect() as conn:
            version = conn.execute("SELECT payload FROM versions WHERE id=?", (body["version_id"],)).fetchone()
            if not version or body["family"] not in json.loads(version["payload"])["families"]:
                raise ValueError("Unknown family/version")
            old = conn.execute("SELECT * FROM reviews WHERE version_id=? AND family=?", (body["version_id"], body["family"])).fetchone()
            revision = old["revision"] if old else 0
            if revision != body["revision"]:
                raise FileExistsError("Review changed in another tab. Reload before saving.")
            at = now()
            revision += 1
            conn.execute("INSERT OR REPLACE INTO reviews VALUES(?,?,?,?,?,?)", (body["version_id"], body["family"], body["status"], body["notes"], revision, at))
            conn.execute("INSERT INTO events(at,kind,version_id,family,detail) VALUES(?,?,?,?,?)", (at, "review", body["version_id"], body["family"], json.dumps({"status": body["status"], "notes": body["notes"], "revision": revision})))
        return {"status": body["status"], "notes": body["notes"], "revision": revision, "updated_at": at}

    def asset_path(self, ident: str) -> tuple[Path, dict]:
        if not HASH.fullmatch(ident or ""):
            raise ValueError("Unknown image")
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM assets WHERE id=?", (ident,)).fetchone()
        if not row:
            raise ValueError("Unknown image")
        return safe_file(self.assets, ident + row["ext"]), dict(row)

    def import_mascots(self, manifest: Path) -> dict:
        raw = manifest.read_bytes()
        fingerprint = hashlib.sha256(raw).hexdigest()
        body = json.loads(raw)
        if body.get("schema") != 1 or body.get("source_version") != 7 or not re.fullmatch(r"redesign-[a-z0-9-]+", body.get("source", "")):
            raise ValueError("Unrecognized mascot source manifest")
        if [item.get("id") for item in body.get("assets", [])] != list(POSES):
            raise ValueError("Exactly six ordered mascot roles are required")
        root = self.source / body["source"]
        references = {}
        for name in ("pose-prompts.json", "pose-provenance.json", "mascot-prompt.txt"):
            ref = body["references"][name]
            path = safe_file(root, ref["path"])
            if digest(path) != ref["sha256"]:
                raise ValueError("Mascot reference checksum mismatch")
            references[name] = path.read_text()
        prompts = json.loads(references["pose-prompts.json"])["prompts"]
        provenance = json.loads(references["pose-provenance.json"])
        source_hashes = {item["pose"]: item["sha256"] for item in provenance["assets"]}
        source_hashes["reading"] = provenance["source_character_sha256"]
        with LOCK, self.connect() as conn:
            old = conn.execute("SELECT fingerprint FROM mascot_libraries WHERE fingerprint=?", (fingerprint,)).fetchone()
            if old:
                return {"result": "unchanged", "fingerprint": fingerprint, "assets": 6}
            items = []
            for entry in body["assets"]:
                ident = entry["id"]
                if entry["sha256"] != source_hashes[ident]:
                    raise ValueError("Original mascot provenance differs")
                for key in ("name", "role", "purpose"):
                    if not isinstance(entry.get(key), str) or not 1 <= len(entry[key]) <= 400:
                        raise ValueError("Invalid mascot label")
                saved = self.asset(conn, root, entry)
                path = self.assets / (saved["id"] + ".png")
                alpha = alpha_range(path)
                if alpha[0] != 0 or alpha[1] != 255:
                    raise ValueError("Mascot requires transparent and opaque pixels")
                saved.update(pose=ident, label=entry["name"], role=entry["role"], purpose=entry["purpose"], transparent=True, alpha_range=alpha,
                             format="PNG · RGBA", download="/mascot/" + ident + ".png", source_path=entry["path"],
                             prompt=references["mascot-prompt.txt"] if ident == "reading" else prompts[ident],
                             prompt_reference="mascot-prompt.txt" if ident == "reading" else "pose-prompts.json#prompts." + ident)
                items.append(saved)
            payload = {"title": body["title"], "source_version": 7, "source": body["source"], "manifest_sha256": fingerprint, "assets": items,
                       "guidance": body["guidance"], "download_all": "/download/mascots.zip", "status": "Saved original artwork · native implementation pending",
                       "reference_hashes": {key: value["sha256"] for key, value in body["references"].items()}}
            if manifest.read_bytes() != raw:
                raise ValueError("Mascot manifest changed during import")
            stamp = now()
            conn.execute("INSERT INTO mascot_libraries VALUES(?,?,?)", (fingerprint, stamp, json.dumps(payload)))
            conn.execute("INSERT INTO events(at,kind,version_id,family,detail) VALUES(?,?,?,?,?)",
                         (stamp, "mascot_library", None, None, json.dumps({"summary": "Six original mascot poses saved to the local library", "assets": 6, "fingerprint": fingerprint})))
        return {"result": "imported", "fingerprint": fingerprint, "assets": 6}

    def mascot_file(self, pose: str) -> tuple[Path, dict]:
        if pose not in POSES:
            raise ValueError("Unknown mascot")
        library = self.model()["mascot_library"]
        if not library:
            raise ValueError("Mascot library not registered")
        item = next(asset for asset in library["assets"] if asset["pose"] == pose)
        path, info = self.asset_path(item["id"])
        if info["ext"] != ".png" or digest(path) != item["id"]:
            raise ValueError("Original mascot integrity failure")
        return path, item

    def mascot_zip(self) -> bytes:
        import io
        import zipfile
        library = self.model()["mascot_library"]
        if not library:
            raise ValueError("Mascot library not registered")
        buffer = io.BytesIO()
        mapping, prompts = [], {}
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
            for item in library["assets"]:
                path, _verified = self.mascot_file(item["pose"])
                name = "demo-mascot-" + item["pose"] + ".png"
                archive.writestr(name, path.read_bytes())
                mapping.append({"file": name, "name": item["label"], "role": item["role"], "purpose": item["purpose"], "sha256": item["id"],
                                "dimensions": item["dimensions"], "alpha_range": item["alpha_range"], "source": library["source"] + "/" + item["source_path"],
                                "prompt_reference": item["prompt_reference"]})
                prompts[item["pose"]] = item["prompt"]
            archive.writestr("mapping.json", json.dumps({"manifest_sha256": library["manifest_sha256"], "assets": mapping, "guidance": library["guidance"], "reference_hashes": library["reference_hashes"]}, indent=2) + "\n")
            archive.writestr("prompt-reference.json", json.dumps({"generation": "Existing built-in image generation; original bytes unchanged", "prompts": prompts}, indent=2) + "\n")
        return buffer.getvalue()


def _library_row(conn) -> dict | None:
    row = conn.execute("SELECT * FROM mascot_libraries ORDER BY rowid DESC LIMIT 1").fetchone()
    if not row:
        return None
    payload = json.loads(row["payload"])
    payload["imported_at"] = row["imported_at"]
    return payload


def serving() -> Registry | None:
    """The imported library, or None when this machine has not been migrated yet. Does not create a database."""
    data = data_dir()
    db_path = data / "manager.sqlite3"
    if data.is_symlink() or db_path.is_symlink() or not db_path.is_file():
        return None
    return Registry(data, source_root() or data, catalog_file())


def empty_state(app_id: str, message: str) -> dict:
    return {"app": app_id, "ready": False, "scope": studio_app(), "message": message, "store_writes": False,
            "status": "Concepts only · native implementation pending", "publish_eligible": False,
            "versions": [], "reviews": {}, "current_designs": {}, "feedback": [], "history": [], "mascot_library": None, "families": []}


def public_state(app_id: str) -> dict:
    if app_id != studio_app():
        return empty_state(app_id, "CPP Studio is Demo's design library. Switch to Demo to open it.")
    library = serving()
    if library is None:
        return empty_state(app_id, "The design library has not been imported on this machine yet.")
    state = library.public_model()
    state.update(app=app_id, ready=True, scope=studio_app(), store_writes=False, message="")
    return state


def attachment_name(info: dict) -> str:
    raw = Path(str(info.get("name") or "")).name
    if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", raw):
        return f"{info['id'][:12]}-{raw}"
    return info["id"][:12] + info["ext"]
