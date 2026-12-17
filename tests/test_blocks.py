"""The library's blocks (cc/blocks.py): saved settings of one unit, versioned, pinned in the templates and parts that use them, checked, tried,
moved forward on request, and resolved into plain unit steps in a card."""
import pytest
from test_units import APP, BRIEF, SHORT, env, needs_ffmpeg, still_draft, web  # noqa: F401  (fixtures used by name)

from cc import blocks, flows, recipes, templates

WARM = {"unit": "draw_picture", "name": "Warm painted pictures", "note": "Golden light, no text", "tags": ["Picture", "warm", "warm"],
        "params": {"quality": "medium", "style": "Warm painted illustration, golden light, vertical, no text, no letters."}, "candidates": 3}
CALM = {"unit": "speak", "name": "Calm narrator", "params": {}}


def with_blocks(steps: list[dict]) -> list[dict]:
    """SHORT with its picture step on the warm block."""
    return [{"unit": "block:warm-painted-pictures"} if s["unit"] == "draw_picture" else s for s in steps]


def test_a_block_is_checked_against_its_unit_and_keeps_only_what_was_chosen(conn):
    b = blocks.save(conn, APP, WARM)
    assert (b["id"], b["version"], b["unit"], b["group"], b["tags"]) == ("warm-painted-pictures", 1, "draw_picture", "Picture", ["picture", "warm"])
    assert b["params"] == {"quality": "medium", "style": WARM["params"]["style"]}  # size stayed the unit's default, so it is not stored
    assert b["candidates"] == 3 and b["judge"] is None
    for bad, why in [({**WARM, "name": "x"}, "name"), ({**WARM, "unit": "nope"}, "there is no unit 'nope'"),
                     ({**WARM, "unit": "judge_picture"}, "there is no unit"), ({**WARM, "params": {"quality": "ultra"}}, "quality"),
                     ({**WARM, "params": {"speed": 2}}, "speed"), ({**CALM, "name": "Two voices", "candidates": 2}, "only a unit with a judge"),
                     ({**CALM, "name": "Code voice", "unit": "stitch", "model": {"provider": "openai"}}, "code and calls no model"),
                     ({**WARM, "tags": ["no!"]}, "a tag is"), ({**WARM, "extra": 1}, "Extra inputs")]:
        with pytest.raises(ValueError, match=why):
            blocks.save(conn, APP, bad)
    assert [x["id"] for x in blocks.listing(conn, APP)] == ["warm-painted-pictures"]


def test_every_save_is_a_new_version_and_a_block_keeps_its_unit_and_name(conn):
    blocks.save(conn, APP, WARM)
    with pytest.raises(ValueError, match="Nothing changed"):
        blocks.save(conn, APP, WARM, "warm-painted-pictures")
    v2 = blocks.save(conn, APP, {**WARM, "candidates": 2}, "warm-painted-pictures")
    assert v2["version"] == 2 and [v["candidates"] for v in blocks.versions(conn, APP, v2["id"])] == [2, 3]
    assert blocks.get(conn, APP, v2["id"], 1)["candidates"] == 3
    with pytest.raises(ValueError, match="keeps its unit"):
        blocks.save(conn, APP, {**CALM, "name": WARM["name"]}, "warm-painted-pictures")
    calm = blocks.save(conn, APP, CALM)
    with pytest.raises(ValueError, match="already called"):
        blocks.save(conn, APP, {**CALM, "name": "warm painted pictures"}, calm["id"])
    with pytest.raises(KeyError):
        blocks.save(conn, APP, WARM, "nope")
    assert blocks.save(conn, APP, {**WARM, "name": "Warm painted pictures copy"})["id"] == "warm-painted-pictures-copy"


def test_a_block_step_resolves_to_its_unit_and_a_step_may_change_its_settings(conn, env):
    blocks.save(conn, APP, WARM)
    p = recipes.plan_of(conn, APP, flows.spec_of({"name": "Draft", "steps": with_blocks(SHORT)}))
    st = p["steps"][2]
    assert (st["unit"], st["label"], st["candidates"], st["for_each"]) == ("draw_picture", "Warm painted pictures", 3, "scenes")
    assert st["params"]["quality"] == "medium" and st["params"]["size"] == "1024x1536" and st["judge"]["provider"] == "anthropic"
    assert st["block"] == {"id": "warm-painted-pictures", "version": 1, "name": "Warm painted pictures", "changed": []}
    over = with_blocks(SHORT)
    over[2] = {"unit": "block:warm-painted-pictures", "name": "Cheap pictures", "params": {"quality": "low"}, "candidates": 1}
    st = recipes.plan_of(conn, APP, flows.spec_of({"name": "Draft", "steps": over}))["steps"][2]
    assert (st["label"], st["params"]["quality"], st["candidates"], st["judge"]) == ("Cheap pictures", "low", 1, None)
    assert st["params"]["style"] == WARM["params"]["style"] and st["block"]["changed"] == ["quality", "candidates"]
    judged = blocks.save(conn, APP, {**WARM, "name": "Judged pictures", "judge": {"provider": "anthropic"}})
    over[2] = {"unit": f"block:{judged['id']}", "candidates": 1}
    st = recipes.plan_of(conn, APP, flows.spec_of({"name": "Draft", "steps": over}))["steps"][2]
    assert (st["candidates"], st["judge"]) == (1, None)  # one picture asked for: the block's judge is left out, not an error
    for steps, why in [([{"unit": "block:nope"}], "no block 'nope'"), ([{"unit": "block:warm-painted-pictures", "version": 7}], "version 7"),
                       ([{"unit": "speak", "version": 2}], "only a block step is pinned")]:
        with pytest.raises(ValueError, match=why):
            recipes.plan_of(conn, APP, flows.spec_of({"name": "Draft", "kind": "part", "steps": steps}))
    # the step's own settings are checked too
    over[2] = {"unit": "block:warm-painted-pictures", "params": {"quality": "ultra"}}
    with pytest.raises(ValueError, match=r"Step 3 \(Warm painted pictures\): .*quality"):
        recipes.plan_of(conn, APP, flows.spec_of({"name": "Draft", "steps": over}))


def test_a_template_is_pinned_to_the_version_it_was_saved_with_and_moves_only_when_asked(conn, env):
    blocks.save(conn, APP, WARM)
    t = recipes.save(conn, APP, {"name": "Warm reels", "steps": with_blocks(SHORT)})
    assert t["steps"][2] == {"unit": "block:warm-painted-pictures", "version": 1}
    part = recipes.save(conn, APP, {"name": "Warm scene", "kind": "part", "steps": [{"unit": "block:warm-painted-pictures"}, {"unit": "speak"},
                                                                                  {"unit": "render_clip"}]})
    blocks.save(conn, APP, {**WARM, "params": {"quality": "high"}}, "warm-painted-pictures")
    assert recipes.planned(conn, APP, recipes.get(conn, APP, t["id"]))["steps"][2]["params"]["quality"] == "medium"  # still on v1
    used = blocks.usage(conn, APP)["warm-painted-pictures"]
    assert {(u["name"], u["on"], u["behind"]) for u in used} == {("Warm reels", 1, True), ("Warm scene", 1, True)}
    with pytest.raises(ValueError, match="used by Warm reels, Warm scene"):
        blocks.archive(conn, APP, "warm-painted-pictures")
    out = blocks.upgrade(conn, APP, "warm-painted-pictures")
    assert {m["name"] for m in out["moved"]} == {"Warm reels", "Warm scene"} and out["kept"] == []
    t2 = recipes.get(conn, APP, t["id"])
    assert t2["version"] == 2 and t2["steps"][2]["version"] == 2 and recipes.get(conn, APP, part["id"])["version"] == 2
    assert recipes.planned(conn, APP, t2)["steps"][2]["params"]["quality"] == "high"
    assert recipes.get(conn, APP, t["id"], 1)["steps"][2]["version"] == 1  # the old version is kept as it was
    assert blocks.upgrade(conn, APP, "warm-painted-pictures")["moved"] == []  # nothing behind now
    assert not any(u["behind"] for u in blocks.usage(conn, APP)["warm-painted-pictures"])


def test_a_template_that_no_longer_fits_the_new_version_is_kept_and_named(conn, env):
    blocks.save(conn, APP, {**WARM, "candidates": 1})
    t = recipes.save(conn, APP, {"name": "Warm reels", "steps": [*with_blocks(SHORT)[:2], {"unit": "block:warm-painted-pictures", "judge": {"provider": "anthropic"},
                                                                                     "candidates": 2}, *SHORT[3:]]})
    blocks.save(conn, APP, {**WARM, "candidates": 1, "note": "changed"}, "warm-painted-pictures")
    assert blocks.upgrade(conn, APP, "warm-painted-pictures")["moved"][0]["name"] == "Warm reels"
    # a block whose unit's rules changed under it says so in the library instead of breaking the list
    conn.execute("UPDATE block SET settings=? WHERE id=?", ('{"params": {"quality": "ultra"}, "candidates": 1}', "warm-painted-pictures"))
    shelf = {b["id"]: b for b in blocks.shelf(conn, APP)}
    assert not shelf["warm-painted-pictures"]["ok"] and "quality" in shelf["warm-painted-pictures"]["problem"]
    blocks.save(conn, APP, {**WARM, "candidates": 1, "note": "fixed"}, "warm-painted-pictures")
    out = blocks.upgrade(conn, APP, "warm-painted-pictures")
    assert [m["name"] for m in out["moved"]] == ["Warm reels"] and recipes.get(conn, APP, t["id"])["version"] == 3


def test_archived_blocks_leave_the_library_but_old_templates_still_check(conn, env):
    blocks.save(conn, APP, WARM)
    t = recipes.save(conn, APP, {"name": "Warm reels", "steps": with_blocks(SHORT)})
    recipes.archive(conn, APP, t["id"])
    assert blocks.archive(conn, APP, "warm-painted-pictures")["archived"]
    assert blocks.listing(conn, APP) == [] and blocks.shelf(conn, APP)[0]["archived"]
    assert recipes.planned(conn, APP, recipes.get(conn, APP, t["id"]))["steps"][2]["unit"] == "draw_picture"
    with pytest.raises(ValueError, match="is archived"):
        recipes.save(conn, APP, {"name": "New warm reels", "steps": with_blocks(SHORT)})
    blocks.archive(conn, APP, "warm-painted-pictures", False)
    assert recipes.save(conn, APP, {"name": "New warm reels", "steps": with_blocks(SHORT)})["version"] == 1


def test_a_card_carries_the_resolved_steps_so_a_later_block_version_never_changes_it(conn, env):
    blocks.save(conn, APP, WARM)
    t = recipes.save(conn, APP, {"name": "Warm reels", "steps": with_blocks(SHORT)})
    card = templates.build_card(conn, APP, still_draft(template=recipes.CUSTOM, params={"recipe": t["id"], "chapter": 2}))
    pic = card.steps[2]
    assert pic.type == "unit.draw_picture" and pic.input["step"]["candidates"] == 3 and pic.input["step"]["block"]["version"] == 1
    assert {b.provider for b in card.buys} == {"openai", "cartesia"}
    one = recipes.check(conn, APP, {"name": "Draft", "steps": with_blocks(SHORT)})
    assert one["ok"] and one["quote_one"]["openai"]["calls"] == 3 * 3  # three scenes, three candidates each


def test_the_catalog_shelves_units_and_blocks_with_history_and_usage(conn, env):
    blocks.save(conn, APP, WARM)
    blocks.save(conn, APP, {**WARM, "candidates": 2}, "warm-painted-pictures")
    recipes.save(conn, APP, {"name": "Warm reels", "steps": with_blocks(SHORT)})
    cat = recipes.catalog(conn, APP)
    assert {u["name"]: u["group"] for u in cat["units"]}["speak"] == "Voice" and "Picture" in cat["groups"]
    b = cat["blocks"][0]
    assert (b["id"], b["version"], b["ok"], [h["version"] for h in b["history"]]) == ("warm-painted-pictures", 2, True, [2, 1])
    assert b["effective"]["size"] == "1024x1536" and b["used_by"][0]["on"] == 2 and not b["used_by"][0]["behind"]


@needs_ffmpeg
def test_the_routes_save_archive_upgrade_and_rehearse_with_blocks(conn, web):
    client, h = web
    made = client.post("/api/blocks", json={"app": APP, "block": WARM}, headers=h)
    assert made.status_code == 200, made.text
    bid = made.json()["block"]["id"]
    assert client.post("/api/blocks", json={"app": APP, "block": {**WARM, "params": {"quality": "ultra"}}}, headers=h).status_code == 409
    assert client.post("/api/blocks", json={"app": APP, "block": WARM}).status_code in (401, 403)
    assert client.post("/api/blocks/nope", json={"app": APP, "block": WARM}, headers=h).json()["detail"] == "No such block in this workspace"
    t = client.post("/api/recipes", json={"app": APP, "recipe": {"name": "Warm reels", "steps": with_blocks(SHORT)}}, headers=h).json()["recipe"]
    assert t["steps"][2]["version"] == 1
    assert client.post(f"/api/blocks/{bid}", json={"app": APP, "block": {**WARM, "candidates": 2}}, headers=h).json()["block"]["version"] == 2
    cat = client.get("/api/v1/units", params={"app": APP}).json()
    assert cat["blocks"][0]["used_by"][0]["behind"]
    up = client.post(f"/api/blocks/{bid}/upgrade", json={"app": APP}, headers=h).json()
    assert up["moved"][0]["version"] == 2 and up["kept"] == []
    assert client.post(f"/api/blocks/{bid}/archive", json={"app": APP}, headers=h).status_code == 409
    checked = client.post("/api/flows/check", json={"app": APP, "flow": {"name": "Draft", "steps": with_blocks(SHORT)}}, headers=h).json()
    assert checked["ok"] and checked["plan"]["steps"][2]["block"]["version"] == 2
    reh = client.post("/api/flows/rehearse", json={"app": APP, "flow": {"name": "Draft", "steps": with_blocks(SHORT)}, "brief": BRIEF}, headers=h)
    r = reh.json()["rehearsal"]
    assert reh.status_code == 200 and r["checked"]["passed"], r.get("error")
