"""The book catalog the content templates read: every book whose newest Read Visually card pack is published.

A pack lives at <stories>/<book slug>/read-visually/v<N>/published.json. Only the newest published version of
each book counts; a book with no published pack is left out. The theme of a book is not decided here: the
caller passes the mapping in (the workspace holds it), so nothing app-specific lives in code."""
import json
import re
from pathlib import Path

PACK = re.compile(r"^v(\d+)$")
SCHEMA = 4


def _newest_published(book_dir: Path) -> tuple[int, Path] | None:
    best = None
    rv = book_dir / "read-visually"
    if not rv.is_dir():
        return None
    for version in rv.iterdir():
        m = PACK.match(version.name)
        published = version / "published.json"
        if not m or not published.is_file():
            continue
        n = int(m.group(1))
        if best is None or n > best[0]:
            best = (n, published)
    return best


def _summary(slug: str, n: int, record: dict, theme: str | None) -> dict | None:
    pack = record.get("pack") or {}
    if record.get("status") != "applied" or pack.get("status") != "published":
        return None
    if pack.get("schemaVersion") != SCHEMA:
        return None
    cards = pack.get("cards") or []
    return {
        "slug": slug,
        "version": n,
        "module_id": record.get("module_id"),
        "title": pack.get("title"),
        "author": pack.get("author"),
        "theme": theme,
        "cards": len(cards),
        "motion_cards": sum(1 for c in cards if isinstance(c, dict) and c.get("motion")),
        "recall_cards": sum(1 for c in cards if isinstance(c, dict) and c.get("cardType") == "recall"),
        "release_id": pack.get("releaseId"),
    }


def books(stories: Path | str, theme_of: dict[str, str] | None = None) -> list[dict]:
    """Every book with a published schema-4 pack, sorted by slug. `theme_of` maps a book slug to its theme."""
    root = Path(stories)
    if not root.is_dir():
        return []
    theme_of = theme_of or {}
    out = []
    for book_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        found = _newest_published(book_dir)
        if not found:
            continue
        n, path = found
        try:
            record = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        item = _summary(book_dir.name, n, record, theme_of.get(book_dir.name))
        if item:
            out.append(item)
    return out


def by_theme(rows: list[dict]) -> dict[str, list[dict]]:
    """Books grouped by theme. Books with no theme are left out."""
    groups: dict[str, list[dict]] = {}
    for row in rows:
        if row.get("theme"):
            groups.setdefault(row["theme"], []).append(row)
    return groups
