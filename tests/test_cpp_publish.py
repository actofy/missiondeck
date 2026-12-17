"""Publish (cc/cpp_publish.py): the plan from CPP Studio and the saved store read, the card, the brief, the writer and the read-back.
No network: App Store Connect is a fake that records every call."""
import hashlib
import json
import struct
import zlib
from pathlib import Path

import pytest

from cc import config, constitution, cpp_publish, cpp_studio, db, jobs, missions, stores

PHONE, IPAD = (1290, 2796), (2064, 2752)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """A test that reaches App Store Connect hands in its fake; nothing here opens a real client."""
    def refuse():
        raise AssertionError("a test tried to open a real App Store Connect client")
    monkeypatch.setattr(stores, "client", refuse)


def png(path: Path, size, color: int) -> dict:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", *size, 8, 2, 0, 0, 0)) + chunk(b"tEXt", bytes([color])) + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")
    path.write_bytes(raw)
    return {"path": path.name, "sha256": hashlib.sha256(raw).hexdigest(), "dimensions": list(size), "md5": hashlib.md5(raw).hexdigest()}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    root = tmp_path / "source" / "redesign-book-discovery-v4"
    root.mkdir(parents=True)
    shots = {"iphone": [png(root / f"p{i}.png", PHONE, i) for i in range(2)], "ipad": [png(root / f"i{i}.png", IPAD, 10 + i) for i in range(2)]}
    seq = {d: [{"path": s["path"], "sha256": s["sha256"], "dimensions": s["dimensions"], "position": n + 1, "label": f"Screen {n + 1}"} for n, s in enumerate(v)] for d, v in shots.items()}
    manifest = {"version": 4, "publish_eligible": False,
                "surfaces": [{"surface": "default1.7.0", "page_id": None, "intent_key": "main"}, {"surface": "CPP-MAIN", "page_id": "pm", "intent_key": "main"},
                             {"surface": "CPP-STOIC", "page_id": "ps", "intent_key": "stoic"}, {"surface": "CPP-GONE", "page_id": "px", "intent_key": "stoic"}],
                "families": {"main": {"sequences": seq}, "stoic": {"sequences": seq}}}
    (root / "final-output-manifest.json").write_text(json.dumps(manifest))
    reg = cpp_studio.Registry(tmp_path / "cppdata", tmp_path / "source")
    reg.import_one("redesign-book-discovery-v4")
    monkeypatch.setattr(cpp_studio, "serving", lambda: reg)
    monkeypatch.setattr(cpp_studio, "studio_app", lambda: "demo")
    return {"reg": reg, "shots": shots}


@pytest.fixture
def snap(conn):
    stores.put(conn, "demo", "ios", "page", "pm", {"id": "pm", "name": "CPP-MAIN · Main", "versions": [{"version": "3", "state": "APPROVED"}, {"version": "2", "state": "REPLACED_WITH_NEW_VERSION"}]}, "api")
    stores.put(conn, "demo", "ios", "page", "ps", {"id": "ps", "name": "CPP-STOIC · Stoic", "versions": [{"version": "4", "state": "WAITING_FOR_REVIEW"}]}, "api")
    stores.put(conn, "demo", "ios", "versions", "all", {"versions": [], "live": {"version": "1.7.0"}, "editable": None}, "api")
    return conn


def test_plan_lists_the_pages_with_their_files_and_says_why_others_are_left(conn, studio, snap):
    p = cpp_publish.plan(conn, "demo")
    assert [x["page_id"] for x in p["pages"]] == ["pm"]
    page = p["pages"][0]
    assert page["action"] == "new version" and page["design"]["label"] == "V4" and page["kept"] == cpp_publish.KEPT
    assert [s["md5"] for s in page["sets"]["APP_IPHONE_67"]] == [s["md5"] for s in studio["shots"]["iphone"]]
    why = {s["name"]: s["why"] for s in p["skipped"]}
    assert "1.7.0 is live and there is no editable version" in why["default1.7.0"]
    assert "in App Review" in why["CPP-STOIC · Stoic"] and "not in App Store Connect" in why["CPP-GONE"]
    assert any("concepts" in n for n in p["notes"]) and any("nothing is submitted" in n.lower() for n in p["notes"])
    assert len(p["fingerprint"]) == 16 and cpp_publish.plan(conn, "demo")["fingerprint"] == p["fingerprint"]


def test_a_screenshot_apple_does_not_take_keeps_the_page_out(conn, studio, snap, tmp_path):
    bad = png(tmp_path / "source/redesign-book-discovery-v4/bad.png", (4, 6), 99)
    m = json.loads((tmp_path / "source/redesign-book-discovery-v4/final-output-manifest.json").read_text())
    m["families"]["main"]["sequences"]["iphone"][0].update(path="bad.png", sha256=bad["sha256"], dimensions=[4, 6])
    (tmp_path / "source/redesign-book-discovery-v4/final-output-manifest.json").write_text(json.dumps(m))
    studio["reg"].import_one("redesign-book-discovery-v4")
    p = cpp_publish.plan(conn, "demo")
    assert p["pages"] == [] and any("4x6 is not one App Store Connect accepts" in s["why"] for s in p["skipped"])


def test_another_app_or_no_library_plans_nothing(conn, studio, monkeypatch):
    assert cpp_publish.plan(conn, "other")["pages"] == []
    monkeypatch.setattr(cpp_studio, "serving", lambda: None)
    assert "not been imported" in cpp_publish.plan(conn, "demo")["notes"][0]


@pytest.fixture
def card(conn, studio, snap, monkeypatch):
    def no_review(*a, **k):
        raise AssertionError("an owner-asked card is not put through the Constitution's review")
    monkeypatch.setattr(constitution, "review", no_review)
    fp = cpp_publish.plan(conn, "demo")["fingerprint"]
    return cpp_publish.make_card(conn, "demo", fp)["id"]


def test_the_card_holds_the_plan_waits_for_a_yes_and_refuses_a_changed_list_or_a_second_card(conn, card, monkeypatch):
    m = conn.execute("SELECT * FROM mission WHERE id=?", (card,)).fetchone()
    c = json.loads(m["card"])
    assert m["status"] == "waiting" and c["template"] == cpp_publish.TEMPLATE and [s["type"] for s in c["steps"]] == ["cpp.publish_brief", "cpp.publish_readback"]
    assert c["steps"][0]["input"]["pages"][0]["page_id"] == "pm" and "not submitted for review" in c["result"]
    assert c.get("target_metric") is None and c.get("min_sample") is None and json.loads(m["critic"])["by"] == "owner"  # a task, not an experiment
    with pytest.raises(ValueError, match="already open"):
        cpp_publish.make_card(conn, "demo", c["steps"][0]["input"]["fingerprint"])
    conn.execute("UPDATE mission SET status='declined' WHERE id=?", (card,))
    with pytest.raises(ValueError, match="changed since Publish showed them"):
        cpp_publish.make_card(conn, "demo", "0" * 16)


def test_the_queue_card_says_in_a_line_per_page_what_will_be_published(conn, card):
    from cc import api
    m = next(m for m in missions.list_waiting(conn, "demo") if m["id"] == card)
    ch = api._card(conn, m)["publish_changes"]
    assert ch["pages"] == [{"name": "CPP-MAIN · Main", "change": "new version from v3; screenshots replaced with Main V4", "screens": 'iPhone 6.7" 2 · iPad 13" 2'}]
    assert ch["screens"] == [{"design": "Main V4", "labels": ["Screen 1", "Screen 2"]}]
    assert "deep link" in ch["kept"] and "Not submitted for App Review" in ch["kept"]
    assert [s["name"] for s in ch["skipped"]] == ["default1.7.0", "CPP-STOIC · Stoic", "CPP-GONE"]
    assert cpp_publish.changes({"template": "aso.lane", "steps": []}) is None


def approve(conn, mid):
    missions.decide(conn, mid, "yes", conn.execute("SELECT card_sig FROM mission WHERE id=?", (mid,)).fetchone()["card_sig"])
    missions.start(conn, mid)


def run_step(conn, mid, kind, handler, **kw):
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (mid,)).fetchone()["card"])
    inp = next(s["input"] for s in card["steps"] if s["type"] == kind)
    jid = jobs.enqueue(conn, kind, inp, app="demo", mission_id=mid, idem_key=f"{mid}:test:{kind}")
    return handler(jobs.Ctx(conn, conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone(), inp, False, config.cfg()), **kw)


def at_session(conn, mid):
    """The card approved and paused at its Claude session, as the job runner leaves it."""
    approve(conn, mid)
    with pytest.raises(jobs.PauseMission) as e:
        run_step(conn, mid, "cpp.publish_brief", cpp_publish.brief)
    missions.pause(conn, mid, str(e.value))


def test_the_brief_waits_for_a_claude_session_until_a_written_receipt_is_there(conn, card):
    approve(conn, card)
    with pytest.raises(jobs.PauseMission, match="Claude session") as e:
        run_step(conn, card, "cpp.publish_brief", cpp_publish.brief)
    path = Path(str(e.value).split(": ", 1)[1])
    text = path.read_text()
    assert path == config.handoffs_dir() / f"{card}.md" and f"cc cpp publish --card {card}" in text and "--submit" in text and "CPP-MAIN" in text
    db.set_setting(conn, f"cpp_publish.{card}", json.dumps({"applied": True, "at": "now", "pages": [{"name": "CPP-MAIN"}]}))
    assert "written from a Claude session" in run_step(conn, card, "cpp.publish_brief", cpp_publish.brief)["summary"]


class Resp:
    def __init__(self, body=None, status=200):
        self.status_code, self._body = status, body
        self.content = json.dumps(body).encode() if body is not None else b""
        self.text = self.content.decode()

    def json(self):
        return self._body


class FakeASC:
    """Just enough of App Store Connect: one approved page version with an en-US and an es-MX language."""
    def __init__(self, state="APPROVED"):
        self.calls, self.state, self.shots, self.n = [], state, {}, 0

    def request(self, method, url, headers=None, params=None, json=None, content=None, timeout=None):
        path = url.replace(stores.ASC, "")
        self.calls.append((method, path))
        if url.startswith("https://upload.test/"):
            return Resp(None)
        if method == "GET" and path.endswith("appCustomProductPageVersions"):
            vs = [{"id": "v3", "attributes": {"version": "3", "state": self.state}}] + ([{"id": "v4", "attributes": {"version": "4", "state": "PREPARE_FOR_SUBMISSION"}}] if ("POST", "appCustomProductPageVersions") in self.calls else [])
            return Resp({"data": vs})
        if method == "POST" and path == "appCustomProductPageVersions":
            return Resp({"data": {"id": "v4"}})
        if method == "GET" and path.endswith("appCustomProductPageLocalizations"):
            return Resp({"data": [{"id": "us", "attributes": {"locale": "en-US"}}, {"id": "mx", "attributes": {"locale": "es-MX"}}]})
        if method == "GET" and path == "appCustomProductPageLocalizations/us/appScreenshotSets":
            return Resp({"data": [{"id": "set-ph", "attributes": {"screenshotDisplayType": "APP_IPHONE_67"}}]})
        if method == "GET" and path == "appCustomProductPageLocalizations/mx/appScreenshotSets":
            return Resp({"data": [{"id": "set-mx", "attributes": {"screenshotDisplayType": "APP_IPHONE_67"}}]})
        if method == "POST" and path == "appScreenshotSets":
            return Resp({"data": {"id": "set-pad"}})
        if method == "GET" and path.startswith("appScreenshotSets/") and path.endswith("/appScreenshots"):
            sid = path.split("/")[1]
            return Resp({"data": [{"id": i, "attributes": {"sourceFileChecksum": m, "assetDeliveryState": {"state": "COMPLETE"}}} for i, m in self.shots.get(sid, [("old", "x")])]})
        if method == "POST" and path == "appScreenshots":
            self.n += 1
            return Resp({"data": {"id": f"s{self.n}", "attributes": {"uploadOperations": [{"method": "PUT", "url": "https://upload.test/x", "offset": 0, "length": 10, "requestHeaders": []}]}}})
        if method == "GET" and path.startswith("appScreenshots/"):
            return Resp({"data": {"attributes": {"assetDeliveryState": {"state": "COMPLETE"}}}})
        if method in ("PATCH", "DELETE"):
            return Resp(None)
        raise AssertionError(f"unexpected {method} {path}")

    def close(self):
        pass


@pytest.fixture
def asc(monkeypatch):
    monkeypatch.setattr(stores, "asc_token", lambda *a: "t")
    monkeypatch.setattr(stores, "scfg", lambda: {"asc_pause_s": 0, "timeout_s": 5})
    return FakeASC()


def test_the_dry_run_only_reads(conn, card, asc):
    out = cpp_publish.apply(conn, card, http=asc, say=lambda *_: None)
    assert out["pages"][0]["mode"] == "new version" and out["pages"][0]["would"] == {'iPhone 6.7"': 2, 'iPad 13"': 2}
    assert {m for m, _ in asc.calls} == {"GET"} and db.get_setting(conn, f"cpp_publish.{card}") is None


def test_writing_needs_an_approved_card_at_its_claude_session_and_the_owners_words(conn, card, asc):
    with pytest.raises(cpp_publish.Refused, match="writes only when approved"):
        cpp_publish.apply(conn, card, write=True, owner_go="yes", http=asc, say=lambda *_: None)
    at_session(conn, card)
    with pytest.raises(cpp_publish.Refused, match="owner-go"):
        cpp_publish.apply(conn, card, write=True, owner_go="", http=asc, say=lambda *_: None)
    with pytest.raises(cpp_publish.Refused, match="review"):
        cpp_publish.apply(conn, card, write=True, owner_go="yes publish", submit=True, http=asc, say=lambda *_: None)
    assert asc.calls == []


def test_the_write_makes_a_new_version_replaces_en_us_sets_clears_other_languages_and_never_submits(conn, card, asc):
    at_session(conn, card)
    out = cpp_publish.apply(conn, card, write=True, owner_go="yes, publish them", http=asc, sleep=lambda *_: None, say=lambda *_: None)
    rec = out["pages"][0]
    assert not rec.get("error"), rec
    assert rec["mode"] == "new version" and rec["version_id"] == "v4" and rec["other_languages_cleared"] == ["es-MX"]
    assert ("POST", "appCustomProductPageVersions") in asc.calls and ("DELETE", "appScreenshotSets/set-mx") in asc.calls
    assert ("DELETE", "appScreenshots/old") in asc.calls and ("POST", "appScreenshotSets") in asc.calls  # the iPad set did not exist
    assert sum(c == ("POST", "appScreenshots") for c in asc.calls) == 4
    assert not any("reviewSubmission" in p for _, p in asc.calls)
    assert not any(m == "PATCH" and ("Localizations/" in p or p.startswith("appCustomProductPageVersions/") or p.startswith("appCustomProductPages/")) for m, p in asc.calls)  # no text, link or name
    assert json.loads(db.get_setting(conn, f"cpp_publish.{card}"))["applied"] is True


def test_a_page_in_review_is_skipped_by_the_writer(conn, card, monkeypatch):
    monkeypatch.setattr(stores, "asc_token", lambda *a: "t")
    monkeypatch.setattr(stores, "scfg", lambda: {"asc_pause_s": 0, "timeout_s": 5})
    out = cpp_publish.apply(conn, card, http=FakeASC(state="IN_REVIEW"), say=lambda *_: None)
    assert "only an approved page or its own draft" in out["pages"][0]["skipped"]


def test_the_read_back_judges_each_page_by_checksum_and_finishes_the_card(conn, card, asc, studio, monkeypatch):
    planned = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (card,)).fetchone()["card"])["steps"][0]["input"]["pages"][0]
    want = {t: [s["md5"] for s in v] for t, v in planned["sets"].items()}
    ok = cpp_publish.judge_page(planned, {"version": "4", "state": "PREPARE_FOR_SUBMISSION", "sets": want})
    assert ok["result"] == "ready, not submitted"
    off = cpp_publish.judge_page(planned, {"version": "3", "state": "APPROVED", "sets": {"APP_IPHONE_67": ["x"]}})
    assert off["result"] == "not changed" and "0 of 2 match" in off["detail"]
    monkeypatch.setattr(cpp_publish, "read_back", lambda http, pid: {"version": "4", "state": "PREPARE_FOR_SUBMISSION", "sets": want})
    monkeypatch.setattr(stores, "client", lambda: asc)
    at_session(conn, card)
    db.set_setting(conn, f"cpp_publish.{card}", json.dumps({"applied": True, "at": "now", "pages": [{"name": "CPP-MAIN"}]}))
    missions.resume(conn, card)  # "I ran it in a Claude session": the brief sees the receipt, then the read-back runs
    jobs.run_due(conn)
    jobs.run_due(conn)
    last = cpp_publish.last(conn, "demo")
    assert last["status"] == "done" and last["pages"][0]["result"] == "ready, not submitted"
