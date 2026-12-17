import assert from "node:assert/strict";
import { test } from "node:test";
import { handleAct } from "../lib/act.ts";
import { blockAt, blockBody, bodyOf, briefChanges, changedParams, checkFlow, costWords, fieldsOf, formOf, resolveStep, settingProblems, stepState, tagsOf, versionChanges } from "../lib/pipeline.ts";
import type { BlockInfo, BlockVersion, FlowIn, FlowStepIn, IoStep, PartInfo, ReelBrief, UnitInfo } from "../lib/types.ts";

const TOKEN = "secret-token-value-123";
const ID = "m_0123456789";
type Call = { url: string; init: RequestInit };

function setup(engine: (call: Call) => Response = () => Response.json({ ok: true })) {
  const calls: Call[] = [];
  const deps = {
    engineUrl: "http://engine.test",
    readToken: async () => TOKEN,
    fetchEngine: (async (url: string, init: RequestInit) => { calls.push({ url, init }); return engine({ url, init }); }) as typeof fetch,
  };
  return { calls, deps };
}
const req = (body: unknown) => new Request("http://127.0.0.1:3450/api/act", {
  method: "POST",
  headers: { host: "127.0.0.1:3450", origin: "http://127.0.0.1:3450", "content-type": "application/json", "x-cc-ui": "1" },
  body: JSON.stringify(body),
});
const sent = (c: Call) => JSON.parse(String(c.init.body));

// ---- the units, as the engine's catalog sends them (the same contracts as cc/units.py) -------------------------------------------

const unit = (name: string, reads: string[], makes: string, extra: Partial<UnitInfo> = {}): UnitInfo => ({
  name, type: `unit.${name}`, label: extra.label ?? name, default_label: name, note: null, what: "", reads, uses: [], makes,
  per: ["scene", "visual", "voice", "clip"].includes(makes) ? "item" : "reel", capability: null, choices: [], prompt: null, judge: null, params: {}, defaults: {}, ...extra,
});
const UNITS: UnitInfo[] = [
  unit("decode_source", ["brief"], "source", { label: "Decode the source reel", params: { examples: { type: "integer", minimum: 1, maximum: 5, description: "Examples" } }, defaults: { examples: 3 } }),
  unit("write_script", ["brief"], "script", { label: "Write the film as text", uses: ["source"], capability: "text", choices: [{ provider: "anthropic", models: ["claude-sonnet-5-5"], source: null }],
    params: { scenes: { type: "integer", minimum: 3, maximum: 8, description: "Scenes in the reel" } }, defaults: { scenes: 5 } }),
  unit("split_scenes", ["script"], "scenes", { label: "Split into scenes" }),
  unit("draw_picture", ["scene", "brief"], "visual", { label: "Draw the picture", capability: "image", judge: "judge_picture",
    choices: [{ provider: "openai", models: ["gpt-image-2"], source: "openai" }],
    params: { quality: { enum: ["low", "medium", "high"], description: "Quality" }, style: { type: "string", minLength: 10, maxLength: 400, description: "Style" } },
    defaults: { quality: "low", style: "A painted look, no text." } }),
  unit("pick_moment", ["scene", "script"], "visual", { label: "Pick a film moment" }),
  unit("speak", ["scene"], "voice", { label: "Speak the line", capability: "speech", choices: [{ provider: "cartesia", models: ["sonic-3.6"], source: "cartesia" }],
    params: { voice_id: { type: "string", pattern: "^[0-9a-f-]{36}$", description: "Voice id" } } }),
  unit("render_clip", ["scene", "visual"], "clip", { label: "Render the scene clip", uses: ["voice"], params: { words_on_screen: { type: "boolean", description: "Words on screen" } }, defaults: { words_on_screen: true } }),
  unit("stitch", ["clips", "brief"], "video", { label: "Join the reel",
    params: { min_s: { type: "integer", minimum: 5, maximum: 60, description: "Shortest" }, max_s: { type: "integer", minimum: 10, maximum: 180, description: "Longest" } }, defaults: { min_s: 12, max_s: 50 } }),
  unit("check_reel", ["video", "script"], "checked", { label: "Check before booking" }),
];
const steps = (...names: string[]): FlowStepIn[] => names.map((u) => ({ unit: u, params: {} }));
const reel = (...names: string[]): FlowIn => ({ name: "Pictures and voice", kind: "reel", steps: steps(...names) });
const IMAGES_VOICE = ["decode_source", "write_script", "split_scenes", "draw_picture", "speak", "render_clip", "stitch", "check_reel"];
const part = (extra: Partial<PartInfo> = {}): PartInfo => ({
  id: "scene-clip", version: 1, family: "part", kind: "part", name: "Scene clip", note: "", book: false, steps: steps("draw_picture", "speak", "render_clip"),
  archived: false, created_at: "2026-12-07", inputs: ["scene", "brief"], makes: "clip", ok: true, ...extra,
});

test("a whole images + voice flow checks, and each item unit repeats over the scenes by itself", () => {
  const r = checkFlow(reel(...IMAGES_VOICE), UNITS);
  assert.deepEqual(r.problems, []);
  assert.deepEqual(r.outs, ["source", "script", "scenes", "visuals", "voices", "clips", "video", "checked"]);
  assert.deepEqual(r.repeats, [null, null, null, "scenes", "scenes", "scenes", null, null]);
});

test("the builder says what is wrong, at the step it is about", () => {
  const p = (...names: string[]) => checkFlow(reel(...names), UNITS).problems;
  assert.deepEqual(p(), [{ at: null, text: "A template needs at least one step." }]);
  const early = p("write_script", "draw_picture", "split_scenes", "speak", "render_clip", "stitch", "check_reel");
  assert.equal(early[0].at, 1);
  assert.match(early[0].text, /needs scenes, which no step before it makes\. Put Split into scenes before it/);
  assert.ok(p("write_script", "split_scenes", "draw_picture", "pick_moment", "render_clip", "stitch", "check_reel").some((x) => x.at === 3 && /already made by step 3/.test(x.text)));
  assert.ok(p("write_script", "split_scenes", "draw_picture", "render_clip").some((x) => x.at === null && /never makes a video/.test(x.text)));
  assert.ok(p("write_script", "split_scenes", "draw_picture", "render_clip", "stitch").some((x) => /Nothing is checked/.test(x.text)));
  assert.ok(p("write_script", "nope").some((x) => x.at === 1 && /no unit 'nope'/.test(x.text)));
  assert.equal(checkFlow({ ...reel(), steps: Array(17).fill({ unit: "write_script" }) }, UNITS).problems[0].text, "A template has at most 16 steps.");
});

test("repeats, candidates, judges and models are checked as the engine checks them", () => {
  const at = (i: number, s: Partial<FlowStepIn>) => {
    const f = reel(...IMAGES_VOICE);
    f.steps[i] = { ...f.steps[i], ...s };
    return checkFlow(f, UNITS).problems;
  };
  assert.deepEqual(at(3, { candidates: 3, judge: { provider: "anthropic" } }), []);
  assert.match(at(1, { for_each: "scenes" })[0].text, /one script for the whole reel, so it cannot repeat/);
  assert.match(at(4, { candidates: 2 })[0].text, /only a unit with a judge can make several candidates/);
  assert.match(at(3, { judge: { provider: "anthropic" } })[0].text, /a judge needs 2 to 4 candidates/);
  assert.match(at(2, { model: { provider: "openai" } })[0].text, /this unit is code and calls no model/);
  assert.match(at(3, { for_each: "pages" })[0].text, /pages is not a list/);
  assert.match(at(6, { params: { min_s: 40, max_s: 20 } }).at(-1)!.text, /shortest reel must be shorter than the longest/);
  // a part flow repeats nothing by itself: its item units work on the one item the template that uses it hands over
  const f: FlowIn = { name: "Scene clip", kind: "part", steps: steps("draw_picture", "speak", "render_clip") };
  assert.deepEqual(checkFlow(f, UNITS), { problems: [], outs: ["visual", "voice", "clip"], repeats: [null, null, null], inputs: ["scene", "brief"],
    needs: [["scene", "brief"], ["scene"], ["scene", "visual"]] });
  assert.match(checkFlow({ ...f, book: true }, UNITS).problems[0].text, /A part does not book posts/);
});

test("a part is one step of a reel flow: it repeats like a unit, and never nests", () => {
  const f = reel("write_script", "split_scenes", "part:scene-clip", "stitch", "check_reel");
  const r = checkFlow(f, UNITS, [part()]);
  assert.deepEqual(r.problems, []);
  assert.deepEqual(r.outs, ["script", "scenes", "clips", "video", "checked"]);
  assert.equal(r.repeats[2], "scenes");
  assert.match(checkFlow(f, UNITS, [part({ archived: true })]).problems[0].text, /no part 'scene-clip'/);
  assert.match(checkFlow(f, UNITS, [part({ ok: false, problem: "a unit went away" })]).problems[0].text, /no longer checks: a unit went away/);
  assert.match(checkFlow(f, UNITS, []).problems[0].text, /no part 'scene-clip'/);
  const nested: FlowIn = { name: "Nested", kind: "part", steps: steps("part:scene-clip", "stitch") };
  assert.match(checkFlow(nested, UNITS, [part()]).problems[0].text, /a part cannot hold another part/);
});

test("params are checked against each unit's schema, and only changed ones are saved", () => {
  const [decode, script, , pics, , voice, clip, stitch] = UNITS;
  assert.deepEqual(settingProblems({ scenes: 5 }, script), []);
  assert.deepEqual(settingProblems({ scenes: 9 }, script), ["Scenes in the reel must be at most 8"]);
  assert.deepEqual(settingProblems({ scenes: 4.5 }, script), ["Scenes in the reel must be a whole number"]);
  assert.deepEqual(settingProblems({ examples: 0 }, decode), ["Examples must be at least 1"]);
  assert.deepEqual(settingProblems({ quality: "ultra" }, pics), ["Quality must be one of low, medium, high"]);
  assert.deepEqual(settingProblems({ style: "short" }, pics), ["Style must be at least 10 characters"]);
  assert.deepEqual(settingProblems({ voice_id: "nope" }, voice), ["Voice id is not in the right form"]);
  assert.deepEqual(settingProblems({ words_on_screen: "yes" }, clip), ["Words on screen must be on or off"]);
  assert.deepEqual(settingProblems({ speed: 2 }, script), ["speed is not a setting of this unit"]);
  assert.deepEqual(fieldsOf(stitch).map((f) => [f.key, f.kind, f.dflt]), [["min_s", "int", 12], ["max_s", "int", 50]]);
  assert.deepEqual(fieldsOf(pics).map((f) => [f.key, f.kind, f.long ?? false]), [["quality", "choice", false], ["style", "text", true]]);
  assert.deepEqual(changedParams({ quality: "low", style: "A painted look with grain." }, pics), { style: "A painted look with grain." });
  assert.deepEqual(changedParams({ min_s: 12, max_s: 50 }, stitch), {});
  const bad = reel(...IMAGES_VOICE);
  bad.steps[1] = { unit: "write_script", params: { scenes: 12 } };
  assert.deepEqual(checkFlow(bad, UNITS).problems, [{ at: 1, text: "Step 2 (Write the film as text): Scenes in the reel must be at most 8." }]);
});

test("a step's cost is named by who answers it", () => {
  assert.equal(costWords(null, null), "No cost");
  assert.equal(costWords("text", null), "Inside the card's Claude limit");
  assert.equal(costWords("image", "openai"), "Inside the card's OpenAI quote");
  assert.equal(costWords("speech", "cartesia"), "Inside the card's Cartesia quote");
});

test("only the brief fields the owner changed are sent", () => {
  const b: ReelBrief = { book: "014-x", chapter: 2, hook: "tension", angle: "A", format: null, theme: "mind", channels: ["instagram", "tiktok"], per_day: 1, days: 1 };
  assert.deepEqual(briefChanges(b, { ...b }), {});
  assert.deepEqual(briefChanges(b, { ...b, chapter: 3, channels: ["instagram"] }), { chapter: 3, channels: ["instagram"] });
  assert.deepEqual(briefChanges(b, { ...b, channels: ["tiktok", "instagram"] }), { channels: ["tiktok", "instagram"] });
});

test("a step's state is its newest run's", () => {
  const s = (runs: { status: string; error?: string | null }[]): IoStep => ({ seq: 0, type: "unit.speak", label: "", what: null, block: true, settings: {}, reads: [], writes: [], provider: null, prompt: null, planned_input: {}, publishes: false,
    runs: runs.map((r, i) => ({ job_id: `j${i}`, day: "1", status: r.status, attempts: 0, input: {}, output: null, error: r.error ?? null, spend: {}, prompts: [], at: null })) });
  assert.equal(stepState(s([])), "waiting");
  assert.equal(stepState(s([{ status: "done" }])), "done");
  assert.equal(stepState(s([{ status: "queued", error: "HTTP 422" }])), "failed");
  assert.equal(stepState(s([{ status: "done" }, { status: "running" }])), "running");
});

// ---- the actions --------------------------------------------------------------------------------------------------------

test("switching a card's template sends only a family member's key", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, id: ID, replaced: false, key: "reels.still" }));
  const go = (to: unknown) => handleAct(req({ op: "template_switch", id: ID, payload: { app: "demo", to } }), deps);
  assert.equal((await go("reels.still")).status, 200);
  assert.equal((await go("recipe:short-review-reels")).status, 200);
  assert.equal((await go("../reels")).status, 400);
  assert.equal((await go("recipe:")).status, 400);
  assert.deepEqual(calls.map((c) => c.url), [`http://engine.test/api/missions/${ID}/template`, `http://engine.test/api/missions/${ID}/template`]);
  assert.deepEqual(sent(calls[1]), { app: "demo", to: "recipe:short-review-reels" });
});

test("a brief change is checked field by field and sends only what was given", async () => {
  const { calls, deps } = setup();
  const go = (brief: unknown) => handleAct(req({ op: "brief_set", id: ID, payload: { app: "demo", brief } }), deps);
  assert.equal((await go({ chapter: 3, angle: "  Do the hard part first ", channels: ["instagram"] })).status, 200);
  assert.deepEqual(sent(calls[0]), { app: "demo", brief: { chapter: 3, angle: "Do the hard part first", channels: ["instagram"] } });
  for (const bad of [{}, { budget: 9 }, { per_day: 9 }, { days: 0 }, { book: "../etc" }, { chapter: 0 }, { hook: "DROP TABLE" }, { channels: [] }, { channels: ["a", "a"] }, { angle: "x".repeat(301) }])
    assert.equal((await go(bad)).status, 400, JSON.stringify(bad));
  assert.equal((await go({ chapter: null, hook: null })).status, 200);
  assert.equal(calls.length, 2);
});

test("a flow built from units is checked for shape here and for sense in the engine", async () => {
  const { calls, deps } = setup((c) => (c.url.endsWith("/api/recipes/nope") ? Response.json({ detail: "No such template in this workspace" }, { status: 404 }) : Response.json({ ok: true, recipe: { id: "x" } })));
  const go = (id: string, recipe: unknown) => handleAct(req({ op: "recipe_save", id, payload: { app: "demo", recipe } }), deps);
  const good = { name: " Pictures and voice ", note: "mine", kind: "reel", book: true, steps: [
    { unit: "write_script", name: " Write it ", params: { scenes: 4 }, model: { provider: "openai", model: "openai:gpt-5.4" } },
    { unit: "draw_picture", params: { quality: "low" }, for_each: "scenes", candidates: 3, judge: { provider: "anthropic" } },
    { unit: "part:scene-clip" },
  ] };
  assert.equal((await go("new", good)).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/recipes");
  const r = sent(calls[0]).recipe;
  assert.equal(r.name, "Pictures and voice");
  assert.deepEqual(r.steps[0], { unit: "write_script", name: "Write it", params: { scenes: 4 }, model: { provider: "openai", model: "openai:gpt-5.4" } });
  assert.deepEqual(r.steps[1], { unit: "draw_picture", params: { quality: "low" }, for_each: "scenes", candidates: 3, judge: { provider: "anthropic" } });
  assert.deepEqual(r.steps[2], { unit: "part:scene-clip", params: {} });
  assert.equal(r.book, true);
  assert.equal((await go("pictures-and-voice", { ...good, kind: "part", book: false })).status, 200);
  assert.equal(calls[1].url, "http://engine.test/api/recipes/pictures-and-voice");
  const missing = await go("nope", good);
  assert.equal(missing.status, 404);
  assert.equal((await missing.json()).message, "No such template in this workspace");
  const step = (s: object) => ({ ...good, steps: [s] });
  for (const bad of [{ ...good, name: "x" }, { ...good, steps: [] }, { ...good, steps: Array(17).fill({ unit: "write_script" }) }, { ...good, extra: 1 }, { ...good, kind: "video" }, { ...good, book: "yes" },
    step({ unit: "write_script", params: { nested: { a: 1 } } }), step({ unit: "REEL;" }), step({ unit: "part:../x" }), step({ unit: "write_script", how: 1 }),
    step({ unit: "draw_picture", for_each: "pages" }), step({ unit: "draw_picture", candidates: 5 }), step({ unit: "draw_picture", candidates: 1.5 }),
    step({ unit: "write_script", model: { provider: "Open AI" } }), step({ unit: "write_script", model: { provider: "openai", key: "sk-x" } }), step({ unit: "write_script", model: "openai" })])
    assert.equal((await go("new", bad)).status, 400, JSON.stringify(bad).slice(0, 120));
  assert.equal((await go("../x", good)).status, 400);
  const big = { ...good, steps: Array(16).fill({ unit: "draw_picture", params: { style: "y".repeat(400) } }) };
  assert.equal((await go("new", big)).status, 200); // over the usual 4000 bytes, inside the template's own limit
  assert.equal(calls.length, 4);
});

test("a flow is checked and rehearsed without being saved, by id or as it stands", async () => {
  const { calls, deps } = setup((c) => Response.json(c.url.endsWith("/check") ? { ok: true, plan: {}, calls: [], quote_one: {} } : { ok: true, rehearsal: { id: "t" } }));
  const act = (op: string, payload: object) => handleAct(req({ op, id: "", payload: { app: "demo", ...payload } }), deps);
  const flow = { name: "Pictures and voice", steps: [{ unit: "write_script" }] };
  assert.equal((await act("flow_check", { flow })).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/flows/check");
  assert.deepEqual(sent(calls[0]), { app: "demo", flow: { name: "Pictures and voice", note: "", kind: "reel", book: false, steps: [{ unit: "write_script", params: {} }] } });
  assert.equal((await act("flow_rehearse", { flow, brief: { angle: " Start small " } })).status, 200);
  assert.deepEqual(sent(calls[1]).brief, { angle: "Start small" });
  assert.equal((await act("flow_rehearse", { recipe: "pictures-and-voice" })).status, 200);
  assert.deepEqual(sent(calls[2]), { app: "demo", recipe: "pictures-and-voice" });
  for (const [op, bad] of [["flow_check", {}], ["flow_check", { flow: { name: "x", steps: [] } }], ["flow_rehearse", { recipe: "new" }], ["flow_rehearse", { recipe: "../x" }],
    ["flow_rehearse", { flow, brief: { per_day: 9 } }]] as const)
    assert.equal((await act(op, bad)).status, 400, JSON.stringify(bad));
  assert.equal(calls.length, 3);
});

test("a template is tested step by step in the background: on stand-ins, or live for what the owner chose inside what they accepted", async () => {
  const TID = "20261207-101500-test-abc123";
  const { calls, deps } = setup(() => Response.json({ ok: true, test: { id: TID }, plan: {}, calls: [], quote_one: {} }));
  const act = (op: string, id: string, payload: object) => handleAct(req({ op, id, payload: { app: "demo", ...payload } }), deps);
  const flow = { name: "Pictures and voice", steps: [{ unit: "write_script" }] };
  assert.equal((await act("flow_test", "", { flow, brief: { angle: " Start small " } })).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/flows/test");
  assert.deepEqual(sent(calls[0]), { app: "demo", mode: "rehearse", brief: { angle: "Start small" },
    flow: { name: "Pictures and voice", note: "", kind: "reel", book: false, steps: [{ unit: "write_script", params: {} }] } });
  assert.equal((await act("flow_test", "", { builtin: "reels.still", mode: "live", live: ["speech", "text"], accept_usd: 0.03 })).status, 200);
  assert.deepEqual(sent(calls[1]), { app: "demo", builtin: "reels.still", mode: "live", live: ["speech", "text"], accept_usd: 0.03 });
  assert.equal((await act("flow_test", "", { recipe: "pictures-and-voice", mode: "live", live: ["text"], accept_usd: 0 })).status, 200); // Claude alone: nothing to buy
  assert.equal((await act("flow_check", "", { builtin: "reels.still" })).status, 200); // the worst cost of a built-in, before a live test
  assert.equal(calls[3].url, "http://engine.test/api/flows/check");
  assert.deepEqual(sent(calls[3]), { app: "demo", builtin: "reels.still" });
  assert.equal((await act("flow_check", "", { recipe: "pictures-and-voice" })).status, 200);
  assert.deepEqual(sent(calls[4]), { app: "demo", recipe: "pictures-and-voice" });
  assert.equal((await act("flow_test_stop", TID, { extra: 1 })).status, 200);
  assert.equal(calls[5].url, `http://engine.test/api/flows/tests/${TID}/stop`);
  assert.deepEqual(sent(calls[5]), { app: "demo" });
  const live = { flow, mode: "live" };
  for (const [op, id, bad] of [["flow_test", "", { builtin: "reels.video" }], ["flow_test", "", { recipe: "new" }], ["flow_test", "", { flow, mode: "wild" }],
    ["flow_test", "", { ...live, accept_usd: 1 }], ["flow_test", "", { ...live, live: [], accept_usd: 1 }], ["flow_test", "", { ...live, live: ["money"], accept_usd: 1 }],
    ["flow_test", "", { ...live, live: ["text", "text"], accept_usd: 1 }], ["flow_test", "", { ...live, live: ["speech"] }], ["flow_test", "", { ...live, live: ["speech"], accept_usd: 6 }],
    ["flow_test", "", { flow, brief: { per_day: 9 } }], ["flow_check", "", { builtin: "reels.video" }], ["flow_test_stop", "../x", {}], ["flow_test_stop", "20261207-test-abc123", {}]] as const)
    assert.equal((await act(op, id, bad)).status, 400, `${op} ${id} ${JSON.stringify(bad)}`);
  assert.equal(calls.length, 6);
});

test("a unit is tried on its own: rehearsed and dry for free, live only inside an amount the owner accepted", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, result: { id: "t", trace: [], files: [] } }));
  const go = (id: string, payload: object) => handleAct(req({ op: "unit_try", id, payload: { app: "demo", ...payload } }), deps);
  assert.equal((await go("draw_picture", { params: { quality: "high" }, candidates: 2, judge: { provider: "anthropic" } })).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/units/draw_picture/try");
  assert.deepEqual(sent(calls[0]), { app: "demo", params: { quality: "high" }, mode: "rehearse", accept_usd: 0, judge: { provider: "anthropic" }, candidates: 2 });
  assert.equal((await go("draw_picture", { mode: "dry" })).status, 200);
  assert.equal((await go("draw_picture", { mode: "live", accept_usd: 0.25, model: { provider: "openai", model: "gpt-image-2" } })).status, 200);
  assert.deepEqual(sent(calls[2]).model, { provider: "openai", model: "gpt-image-2" });
  assert.equal((await go("write_script", { mode: "live", accept_usd: 0 })).status, 200); // Claude: inside the monthly limit, nothing to accept
  assert.equal(sent(calls[3]).accept_usd, 0);
  for (const [id, bad] of [["draw_picture", { mode: "live" }], ["draw_picture", { mode: "live", accept_usd: 6 }], ["draw_picture", { mode: "wild" }], ["draw_picture", { accept_usd: -1 }],
    ["draw_picture", { candidates: 0 }], ["draw_picture", { params: [1] }], ["Draw-Picture", {}], ["unit.draw_picture", {}]] as const)
    assert.equal((await go(id, bad)).status, 400, `${id} ${JSON.stringify(bad)}`);
  assert.equal(calls.length, 4);
});

test("renaming a unit, archiving a template and saving a prompt", async () => {
  const { calls, deps } = setup((c) => (c.url.endsWith("/api/prompts/save") ? Response.json({ ok: true, version: 8, source: "Langfuse" }) : Response.json({ ok: true })));
  const act = (op: string, id: string, payload: object) => handleAct(req({ op, id, payload: { app: "demo", ...payload } }), deps);
  assert.equal((await act("unit_name", "speak", { name: " Narrate ", note: " the voice " })).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/units/speak/name");
  assert.deepEqual(sent(calls[0]), { app: "demo", name: "Narrate", note: "the voice" });
  assert.equal((await act("unit_name", "speak", { name: "" })).status, 200); // back to the unit's own name
  assert.equal((await act("unit_name", "reel/../x", { name: "x" })).status, 400);
  assert.equal((await act("unit_name", "speak", { name: "n".repeat(61) })).status, 400);
  assert.equal((await act("recipe_archive", "pictures-and-voice", { archived: true })).status, 200);
  assert.equal((await act("recipe_archive", "pictures-and-voice", { archived: "yes" })).status, 400);
  const body = "You write short vertical reels about a book.\n".repeat(1000); // ~45 KB: a long prompt fits
  const saved = await act("prompt_save", "-", { name: "projects/demo/command-center/reel-still.md", body, note: "Tighter hooks" });
  assert.equal(saved.status, 200);
  assert.equal((await saved.json()).version, 8);
  assert.equal(sent(calls[3]).body, body);
  for (const bad of [{ name: "../../etc/passwd", body }, { name: "projects/a.md", body: "short" }, { name: "projects/a.md", body: "x".repeat(60_001) }, { name: "projects/a.md", body, note: "n".repeat(301) }])
    assert.equal((await act("prompt_save", "-", bad)).status, 400);
  assert.equal(calls.length, 4);
});

test("only a prompt may send a large body, and nothing past the hard limit is read", async () => {
  const { calls, deps } = setup();
  const r = await handleAct(req({ op: "brief_set", id: ID, payload: { app: "demo", brief: { angle: "a" }, pad: "x".repeat(5000) } }), deps);
  assert.equal(r.status, 413);
  const huge = await handleAct(req({ op: "prompt_save", id: "-", payload: { app: "demo", name: "projects/a.md", body: "x".repeat(80_000) } }), deps);
  assert.equal(huge.status, 413);
  assert.equal(calls.length, 0);
});

// ---- blocks: one unit's settings, saved and versioned, used as a step ---------------------------------------------------------------

const v = (version: number, extra: Partial<BlockVersion> = {}): BlockVersion => ({
  version, name: "Warm pictures", note: "", tags: ["warm"], params: { quality: "medium" }, model: null, candidates: 3, judge: { provider: "anthropic" }, created_at: "2026-12-07", ...extra,
});
const WARM: BlockInfo = { ...v(2, { params: { quality: "high", style: "Golden light, vertical, no text." } }), id: "warm-pictures", unit: "draw_picture", group: "Picture",
  archived: false, ok: true, effective: {}, used_by: [], history: [v(1), v(2, { params: { quality: "high", style: "Golden light, vertical, no text." } })] };

test("a block step runs its unit with the block's settings, the step's own over them, pinned to a version", () => {
  const at1 = resolveStep({ unit: "block:warm-pictures", version: 1, params: {} }, [WARM]);
  assert.ok(typeof at1 === "object");
  assert.equal(at1.unit, "draw_picture");
  assert.deepEqual(at1.params, { quality: "medium" });
  assert.equal(at1.block?.version, 1);
  assert.equal(at1.block?.newest, 2);
  const newest = resolveStep({ unit: "block:warm-pictures", params: { quality: "low" }, candidates: 1 }, [WARM]);
  assert.ok(typeof newest === "object");
  assert.deepEqual(newest.params, { quality: "low", style: "Golden light, vertical, no text." });
  assert.deepEqual([newest.candidates, newest.judge, newest.changed], [1, null, ["quality", "candidates"]]); // one picture: the block's judge is left out
  assert.equal(resolveStep({ unit: "block:nope", params: {} }, [WARM]), "there is no block 'nope' in this workspace.");
  assert.equal(resolveStep({ unit: "block:warm-pictures", version: 7, params: {} }, [WARM]), "there is no block 'warm-pictures' version 7 in this workspace.");
  assert.equal(resolveStep({ unit: "speak", version: 2, params: {} }, [WARM]), "only a block step is pinned to a version.");
  assert.equal(blockAt([WARM], "warm-pictures")?.version, 2);
});

test("the builder checks block steps as the engine does: shape, settings and candidates", () => {
  const flow = (step: FlowStepIn): FlowIn => ({ name: "Warm reel", kind: "reel", steps: [...steps("decode_source", "write_script", "split_scenes"), step, ...steps("speak", "render_clip", "stitch", "check_reel")] });
  const ok = checkFlow(flow({ unit: "block:warm-pictures", version: 2, params: {} }), UNITS, [], [WARM]);
  assert.deepEqual(ok.problems, []);
  assert.equal(ok.outs[3], "visuals");
  assert.equal(ok.repeats[3], "scenes");
  const bad = checkFlow(flow({ unit: "block:warm-pictures", version: 2, params: { quality: "ultra" } }), UNITS, [], [WARM]);
  assert.match(bad.problems[0].text, /^Step 4 \(Warm pictures\): Quality must be one of low, medium, high\.$/);
  const gone = checkFlow(flow({ unit: "block:gone", params: {} }), UNITS, [], [WARM]);
  assert.equal(gone.problems[0].text, "Step 4: there is no block 'gone' in this workspace.");
  const stitchBlock: BlockInfo = { ...WARM, id: "short-reels", unit: "stitch", params: { min_s: 40, max_s: 30 }, candidates: 1, judge: null, history: [] };
  const short = checkFlow({ name: "x", kind: "reel", steps: [...steps(...IMAGES_VOICE.slice(0, 6)), { unit: "block:short-reels", params: {} }, ...steps("check_reel")] }, UNITS, [], [stitchBlock]);
  assert.ok(short.problems.some((p) => p.text === "Join the reel: the shortest reel must be shorter than the longest."));
});

test("a saved block step sends its version and only what the step changed from the block", () => {
  const byUnit = new Map(UNITS.map((u) => [u.name, u]));
  const f: FlowIn = { name: " Warm ", kind: "reel", steps: [
    { unit: "block:warm-pictures", version: 2, params: { quality: "high", style: "Golden light, vertical, no text." }, candidates: 3 },
    { unit: "block:warm-pictures", version: 1, params: { quality: "low" }, candidates: 1, judge: { provider: "anthropic" } },
    { unit: "draw_picture", params: { quality: "low" }, candidates: 2, judge: { provider: "anthropic" } },
  ] };
  const b = bodyOf(f, byUnit, [WARM]);
  assert.equal(b.name, "Warm");
  assert.deepEqual(b.steps[0], { unit: "block:warm-pictures", version: 2, params: {} }); // the block's own values and candidates are not repeated
  assert.deepEqual(b.steps[1], { unit: "block:warm-pictures", version: 1, params: { quality: "low" }, candidates: 1 }); // one picture: no judge sent
  assert.deepEqual(b.steps[2], { unit: "draw_picture", params: {}, candidates: 2, judge: { provider: "anthropic" } });
});

test("the library's form keeps only what differs from the unit, and names what each version changed", () => {
  const draw = UNITS.find((u) => u.name === "draw_picture") as UnitInfo;
  assert.deepEqual(tagsOf(" Warm, golden light,warm ,, a, b, c, d, e"), ["warm", "golden light", "a", "b", "c", "d"]);
  const form = { ...formOf(draw, null), name: " Warm pictures ", tags: "Warm", params: { ...draw.defaults, quality: "high" }, candidates: 1, judge: { provider: "anthropic" } };
  assert.deepEqual(blockBody(draw, form), { unit: "draw_picture", name: "Warm pictures", note: "", tags: ["warm"], params: { quality: "high" }, candidates: 1 });
  assert.deepEqual(formOf(draw, v(1)).params, { quality: "medium", style: "A painted look, no text." });
  assert.deepEqual(versionChanges(undefined, v(1)), ["first version"]);
  assert.deepEqual(versionChanges(v(1), v(2, { name: "Warmer", params: { quality: "high" }, candidates: 2 }), draw), ["renamed from Warm pictures", "Quality", "candidates 3 → 2"]);
  assert.deepEqual(versionChanges(v(1), v(2)), ["no change"]);
});

test("blocks are saved, archived and moved through checked actions", async () => {
  const { calls, deps } = setup((c) => (c.url.includes("/api/blocks/nope") ? Response.json({ detail: "No such block in this workspace" }, { status: 404 }) : Response.json({ ok: true, block: { id: "warm" } })));
  const act = (op: string, id: string, payload: object) => handleAct(req({ op, id, payload: { app: "acme", ...payload } }), deps);
  const good = { unit: "draw_picture", name: " Warm pictures ", note: " for books ", tags: ["Warm", "warm", "golden light"], params: { quality: "high" }, candidates: 3, judge: { provider: "anthropic" } };
  assert.equal((await act("block_save", "new", { block: good })).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/blocks");
  assert.deepEqual(sent(calls[0]).block, { unit: "draw_picture", name: "Warm pictures", note: "for books", tags: ["warm", "golden light"], params: { quality: "high" }, candidates: 3, judge: { provider: "anthropic" } });
  assert.equal((await act("block_save", "warm-pictures", { block: good })).status, 200);
  assert.equal(calls[1].url, "http://engine.test/api/blocks/warm-pictures");
  for (const bad of [{ ...good, name: "x" }, { ...good, unit: "block:warm" }, { ...good, unit: "Draw" }, { ...good, tags: ["a", "b", "c", "d", "e", "f", "g"] }, { ...good, tags: ["no!"] },
    { ...good, candidates: 5 }, { ...good, params: { deep: { a: 1 } } }, { ...good, model: { provider: "openai", key: "sk-x" } }, { ...good, how: 1 }, "warm"])
    assert.equal((await act("block_save", "new", { block: bad })).status, 400, JSON.stringify(bad).slice(0, 100));
  assert.equal((await act("block_save", "../x", { block: good })).status, 400);
  assert.equal((await act("block_archive", "warm-pictures", { archived: true })).status, 200);
  assert.deepEqual([calls[2].url, sent(calls[2])], ["http://engine.test/api/blocks/warm-pictures/archive", { app: "acme", archived: true }]);
  assert.equal((await act("block_archive", "warm-pictures", { archived: "yes" })).status, 400);
  assert.equal((await act("block_upgrade", "warm-pictures", {})).status, 200);
  assert.deepEqual([calls[3].url, sent(calls[3])], ["http://engine.test/api/blocks/warm-pictures/upgrade", { app: "acme" }]);
  const missing = await act("block_upgrade", "nope", {});
  assert.equal(missing.status, 404);
  assert.equal((await missing.json()).message, "No such block in this workspace");
});

test("a template's step may name a block and the version it is pinned to; only a block step has a version", async () => {
  const { calls, deps } = setup();
  const go = (steps: unknown[]) => handleAct(req({ op: "recipe_save", id: "new", payload: { app: "acme", recipe: { name: "Warm reel", steps } } }), deps);
  assert.equal((await go([{ unit: "block:warm-pictures", version: 2, params: { quality: "low" }, candidates: 1 }])).status, 200);
  assert.deepEqual(sent(calls[0]).recipe.steps[0], { unit: "block:warm-pictures", version: 2, params: { quality: "low" }, candidates: 1 });
  for (const bad of [[{ unit: "speak", version: 2 }], [{ unit: "block:warm-pictures", version: 0 }], [{ unit: "block:warm-pictures", version: "2" }], [{ unit: "block:../x" }]])
    assert.equal((await go(bad)).status, 400, JSON.stringify(bad));
});

test("a block is drafted from words, and a missing unit is asked for as engineering work", async () => {
  const { calls, deps } = setup();
  const act = (op: string, payload: object) => handleAct(req({ op, id: "", payload: { app: "acme", ...payload } }), deps);
  assert.equal((await act("block_draft", { ask: "  pictures in warm golden light  " })).status, 200);
  assert.deepEqual([calls[0].url, sent(calls[0])], ["http://engine.test/api/blocks/draft", { app: "acme", ask: "pictures in warm golden light" }]);
  for (const ask of ["short", "x".repeat(601), 5, undefined]) assert.equal((await act("block_draft", { ask })).status, 400, String(ask).slice(0, 20));
  const missing = { name: "decode_video", label: "Decode a source video", what: "Watches a video and writes its shots.", reads: ["brief"], makes: "source", capability: "vision", settings: ["frames per second"] };
  assert.equal((await act("unit_ask", { missing })).status, 200);
  assert.deepEqual([calls[1].url, sent(calls[1]).missing], ["http://engine.test/api/units/ask", missing]);
  for (const bad of [{ ...missing, name: "Decode Video" }, { ...missing, how: 1 }, { ...missing, reads: Array(7).fill("x") }, { ...missing, what: 3 }, "decode"])
    assert.equal((await act("unit_ask", { missing: bad })).status, 400, JSON.stringify(bad).slice(0, 60));
  assert.equal(calls.length, 2);
});
