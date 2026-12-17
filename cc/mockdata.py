"""Committed mock drive + metrics so a fresh clone can run without private machine paths or keys.

`cc mock seed` installs stand-in fonts when a system sans is available, loads sample metrics into the
database, and imports workspace seed files. It never reads `.env` secrets or the owner's real drive.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from cc import config, db, workspaces

MOCK = config.ROOT / "mock"
METRICS = MOCK / "metrics" / "metric_daily.json"
FONTS_DIR = MOCK / "fonts"
FONT_NAMES = ("Label.ttf", "Title.ttf", "Author.ttf")
FONT_CANDIDATES = (
    "/System/Library/Fonts/Supplemental/Arial.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
)


def _font_source() -> Path | None:
    for raw in FONT_CANDIDATES:
        p = Path(raw)
        if p.is_file():
            return p
    return None


def install_fonts() -> dict:
    """Copy one system sans into mock/fonts under the three names covers.yaml expects. Skips when already present."""
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    existing = [n for n in FONT_NAMES if (FONTS_DIR / n).is_file()]
    if len(existing) == len(FONT_NAMES):
        return {"fonts": "already present", "path": str(FONTS_DIR)}
    src = _font_source()
    if src is None:
        return {"fonts": "skipped", "reason": "no system sans found; covers need mock/fonts/*.ttf"}
    for name in FONT_NAMES:
        dest = FONTS_DIR / name
        if not dest.is_file():
            shutil.copyfile(src, dest)  # copyfile: avoid chflags on macOS system fonts
    return {"fonts": "installed", "from": str(src), "path": str(FONTS_DIR)}


def load_metrics(conn) -> dict:
    """Upsert the committed mock metric_daily rows. Safe to re-run."""
    rows = json.loads(METRICS.read_text())
    n = 0
    for row in rows:
        db.upsert_metric(conn, row["app"], row["day"], row["source"], row["metric"], row["value"], row.get("dim") or "")
        n += 1
    conn.commit()
    try:
        label = str(METRICS.relative_to(config.ROOT))
    except ValueError:
        label = str(METRICS)
    return {"metrics": n, "file": label}


def seed(conn=None) -> dict:
    """Make the mock tree usable: fonts, sample metrics, workspace docs from apps/*.yaml."""
    if not (MOCK / "drive").is_dir():
        raise FileNotFoundError(f"missing {MOCK / 'drive'}; the committed mock tree is required")
    own = conn is None
    if own:
        conn = db.connect()
        db.init_db(conn)
    try:
        drive = MOCK / "drive"
        try:
            drive_label = str(drive.relative_to(config.ROOT))
        except ValueError:
            drive_label = str(drive)
        out = {"drive": drive_label, "drive_available": config.drive_available()}
        out.update(install_fonts())
        out.update(load_metrics(conn))
        out["workspaces"] = workspaces.import_files(conn)
        return out
    finally:
        if own:
            conn.close()
