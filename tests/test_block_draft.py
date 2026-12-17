"""Describe a block in words (cc/block_draft.py): a model proposes a unit and its settings, code checks them like any saved block, nothing is
saved; when no unit does the job, the unit that would becomes an engineering card the owner approves. The model is a fake here."""
import json
from types import SimpleNamespace

import pytest
from test_units import APP, env, web  # noqa: F401  (fixtures used by name)

from cc import block_draft, blocks, config, llm, product


def fake(monkeypatch, answer: dict):
    sent = []

    def call(role, **kw):
        sent.append({"role": role, **kw})
        return SimpleNamespace(parsed=block_draft.Proposal.model_validate(answer), text=None, cost_usd=0.01)
    monkeypatch.setattr(llm, "call", call)
    return sent


WARM = {"fits": True, "why": "Draw the picture does it; medium quality, three candidates.",
        "block": {"unit": "draw_picture", "name": "Warm painted pictures", "note": "For calm book reels", "tags": ["Warm", "warm"],
                  "settings": [{"key": "quality", "value": "medium"}], "candidates": 3}}
DECODE = {"fits": False, "why": "No unit reads a video file and describes its shots.",
          "missing": {"name": "decode_video", "label": "Decode a source video", "what": "Watches a source video and writes its shots, timing and words.",
                      "reads": ["brief"], "makes": "source", "capability": "vision", "settings": ["frames per second", "the longest video to read"]}}


def test_a_description_becomes_a_checked_draft_that_is_not_saved(conn, monkeypatch):
    sent = fake(monkeypatch, WARM)
    d = block_draft.draft(conn, APP, "Pictures in warm golden light, pick the best of three")
    assert d["kind"] == "block" and "problem" not in d
    assert d["block"] == {"unit": "draw_picture", "name": "Warm painted pictures", "note": "For calm book reels", "tags": ["warm"],
                          "params": {"quality": "medium"}, "candidates": 3}
    assert blocks.listing(conn, APP) == []  # a draft is only a proposal
    payload = json.loads(sent[0]["user_content"])
    assert payload["ask"].startswith("Pictures in warm") and "judge_picture" not in {u["name"] for u in payload["units"]}
    assert {u["name"] for u in payload["units"]} >= {"draw_picture", "speak", "stitch"}
    assert sent[0]["prompt_name"] == block_draft.DEFAULT_PROMPT  # the workspace names no prompt of its own, so the product's default
    assert "demo" not in (config.ROOT / "prompts-draft" / block_draft.DEFAULT_PROMPT).read_text().lower()


def test_settings_are_coerced_to_the_unit_and_a_bad_one_is_named_not_saved(conn, monkeypatch):
    fake(monkeypatch, {**WARM, "block": {**WARM["block"], "unit": "stitch", "name": "Short reels", "candidates": 3,
                                         "settings": [{"key": "min_s", "value": 10.0}, {"key": "max_s", "value": "30"}]}})
    d = block_draft.draft(conn, APP, "Reels between ten and thirty seconds")
    assert d["block"]["params"] == {"min_s": 10, "max_s": 30} and d["block"]["candidates"] == 1  # stitch has no judge: one candidate
    fake(monkeypatch, {**WARM, "block": {**WARM["block"], "settings": [{"key": "quality", "value": "ultra"}]}})
    d = block_draft.draft(conn, APP, "The best quality pictures there are")
    assert d["kind"] == "block" and "quality" in d["problem"]
    fake(monkeypatch, {**WARM, "block": {**WARM["block"], "unit": "judge_picture"}})
    with pytest.raises(ValueError, match="neither a block nor a missing unit"):
        block_draft.draft(conn, APP, "A judge on its own, please")
    with pytest.raises(ValueError, match="10 to 600"):
        block_draft.draft(conn, APP, "short")


def test_a_missing_unit_becomes_an_engineering_card_for_the_engine_repo(conn, monkeypatch):
    fake(monkeypatch, DECODE)
    d = block_draft.draft(conn, APP, "A block that decodes a source video with a vision model")
    assert d["kind"] == "missing" and d["missing"]["name"] == "decode_video"
    here = {"id": "engine", "label": "Engine", "path": str(config.ROOT), "test_cmd": "pytest -q", "default_branch": "main", "exists": True}
    monkeypatch.setattr(product, "repos_for", lambda app: [{**here, "id": "other", "path": "/nowhere"}, here])
    made = block_draft.propose_unit(conn, APP, d["missing"])
    card = json.loads(conn.execute("SELECT card FROM mission WHERE id=?", (made["id"],)).fetchone()["card"])
    assert made["repo"] == "engine" and card["engineering"]["kind"] == "pipeline_fix" and "decode_video" in " ".join(card["engineering"]["plan"])
    assert conn.execute("SELECT status FROM mission WHERE id=?", (made["id"],)).fetchone()["status"] == "waiting"  # the owner approves it
    with pytest.raises(ValueError, match="already"):
        block_draft.propose_unit(conn, APP, {**d["missing"], "name": "draw_picture"})
    monkeypatch.setattr(product, "repos_for", lambda app: [{**here, "path": "/nowhere"}])
    with pytest.raises(ValueError, match="this engine's code"):
        block_draft.propose_unit(conn, APP, {**d["missing"], "name": "decode_video_two"})


def test_the_routes_draft_and_ask_for_a_unit(conn, web, monkeypatch):
    client, h = web
    fake(monkeypatch, WARM)
    r = client.post("/api/blocks/draft", json={"app": APP, "ask": "Pictures in warm golden light"}, headers=h)
    assert r.status_code == 200 and r.json()["draft"]["block"]["name"] == "Warm painted pictures"
    assert client.post("/api/blocks/draft", json={"app": APP, "ask": "short"}, headers=h).status_code == 422
    def down(role, **kw):
        raise config.MissingSecret("ANTHROPIC_API_KEY")
    monkeypatch.setattr(llm, "call", down)
    r = client.post("/api/blocks/draft", json={"app": APP, "ask": "Pictures in warm golden light"}, headers=h)
    assert r.status_code == 409 and "ANTHROPIC_API_KEY key" in r.json()["detail"]
    r = client.post("/api/units/ask", json={"app": APP, "missing": {"name": "x"}}, headers=h)
    assert r.status_code == 409


def test_an_empty_model_reply_returns_a_message_without_saving_a_block(conn, web, monkeypatch):
    client, h = web

    def empty(*args, **kwargs):
        raise llm.EmptyReply("Claude returned an empty reply.")

    monkeypatch.setattr(llm, "call", empty)
    r = client.post("/api/blocks/draft", json={"app": APP, "ask": "Pictures in warm golden light"}, headers=h)
    assert r.status_code == 409 and "empty reply" in r.json()["detail"]
    assert blocks.listing(conn, APP) == []
