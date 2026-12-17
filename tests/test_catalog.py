import json

from cc import catalog


def _pack(book="A Book", schema=4, status="published", cards=None):
    return {
        "status": status,
        "module_id": "11111111-1111-1111-1111-111111111111",
        "pack": {
            "title": book,
            "author": "Someone",
            "status": status,
            "schemaVersion": schema,
            "releaseId": "rel1",
            "cards": cards if cards is not None else [
                {"cardType": "opener"},
                {"cardType": "recall"},
                {"cardType": "concept", "motion": {"template": "ring"}},
            ],
        },
    }


def _write(stories, slug, version, record, applied="applied"):
    d = stories / slug / "read-visually" / f"v{version}"
    d.mkdir(parents=True)
    record = dict(record, status=applied)
    (d / "published.json").write_text(json.dumps(record))


def test_missing_root_gives_empty_catalog(tmp_path):
    assert catalog.books(tmp_path / "nope") == []


def test_reads_one_published_book_with_counts(tmp_path):
    _write(tmp_path, "atomic-habits", 1, _pack("Atomic Habits"))
    [row] = catalog.books(tmp_path)
    assert row["slug"] == "atomic-habits"
    assert row["title"] == "Atomic Habits"
    assert row["module_id"] == "11111111-1111-1111-1111-111111111111"
    assert row["cards"] == 3
    assert row["motion_cards"] == 1
    assert row["recall_cards"] == 1


def test_newest_published_version_wins(tmp_path):
    _write(tmp_path, "b", 1, _pack("Old"))
    _write(tmp_path, "b", 2, _pack("New"))
    [row] = catalog.books(tmp_path)
    assert row["version"] == 2
    assert row["title"] == "New"


def test_unapplied_or_unpublished_packs_are_left_out(tmp_path):
    _write(tmp_path, "draft-book", 1, _pack(), applied="pending")
    _write(tmp_path, "draft-pack", 1, _pack(status="draft"))
    assert catalog.books(tmp_path) == []


def test_other_schema_versions_are_left_out(tmp_path):
    _write(tmp_path, "old-schema", 1, _pack(schema=3))
    assert catalog.books(tmp_path) == []


def test_broken_json_is_skipped_not_fatal(tmp_path):
    _write(tmp_path, "good", 1, _pack())
    bad = tmp_path / "bad" / "read-visually" / "v1"
    bad.mkdir(parents=True)
    (bad / "published.json").write_text("{not json")
    assert [r["slug"] for r in catalog.books(tmp_path)] == ["good"]


def test_theme_comes_from_the_caller_and_groups_skip_unthemed(tmp_path):
    _write(tmp_path, "a", 1, _pack())
    _write(tmp_path, "b", 1, _pack())
    rows = catalog.books(tmp_path, theme_of={"a": "habits"})
    groups = catalog.by_theme(rows)
    assert list(groups) == ["habits"]
    assert [r["slug"] for r in groups["habits"]] == ["a"]
    assert [r["theme"] for r in rows] == ["habits", None]
