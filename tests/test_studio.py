"""Tests for the E2E UGC & Winning Reels Studio (cc/studio.py), Langfuse prompt override,
pluggable video engines, approval blueprints, and modular Meta Ads Matrix (cc/ads.py)."""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from cc import ads, config, constitution, jobs, llm, missions, studio
from cc.web import create_app


def _sample_concept(angle="Stop buying 300-page books you never finish", book="014-autobiography-of-benjamin-franklin", hook_id="stop-buying-300p", body_id="franklin-ch1", cta_id="preview-free"):
    return studio.StudioConcept(
        thought="Top book-app UGC ads open on a relatable guilt confession before showing instant visual clarity.",
        archetype="ugc_confession",
        angle=angle,
        channel="instagram",
        book=book,
        chapter=1,
        hook="I stopped buying 300-page books I never finish.",
        beats=[
            studio.Beat(sec="0-3s", visual="Creator holding unread stack of books", spoken="I stopped buying 300-page books I never finish.", overlay="Stop buying unread books"),
            studio.Beat(sec="3-14s", visual="Cutaway to Demo visual film of Benjamin Franklin", spoken="Instead I watch the core ideas as short visual films in Demo.", overlay="Watch ideas visually"),
            studio.Beat(sec="14-20s", visual="Demo preview screen", spoken="Start free with a preview.", overlay="Start free with a preview"),
        ],
        cta="Start free with a preview in Demo.",
        caption="I stopped buying 300-page books I never finish. Start free with a preview in Demo.",
        title="Stop buying 300-page books",
        hook_id=hook_id,
        body_id=body_id,
        cta_id=cta_id,
    )


@pytest.fixture
def web(conn, tmp_path, monkeypatch):
    monkeypatch.setitem(config.cfg(), "drive_root", str(tmp_path / "drive"))
    (tmp_path / "drive" / "store").mkdir(parents=True)
    client = TestClient(create_app(), base_url=f"http://127.0.0.1:{config.cfg()['port']}")
    return client, (config.db_path().parent / "web.token").read_text().strip()


def auth(token):
    return {"X-CC-Token": token, "Origin": f"http://127.0.0.1:{config.cfg()['port']}"}


def test_prompt_comes_from_langfuse(conn, monkeypatch):
    monkeypatch.setattr(llm, "prompt_text", lambda name, offline=False: ("Langfuse prompt body for Demo UGC reels.", 7))
    info = studio.prompt_info(conn, "demo", offline=False)
    assert info["source"] == "langfuse" and info["version"] == 7 and not info["has_override"]


def test_engine_catalog_reports_ready_and_missing_keys_without_values(monkeypatch):
    monkeypatch.setattr(studio.sources, "has_key", lambda s: not s["env"] or s["id"] in ("cartesia", "veo"))
    by_id = {e["id"]: e for e in studio.engine_catalog()}
    assert by_id["hybrid_local"]["ready"] is True
    assert by_id["veo_hybrid"]["ready"] is True
    assert by_id["heygen_ugc"]["ready"] is False and by_id["heygen_ugc"]["missing_keys"] == ["HEYGEN_API_KEY"]
    assert by_id["arcads_ugc"]["ready"] is False and by_id["arcads_ugc"]["missing_keys"] == ["ARCADS_API_KEY"]
    assert by_id["creatify_ugc"]["ready"] is False and by_id["creatify_ugc"]["missing_keys"] == ["CREATIFY_API_KEY"]


def test_narration_is_bought_from_cartesia_only(monkeypatch):
    monkeypatch.setattr(studio.sources, "has_key", lambda s: s["id"] != "cartesia")  # every other key, ElevenLabs' too
    hybrid = next(e for e in studio.engine_catalog() if e["id"] == "hybrid_local")
    assert hybrid["ready"] is False and hybrid["missing_keys"] == ["CARTESIA_API_KEY"]
    assert [b.provider for b in studio.engine_buys("hybrid_local")] == ["cartesia"]
    assert [b.provider for b in studio.engine_buys("veo_hybrid")] == ["cartesia", "veo"]


def test_studio_propose_quotes_cost_then_creates_waiting_blueprint_cards(web, conn, monkeypatch):
    client, token = web
    monkeypatch.setattr(studio.sources, "has_key", lambda s: not s["env"] or s["id"] in ("cartesia", "veo"))
    monkeypatch.setattr(constitution, "review", lambda *a, **k: [])

    # Missing key engine is rejected cleanly before calling Claude
    miss = client.post("/api/studio/propose", json={"app": "demo", "engine": "arcads_ugc", "confirm": False}, headers=auth(token)).json()
    assert not miss["ok"] and "ARCADS_API_KEY" in miss["reason"]

    # Dry quote (confirm=False) does not call Claude
    called = []
    monkeypatch.setattr(llm, "call", lambda *a, **k: called.append(1) or SimpleNamespace(parsed=studio.StudioBatch(concepts=[_sample_concept()]), cost_usd=0.02))
    quote = client.post("/api/studio/propose", json={"app": "demo", "engine": "hybrid_local", "channels": ["instagram"], "count": 1, "confirm": False}, headers=auth(token)).json()
    assert quote["ok"] and not quote["confirm"] and quote["worst_case_usd"] > 0 and not called

    # Confirm=True calls Claude and creates waiting approval card with full Thought/Hook/Beats/CTA
    res = client.post("/api/studio/propose", json={"app": "demo", "engine": "hybrid_local", "channels": ["instagram"], "count": 1, "confirm": True}, headers=auth(token)).json()
    assert res["ok"] and res["confirm"] and len(res["cards"]) == 1 and len(called) == 1

    mid = res["cards"][0]["id"]
    row = conn.execute("SELECT status, card FROM mission WHERE id=?", (mid,)).fetchone()
    card = json.loads(row["card"])
    assert row["status"] == "waiting" and card["show_me_first"] is True and card["template"] == "studio.reel"
    assert card["creative"]["hook"] == "I stopped buying 300-page books I never finish."
    assert len(card["creative"]["beats"]) == 3 and card["creative"]["matrix"]["hook_id"] == "stop-buying-300p"


def test_studio_render_dry_run_and_meta_ads_matrix_staging(web, conn, monkeypatch):
    client, token = web
    monkeypatch.setattr(studio.sources, "has_key", lambda s: not s["env"] or s["id"] in ("cartesia", "veo"))
    monkeypatch.setattr(constitution, "review", lambda *a, **k: [])

    c1 = _sample_concept("Angle one", "014-autobiography-of-benjamin-franklin", "hook-a", "body-franklin", "cta-preview")
    c2 = _sample_concept("Angle two", "018-mindset", "hook-b", "body-mindset", "cta-watch")
    card1 = studio.build_studio_card(conn, "demo", c1, engine="hybrid_local", channels=["instagram"])
    card2 = studio.build_studio_card(conn, "demo", c2, engine="veo_hybrid", channels=["instagram"])
    m1 = missions.propose(conn, app="demo", card=card1, critic={"by": "code", "reasons": []})
    missions.propose(conn, app="demo", card=card2, critic={"by": "code", "reasons": []})

    # Dry-run studio.render executes cleanly without touching external APIs
    ctx = jobs.Ctx(conn=conn, config=config.cfg(), job={"id": "j1", "app": "demo", "mission_id": m1, "type": "studio.render", "idem_key": f"{m1}:1:0"}, input={"creative": card1.creative}, dry_run=True)
    dry = studio.render_studio(ctx)
    assert dry["engine"] == "hybrid_local" and dry["script_chars"] > 20

    # Modular Meta Ads Matrix builds 2 hooks x 2 bodies x 2 CTAs = 8 variations
    mx = ads.build_matrix(conn, "demo")
    assert len(mx["hooks"]) == 2 and len(mx["bodies"]) == 2 and len(mx["ctas"]) == 2 and mx["total_combinations"] == 8
    assert all(c["ad_name"].startswith("DEMO_UGC_") and c["utm_content"] and c["ct"].startswith("meta-") for c in mx["combinations"])

    # Staging the matrix makes a card and the paused ad drafts (no live spend)
    from cc.templates import Draft, build_card
    staged = missions.propose(conn, app="demo", card=build_card(conn, "demo", Draft(template="ads.matrix", title="Stage Meta Ads Matrix", why="Scale winning modular hooks.")), critic={"by": "code", "reasons": []})
    assert staged
    draft_count = conn.execute("SELECT COUNT(*) FROM asset WHERE app='demo' AND kind='ad_draft' AND status='staged'").fetchone()[0]
    assert draft_count == 8


def test_studio_endpoints_require_csrf_token(web):
    client, _ = web
    for url, body in (
        ("/api/studio/propose", {"app": "demo"}),
    ):
        assert client.post(url, json=body).status_code == 403
