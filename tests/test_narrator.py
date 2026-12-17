"""Whose Cartesia voice reads the built-in Images + voice reel: the workspace reels settings' `voice_id`."""
import pytest
from test_units import APP, env, still_draft  # noqa: F401 - `env` is a fixture

from cc import adapters, recipes, templates

OWN = "11111111-2222-3333-4444-555555555555"


def said(card) -> str:
    return next(s.input["step"] for s in card.steps if s.input.get("step", {}).get("unit") == "speak")["params"]["voice_id"]


def test_the_workspaces_voice_reads_the_built_in_reel_and_unset_is_the_usual_one(conn, env):
    build = templates.TEMPLATES[recipes.STILL].build
    env.cfg.pop("voice_id", None)
    assert said(build(conn, APP, still_draft())) == adapters.DEFAULT_VOICE
    env.cfg["voice_id"] = OWN
    assert said(build(conn, APP, still_draft())) == OWN
    env.cfg["voice_id"] = "my voice"
    with pytest.raises(ValueError, match="voice_id"):
        build(conn, APP, still_draft())
