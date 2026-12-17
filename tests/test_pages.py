from workflow_fixtures import final_handler
import json
import struct
import zlib
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from test_checks import scanner

from cc import collect, config, db, hydrate, jobs, llm, missions, pages, templates
from cc.pages import Keywords, PageBrief

TODAY = db.utcnow().date().isoformat()
PHONE, IPAD = (1320, 2868), (2064, 2752)


def make_png(path: Path, size=PHONE, text: str = "") -> Path:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", *size, 8, 2, 0, 0, 0))
                     + (chunk(b"tEXt", b"Description\x00" + text.encode()) if text else b"") + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b""))
    return path


def seed(conn, key, name=None, state="APPROVED", version="2", kw=None, ads=None):
    db.set_fact(conn, "demo", f"cpp:{key}", "state", state, "2026-12-01T00:00:00Z", "t")
    db.set_fact(conn, "demo", f"cpp:{key}", "version", version, "2026-12-01T00:00:00Z", "t")
    db.set_fact(conn, "demo", f"cpp:{key}", "name", name or f"CPP-{key} · x", "2026-12-01T00:00:00Z", "t")
    for loc, words in (kw or {}).items():
        db.set_fact(conn, "demo", f"cpp:{key}", f"keywords:{loc}", words, "2026-12-01T00:00:00Z", "t")
    if ads:
        db.set_fact(conn, "demo", f"cpp:{key}", "ad_groups", [{"ad_group_id": i, "ad_group": n, "campaign": "c", "ad": None} for i, n in ads], "2026-12-01T00:00:00Z", "t")


def numbers(conn, name, day=TODAY, **m):
    for metric, v in m.items():
        db.upsert_metric(conn, "demo", day, "asc", metric, v, f"page:{name}")


def adgroup(conn, gid, taps, installs):
    for metric, v in (("taps", taps), ("installs", installs)):
        db.upsert_metric(conn, "demo", TODAY, "appleads", metric, v, f"adgroup:{gid}")


@pytest.fixture
def world(conn):
    seed(conn, "STOIC", name="CPP-STOIC · Stoicism", kw={"en-US": ["seneca"]}, ads=[(11, "INTL Stoic")])
    seed(conn, "MONEY", kw={"en-US": ["financial"]}, ads=[(12, "INTL Money")])
    seed(conn, "BREAKS", name="Learning Breaks")
    numbers(conn, "CPP-STOIC · Stoicism", store_impressions=500, page_views=200, downloads=20)
    numbers(conn, "Default product page", page_views=100, downloads=5)
    adgroup(conn, 11, 150, 12)


# ---- diagnosis and consolidation --------------------------------------------------------------------------------------

def test_diagnose_gives_each_page_its_conversion_against_the_default_and_its_keywords_and_ad_groups(conn, world):
    d = pages.diagnose(conn, "demo")
    s = d["pages"]["STOIC"]
    assert (s["impressions"], s["page_views"], s["downloads"], s["conversion"]) == (500, 200, 20, 0.1)
    assert d["default"]["conversion"] == pytest.approx(0.05) and s["gap"] == pytest.approx(0.05)
    assert s["keywords"] == {"en-US": ["seneca"]} and s["ad_groups"] == [{"id": 11, "name": "INTL Stoic", "taps": 150, "installs": 12}]
    assert (s["taps"], s["installs"], s["theme"]) == (150, 12, "stoic")


def test_a_page_is_enough_only_above_the_views_or_taps_floor(conn, world):
    d = pages.diagnose(conn, "demo")["pages"]
    assert d["STOIC"]["enough"] and not d["MONEY"]["enough"] and d["MONEY"]["conversion"] is None and d["MONEY"]["gap"] is None
    numbers(conn, "CPP-MONEY · x", page_views=99, downloads=9)
    assert not pages.diagnose(conn, "demo")["pages"]["MONEY"]["enough"]
    adgroup(conn, 12, 100, 0)
    assert pages.diagnose(conn, "demo")["pages"]["MONEY"]["enough"]  # the taps floor alone is enough


def test_diagnose_only_counts_the_window(conn, world):
    numbers(conn, "CPP-STOIC · Stoicism", day=(db.utcnow().date() - timedelta(days=40)).isoformat(), page_views=1000)
    assert pages.diagnose(conn, "demo")["pages"]["STOIC"]["page_views"] == 200
    assert pages.diagnose(conn, "demo", days=60)["pages"]["STOIC"]["page_views"] == 1200


def test_diagnose_names_overlapping_keywords_and_idle_pages(conn, world):
    seed(conn, "MIND", kw={"en-US": ["seneca"], "es-MX": ["seneca"]})
    d = pages.diagnose(conn, "demo")
    assert d["overlaps"] == [{"locale": "en-US", "word": "seneca", "pages": ["MIND", "STOIC"]}]  # another locale is another field
    assert d["idle"] == ["BREAKS"]


def test_consolidation_keeps_the_page_with_the_ad_group_and_merges_its_idle_sibling(conn, world):
    seed(conn, "HABITS", kw={"en-US": ["habits"]}, ads=[(13, "INTL Habits")])
    c = pages.consolidation(conn, "demo")
    assert c["roles"] == {"BREAKS": "merge_into:HABITS", "HABITS": "keep", "MONEY": "keep", "STOIC": "keep"}
    assert "already serves this audience" in c["reasons"]["BREAKS"]


def test_consolidation_prefers_the_better_converting_page_when_both_have_enough_data(conn, world):
    seed(conn, "BUSINESS", kw={"en-US": ["growth"]}, ads=[(14, "Biz")])
    numbers(conn, "CPP-MONEY · x", page_views=200, downloads=10)
    numbers(conn, "CPP-BUSINESS · x", page_views=200, downloads=30)
    c = pages.consolidation(conn, "demo")["roles"]
    assert (c["BUSINESS"], c["MONEY"]) == ("keep", "merge_into:BUSINESS")


def test_consolidation_drops_unlisted_and_unseen_pages_but_keeps_a_page_people_see(conn, world):
    seed(conn, "WALL", state="NOT_LISTED")
    seed(conn, "V08-VISUAL")
    seed(conn, "VISUAL")
    numbers(conn, "CPP-VISUAL · x", store_impressions=40)
    c = pages.consolidation(conn, "demo")
    assert (c["roles"]["WALL"], c["roles"]["V08-VISUAL"], c["roles"]["VISUAL"]) == ("drop", "merge_into:VISUAL", "keep")
    assert "no longer has it" in c["reasons"]["WALL"]
    seed(conn, "V08-MIND")
    assert pages.consolidation(conn, "demo")["roles"]["V08-MIND"] == "drop"  # nothing else serves that audience and nobody sees it


# ---- templates --------------------------------------------------------------------------------------------------------

def test_review_card_lists_the_table_and_records_roles_only(conn, world):
    card = templates.build_card(conn, "demo", templates.Draft(template="store_pages.review", title="t", why="Too many pages share little traffic."))
    assert "BREAKS: Drop." in card.why and "STOIC: Keep." in card.why and card.why.startswith("Too many pages") and "writes nothing to App Store Connect" in card.why
    assert [s.type for s in card.steps] == ["pages.record"] and card.steps[0].input["roles"]["STOIC"] == "keep"
    assert card.publishes == [] and not any(s.publishes for s in card.steps)


def test_improve_card_has_the_steps_lock_baseline_and_floor(conn, world):
    d = templates.Draft(template="store_page.improve", title="t", why="w", page_key="CPP-STOIC", keywords=["seneca", "stoic"])
    card = templates.build_card(conn, "demo", d)
    assert [s.type for s in card.steps] == ["pages.brief", "pages.build", "pages.check", "pages.submit", "pages.measure", "pages.result"]
    sub = card.steps[3]
    assert sub.publishes and sub.input == {"page_key": "STOIC", "channels": ["app_store"], "count": 1}
    assert [s.input.get("when") for s in card.steps[4:]] == ["end", "end"] and card.steps[4].input["after_hours"] == 14 * 24
    assert [(p.channel, p.count) for p in card.publishes] == [("app_store", 1)] and card.lock_keys == ["cpp:STOIC"] and card.cooldown_days == 14
    assert (card.target_metric, card.baseline, card.min_sample, card.success_at, card.kill_at) == ("pages.conversion", 0.1, 100, 0.12, 0.08)
    assert card.checks == pages.CHECK_NAMES and card.theme == "stoic" and "seneca" in card.result


def test_improve_card_baseline_falls_back_to_the_default_page_then_to_none(conn, world):
    mk = lambda k: templates.build_card(conn, "demo", templates.Draft(template="store_page.improve", title="t", why="w", page_key=k, keywords=["x"]))
    assert mk("MONEY").baseline == pytest.approx(0.05)
    assert pages.diagnose(conn, "demo")["default"]["conversion"] == pytest.approx(0.05)
    numbers(conn, "CPP-MONEY · x", page_views=100, downloads=0)
    zero = mk("MONEY")
    assert (zero.baseline, zero.success_at, zero.kill_at) == (0.0, None, None)  # a zero baseline gives no lines to judge by
    conn.execute("DELETE FROM metric_daily WHERE dim LIKE 'page:%'")
    c = mk("MONEY")
    assert (c.baseline, c.success_at, c.kill_at) == (None, None, None)


@pytest.mark.parametrize("key,kw,why", [("NOPE", ["x"], "cannot be improved"), ("WALL", ["x"], "cannot be improved"), ("STOIC", [], "keyword group")])
def test_improve_card_refuses_what_it_cannot_run(conn, world, key, kw, why):
    with pytest.raises(ValueError, match=why):
        templates.build_card(conn, "demo", templates.Draft(template="store_page.improve", title="t", why="w", page_key=key, keywords=kw))


def test_improve_card_refuses_a_page_the_owner_merged_or_another_mission_holds(conn, world):
    d = templates.Draft(template="store_page.improve", title="t", why="w", page_key="STOIC", keywords=["x"])
    missions.acquire_locks(conn, "other", ["cpp:STOIC"], db.iso(db.utcnow() + timedelta(days=3)))
    with pytest.raises(ValueError, match="locked by another mission"):
        templates.build_card(conn, "demo", d)
    conn.execute("DELETE FROM mission_lock")
    db.set_fact(conn, "demo", "cpp:STOIC", "role", "merge_into:MONEY", db.iso(), "t")
    with pytest.raises(ValueError, match="merge_into:MONEY"):
        templates.build_card(conn, "demo", d)


# ---- the fake drive and scripts ----------------------------------------------------------------------------------------

@pytest.fixture
def env(conn, world, tmp_path, monkeypatch):
    cfg = yaml.safe_load((config.ROOT / "apps/demo.pages.yaml").read_text())
    cp = tmp_path / "cp"
    slots = [{"key": f"STOIC.IPH.{n}", "file": str(make_png(cp / f"v04/stoic/stoic-0{n}.png"))} for n in range(1, 6)]
    slots.append({"key": "STOIC.IPAD.1", "file": str(make_png(cp / "v04/stoic/ipad-01.png", IPAD))})
    manager = cp / "manager.json"
    manager.write_text(json.dumps({"pages": [{"short": "STOIC", "key": "CPP-STOIC", "state": "APPROVED", "version": "2", "slots": slots}]}))
    make_png(cp / "v08-bright/outputs/stoic/02.png")
    release = tmp_path / "release_next.py"
    release.write_text('PAGES = {"CPP-STOIC": dict(page="x", iphone=ph("philosophy-stoicism"))}\n')
    cfg.update(custom_pages=str(cp), manager=str(manager), claims_scan=scanner(tmp_path), data_dir=str(tmp_path / "data"),
               scripts={"client_dir": str(tmp_path), "python": "py", "release": str(release), "manifest": str(tmp_path / "manifest.py"), "keyword_links": "k.py"})
    monkeypatch.setattr(pages, "pcfg", lambda app: cfg)
    state = SimpleNamespace(cfg=cfg, ran=[], applied=False, release=release, manager=manager, cp=cp, tmp=tmp_path, plan="CPP-STOIC: v2 APPROVED -> new version\nDRY RUN: nothing written.")

    def fake_run(cmd, cwd=None):
        state.ran.append(cmd)
        if "--apply" in cmd:
            state.applied = True
        if cmd[1] == cfg["scripts"]["manifest"] and state.applied:
            m = json.loads(manager.read_text())
            m["pages"][0].update(state="WAITING_FOR_REVIEW", version="3")
            manager.write_text(json.dumps(m))
        return state.plan if cmd[1] == cfg["scripts"]["release"] else ""
    monkeypatch.setattr(pages, "_run", fake_run)
    return state


def good_brief(env, **kw) -> PageBrief:
    return PageBrief(**{**dict(page_key="STOIC", promise="Watch the Stoics' big ideas as short films", order=[f"STOIC.IPH.{n}" for n in range(1, 6)],
                               promo_text="Stoic philosophy as short illustrated films and picture cards.", keywords=[Keywords(locale="en-US", words=["seneca", "stoic"])],
                               needs_new_art=[]), **kw})


def mission(conn):
    card = templates.build_card(conn, "demo", templates.Draft(template="store_page.improve", title="t", why="w", page_key="STOIC", keywords=["seneca"]))
    mid = missions.propose(conn, app="demo", card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(card.model_dump()))
    missions.start(conn, mid)
    return mid


def call(conn, handler, mid, input=None, dry=False, key=None):
    inp = {"page_key": "STOIC", "keywords": ["seneca"], **(input or {})}
    jid = jobs.enqueue(conn, "x", inp, app="demo", mission_id=mid, idem_key=key or f"{mid}:1:9:{handler.__name__}", dry_run=dry)
    return handler(jobs.Ctx(conn, conn.execute("SELECT * FROM job WHERE id=?", (jid,)).fetchone(), inp, dry, config.cfg()))


def fake_llm(monkeypatch, brief):
    calls = []
    monkeypatch.setattr(llm, "call", lambda role, **kw: calls.append((role, kw)) or SimpleNamespace(parsed=brief, cost_usd=0.0))
    return calls


def asset(conn, mid):
    return conn.execute("SELECT * FROM asset WHERE id=?", (f"{mid}-page",)).fetchone()


def with_brief(conn, env, monkeypatch, **kw):
    mid = mission(conn)
    fake_llm(monkeypatch, good_brief(env, **kw))
    call(conn, pages.brief, mid)
    return mid


# ---- record and brief ---------------------------------------------------------------------------------------------------

def test_a_yes_on_the_review_card_records_roles_as_facts_and_finishes(conn, world):
    card = templates.build_card(conn, "demo", templates.Draft(template="store_pages.review", title="t", why="w"))
    mid = missions.propose(conn, app="demo", card=card)
    missions.decide(conn, mid, "yes", missions.card_sig(card.model_dump()))
    missions.start(conn, mid)
    assert jobs.run_due(conn)[0]["status"] == "done"
    assert db.fact_at(conn, "demo", "cpp:BREAKS", "role") == "drop" and db.fact_at(conn, "demo", "cpp:STOIC", "role") == "keep"
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] == "done"


def test_brief_calls_the_worker_with_the_diagnosis_and_existing_assets_and_stores_it(conn, env, monkeypatch):
    mid = mission(conn)
    calls = fake_llm(monkeypatch, good_brief(env))
    out = call(conn, pages.brief, mid, dry=True)
    assert out["would_call"] == pages.PROMPT and calls == [] and asset(conn, mid) is None
    call(conn, pages.brief, mid)
    role, kw = calls[0]
    payload = json.loads(kw["user_content"])
    assert role == "worker" and kw["schema"] is PageBrief and kw["prompt_name"] == pages.PROMPT
    assert payload["page"]["conversion"] == 0.1 and payload["keywords"] == ["seneca"] and payload["order_len"] == 5
    assert payload["assets"]["STOIC.IPH.1"]["size"] == "1320x2868" and "v08-bright/outputs/stoic/02.png" in payload["assets"]
    row = asset(conn, mid)
    assert row["status"] == "written" and json.loads(row["tags"])["brief"]["order"][0] == "STOIC.IPH.1" and json.loads(row["tags"])["version_before"] == 2


def test_brief_is_resumable_and_refuses_a_brief_for_another_page(conn, env, monkeypatch):
    mid = mission(conn)
    calls = fake_llm(monkeypatch, good_brief(env, page_key="MONEY"))
    with pytest.raises(ValueError, match="not STOIC"):
        call(conn, pages.brief, mid)
    fake_llm(monkeypatch, good_brief(env))
    call(conn, pages.brief, mid)
    again = fake_llm(monkeypatch, good_brief(env))
    assert call(conn, pages.brief, mid, key="again")["note"] and again == [] and calls  # the second run makes no call


# ---- build ----------------------------------------------------------------------------------------------------------------

def test_build_writes_the_plan_and_a_handoff_and_pauses_because_the_script_holds_its_inputs(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch, needs_new_art=["a first screenshot that shows the stoicism film"])
    with pytest.raises(jobs.PauseMission, match="needs a Claude session") as e:
        call(conn, pages.build, mid)
    handoff = Path(str(e.value).split(": ", 1)[1])
    text = handoff.read_text()
    plan = json.loads((env.tmp / "data/pages" / mid / "order.json").read_text())
    assert handoff == config.handoffs_dir() / f"{mid}.md" and plan["command"][-1] == "CPP-STOIC" and len(plan["iphone"]) == 5
    assert plan["iphone"][0] in text and "Stoic philosophy as short" in text and "stoicism film" in text and "Never run it with `--apply`" in text
    assert "seneca" in text and "k.py" in text
    assert env.release.read_text().startswith('PAGES = {"CPP-STOIC": dict(page="x"')  # the owner's script is not edited
    assert asset(conn, mid)["status"] == "written"


def test_build_is_ready_once_the_script_holds_the_plan_and_dry_run_writes_nothing(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch)
    out = call(conn, pages.build, mid, dry=True)
    assert out["script_ready"] is False and not (env.tmp / "data").exists()
    plan = json.dumps([str(Path(env.cp / f"v04/stoic/stoic-0{n}.png")) for n in range(1, 6)]) + " Stoic philosophy as short illustrated films and picture cards."
    env.release.write_text(env.release.read_text() + plan)
    out = call(conn, pages.build, mid, key="again")
    assert out["ready"] and out["command"][-1] == "CPP-STOIC" and asset(conn, mid)["status"] == "built"


def test_build_refuses_files_that_do_not_exist(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch, order=["STOIC.IPH.1", "ghost.png", "STOIC.IPH.3", "STOIC.IPH.4", "STOIC.IPH.5"])
    with pytest.raises(ValueError, match="ghost.png"):
        call(conn, pages.build, mid)


# ---- check ------------------------------------------------------------------------------------------------------------

def reasons(conn, env, **kw) -> list[str]:
    return pages.check_page(conn, "demo", "STOIC", "m_x", good_brief(env, **kw))


def test_a_good_brief_passes_every_check(conn, env):
    assert reasons(conn, env) == []


@pytest.mark.parametrize("promo", ["Start free with a preview", "Only $4.99 a month", "Try a 7-day trial", "30 % off today", "Get a discount", "The price of reading",
                                   "Listen offline anywhere", "The best summaries", "Unlimited books", "Books for 7 days"])
def test_price_trial_free_discount_and_never_say_words_are_refused_in_the_promo(conn, env, promo):
    assert any("promo text says" in r for r in reasons(conn, env, promo_text=promo))


def test_words_that_only_contain_a_banned_word_are_fine(conn, env):
    assert reasons(conn, env, promo_text="Freedom, priceless wisdom and bestselling authors, by the Stoics.") == []


def test_text_inside_a_screenshot_is_scanned_and_unreadable_art_is_refused(conn, env, monkeypatch):  # REVIEW R55
    from cc import pricewords
    monkeypatch.setattr(pricewords, "image_text", lambda path, timeout=60: "Start your FREE trial")
    assert any("the picture itself says 'free'" in r for r in reasons(conn, env))
    monkeypatch.setattr(pricewords, "image_text", lambda path, timeout=60: None)
    assert any("could not be read" in r for r in reasons(conn, env))


def test_promo_text_is_held_to_the_length_the_script_asserts(conn, env):
    assert any("limit 170" in r for r in reasons(conn, env, promo_text="a " * 100))


def test_a_screenshot_whose_name_or_metadata_carries_a_price_is_refused(conn, env):
    make_png(env.cp / "v06-x/iphone/cpp-stoic-iphone-01.png")
    make_png(env.cp / "v06-x/iphone/cpp-stoic-iphone-free.png")
    make_png(env.cp / "v06-x/iphone/cpp-stoic-iphone-02.png", text="Start free for 7 days")
    order = ["STOIC.IPH.2", "STOIC.IPH.3", "STOIC.IPH.4", "STOIC.IPH.5"]
    assert reasons(conn, env, order=[*order, "v06-x/iphone/cpp-stoic-iphone-01.png"]) == []
    assert any("'free'" in r and "iphone-free" in r for r in reasons(conn, env, order=[*order, "v06-x/iphone/cpp-stoic-iphone-free.png"]))
    meta = reasons(conn, env, order=[*order, "v06-x/iphone/cpp-stoic-iphone-02.png"])
    assert any("'free'" in r for r in meta) and any("7 days" in r for r in meta)


def test_screenshots_must_exist_have_an_iphone_size_and_be_five(conn, env):
    assert any("ghost.png: file not found" in r for r in reasons(conn, env, order=["ghost.png", *good_brief(env).order[1:]]))
    assert any("STOIC.IPAD.1: size 2064x2752 is not an iPhone size" in r for r in reasons(conn, env, order=["STOIC.IPAD.1", *good_brief(env).order[1:]]))
    make_png(env.cp / "v06-x/iphone/cpp-stoic-iphone-09.png", (1080, 1920))
    assert any("1080x1920" in r for r in reasons(conn, env, order=["v06-x/iphone/cpp-stoic-iphone-09.png", *good_brief(env).order[1:]]))
    assert any("exactly 5" in r for r in reasons(conn, env, order=good_brief(env).order[:3]))


def test_the_claims_scanner_runs_over_the_promo_and_allows_no_claim(conn, env, tmp_path, monkeypatch):
    env.cfg["claims_scan"] = scanner(tmp_path, flag="SCANHIT")
    assert any(r.startswith("claim TRI") for r in reasons(conn, env, promo_text="SCANHIT: learn faster"))
    env.cfg["claims_scan"] = str(tmp_path / "missing.py")
    assert any("scanner not found" in r for r in reasons(conn, env))  # fails closed


def test_keywords_are_single_words_inside_the_field_limit_and_not_on_another_page(conn, env):
    ok = lambda *w, loc="en-US": reasons(conn, env, keywords=[Keywords(locale=loc, words=list(w))])
    assert ok("seneca", "stoic") == [] and ok("marcus", loc="es-MX") == []
    assert any("en-US keywords" in r for r in ok("self help"))
    assert any("en-US keywords" in r for r in ok("a,b"))
    assert any("en-US keywords" in r for r in ok("stoic", "stoic"))
    assert any("financial" in r for r in ok("financial"))  # linked to MONEY already
    assert any("en-US keywords" in r for r in ok(*[f"word{i:02d}" for i in range(15)]))  # over 100 characters


def test_a_page_locked_by_another_mission_is_refused(conn, env):
    missions.acquire_locks(conn, "m_x", ["cpp:STOIC"], db.iso(db.utcnow() + timedelta(days=3)))
    assert reasons(conn, env) == []  # its own lock is fine
    conn.execute("UPDATE mission_lock SET mission_id='other'")
    assert any("locked by another mission" in r for r in reasons(conn, env))


def test_check_handler_marks_the_asset_pauses_on_failure_and_on_busy_review_slots(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch)
    assert call(conn, pages.check, mid, dry=True) == {"passed": True, "reasons": [], "review": None}
    assert call(conn, pages.check, mid) == {"passed": True} and asset(conn, mid)["status"] == "checked"
    seed(conn, "SHELF", state="WAITING_FOR_REVIEW")
    seed(conn, "MAIN", state="IN_REVIEW")
    with pytest.raises(jobs.PauseMission, match="both review slots are busy"):
        call(conn, pages.check, mid, key="again")
    conn.execute("UPDATE asset SET tags=json_set(tags, '$.brief.promo_text', 'Only $5') WHERE id=?", (f"{mid}-page",))
    with pytest.raises(jobs.PauseMission, match="page failed its checks.*promo text says '\\$'"):
        call(conn, pages.check, mid, key="third")
    assert asset(conn, mid)["status"] == "held"


def test_check_pauses_when_the_page_itself_is_in_review(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch)
    db.set_fact(conn, "demo", "cpp:STOIC", "state", "IN_REVIEW", db.iso(), "t")
    with pytest.raises(jobs.PauseMission, match="itself in review"):
        call(conn, pages.check, mid)


# ---- submit -----------------------------------------------------------------------------------------------------------

def test_submit_dry_run_runs_only_the_scripts_own_dry_run(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch)
    out = call(conn, pages.submit, mid, dry=True)
    assert out["script_dry_run"] == env.plan and out["would_run"][-2].endswith("--apply") and out["would_run"][-1].startswith(f"--owner-go={mid} approved 20")
    assert all("--apply" not in c for c in env.ran) and [c[-1] for c in env.ran] == ["CPP-STOIC"] and not env.applied


def test_submit_applies_once_with_the_owner_go_and_verifies_through_the_manifest(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch)
    out = call(conn, pages.submit, mid)
    applies = [c for c in env.ran if "--apply" in c]
    assert len(applies) == 1 and applies[0][2:] == ["CPP-STOIC", "--apply", f"--owner-go={mid} approved {conn.execute('SELECT approved_at FROM mission WHERE id=?', (mid,)).fetchone()[0]}"]
    assert out["submitted"] == {"state": "WAITING_FOR_REVIEW", "version": "3"} and asset(conn, mid)["status"] == "submitted"
    assert call(conn, pages.submit, mid, key="again")["submitted"] == out["submitted"]
    assert len([c for c in env.ran if "--apply" in c]) == 1  # the receipt was found: nothing is submitted twice


def test_submit_refuses_when_the_script_would_skip_the_page(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch)
    env.plan = "CPP-STOIC: v3 IN_REVIEW -> SKIP (locked)"
    with pytest.raises(RuntimeError, match="would skip STOIC"):
        call(conn, pages.submit, mid)
    assert not env.applied


# ---- measure and result -------------------------------------------------------------------------------------------------

def test_measure_refreshes_the_numbers_and_the_page_facts(conn, env, monkeypatch):
    mid, seen = mission(conn), []
    assert call(conn, pages.measure, mid, dry=True)["would_collect"] == ["asc", "appleads"]
    monkeypatch.setattr(collect, "run", lambda conn, app, src, days=3: seen.append((src, days)) or {"asc": {"rows": 4, "error": None}, "appleads": {"rows": 2, "error": None}})
    monkeypatch.setattr(hydrate, "run", lambda conn, app, part: {"pages": part})
    out = call(conn, pages.measure, mid)
    assert seen == [(["asc", "appleads"], 30)] and out["collected"] == {"asc": 4, "appleads": 2}


def submitted(conn, env, monkeypatch):
    mid = with_brief(conn, env, monkeypatch)
    call(conn, pages.submit, mid)
    return mid


def test_result_waits_while_apple_has_not_decided(conn, env, monkeypatch):
    mid = submitted(conn, env, monkeypatch)
    db.set_fact(conn, "demo", "cpp:STOIC", "state", "WAITING_FOR_REVIEW", db.iso(), "t")
    assert "still in review" in call(conn, pages.result, mid)["waiting"]
    assert conn.execute("SELECT COUNT(*) FROM job WHERE type='pages.result' AND idem_key LIKE ?", (f"{mid}:end:result-wait-%",)).fetchone()[0] == 1
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] != "done"


def test_result_judges_conversion_since_submission_against_the_baseline(conn, env, monkeypatch):
    mid = submitted(conn, env, monkeypatch)
    numbers(conn, "CPP-STOIC · Stoicism", page_views=300, downloads=60)  # replaces today's 200 / 20: 60 / 300
    out = final_handler(call,conn, pages.result, mid)
    m = conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    res = json.loads(m["result"])
    assert out["verdict"] == "scale" and m["status"] == "done" and res["conversion"] == pytest.approx(0.2) and res["page_views"] == 300
    assert res["baseline"] == 0.1 and res["version_before"] == 2 and res["changed"]["order"][0] == "STOIC.IPH.1" and res["changed"]["promo_text"].startswith("Stoic")


def test_result_is_inconclusive_below_the_sample_floor_and_kills_a_worse_page(conn, env, monkeypatch):
    mid = submitted(conn, env, monkeypatch)
    conn.execute("DELETE FROM metric_daily WHERE dim='page:CPP-STOIC · Stoicism'")
    numbers(conn, "CPP-STOIC · Stoicism", page_views=50, downloads=0)
    assert call(conn, pages.result, mid)["verdict"] == "inconclusive"
    conn.execute("DELETE FROM mission_lock")
    conn.execute("UPDATE mission SET status='done' WHERE status IN ('approved','running','paused')")  # the same work twice at once is refused
    numbers(conn, "CPP-STOIC · Stoicism", page_views=200, downloads=20)
    mid2 = submitted(conn, env, monkeypatch)
    numbers(conn, "CPP-STOIC · Stoicism", page_views=450, downloads=0)
    assert call(conn, pages.result, mid2, key="b")["verdict"] == "kill"


def test_result_dry_run_changes_nothing(conn, env, monkeypatch):
    mid = submitted(conn, env, monkeypatch)
    assert call(conn, pages.result, mid, dry=True)["would_finish"] == mid
    assert conn.execute("SELECT status FROM mission WHERE id=?", (mid,)).fetchone()[0] != "done"


def test_every_page_handler_is_registered_and_gated():
    for t in ("pages.record", "pages.brief", "pages.build", "pages.check", "pages.submit", "pages.measure", "pages.result"):
        assert jobs._HANDLERS[t][1] is True
    assert {"store_pages.review", "store_page.improve"} <= set(templates.TEMPLATES)
