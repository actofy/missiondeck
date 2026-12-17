import assert from "node:assert/strict";
import { test } from "node:test";
import { blankDraft, draftReducer, draftState, historyReducer, keepDraft, nextKey, readDraft, startHistory, type Draft, type DraftAction } from "../lib/flowdraft.ts";
import { bestPer, COL, END, flowGraph, NODE, place, ROW, START, stepFacts } from "../lib/flowgraph.ts";
import type { BlockInfo, BlockVersion, FlowIn, FlowStepIn, PartInfo, Recipe, UnitInfo } from "../lib/types.ts";

// ---- the units, as the engine's catalog sends them (the same contracts as cc/units.py) ----------------------------------------------

const unit = (name: string, reads: string[], makes: string, extra: Partial<UnitInfo> = {}): UnitInfo => ({
  name, type: `unit.${name}`, label: extra.label ?? name, default_label: name, note: null, what: "", reads, uses: [], makes,
  per: ["scene", "visual", "voice", "clip"].includes(makes) ? "item" : "reel", capability: null, choices: [], prompt: null, judge: null, params: {}, defaults: {}, ...extra,
});
const UNITS: UnitInfo[] = [
  unit("decode_source", ["brief"], "source", { group: "Read" }),
  unit("write_script", ["brief"], "script", { uses: ["source"], capability: "text", group: "Write", choices: [{ provider: "anthropic", models: ["claude-sonnet-5-5"], source: null }] }),
  unit("split_scenes", ["script"], "scenes", { group: "Write" }),
  unit("draw_picture", ["scene", "brief"], "visual", { label: "Draw the picture", capability: "image", judge: "judge_picture", group: "Picture",
    choices: [{ provider: "openai", models: ["openai:gpt-image-2"], source: "openai" }], params: { quality: { enum: ["low", "medium", "high"], description: "Quality" } }, defaults: { quality: "low" } }),
  unit("speak", ["scene"], "voice", { capability: "speech", group: "Voice" }),
  unit("render_clip", ["scene", "visual"], "clip", { uses: ["voice"], group: "Video" }),
  unit("stitch", ["clips", "brief"], "video", { group: "Video" }),
  unit("check_reel", ["video", "script"], "checked", { group: "Check" }),
];
const BY_UNIT = new Map(UNITS.map((u) => [u.name, u]));
const steps = (...names: string[]): FlowStepIn[] => names.map((u) => ({ unit: u, params: {} }));
const reel = (...names: string[]): FlowIn => ({ name: "Pictures and voice", kind: "reel", steps: steps(...names) });
const IMAGES_VOICE = ["decode_source", "write_script", "split_scenes", "draw_picture", "speak", "render_clip", "stitch", "check_reel"];
const wire = (g: ReturnType<typeof flowGraph>, from: number | typeof START, to: number) => g.wires.find((w) => w.from === from && w.to === to);

test("a flow is wired by what each step reads: one wire from the step that made it", () => {
  const g = flowGraph(reel(...IMAGES_VOICE), UNITS);
  assert.deepEqual(g.check.problems, []);
  assert.deepEqual(g.layers, [1, 2, 3, 4, 4, 5, 6, 7]); // the picture and the narration are made side by side
  assert.deepEqual(g.rows, [0, 0, 0, 0, 1, 0, 0, 0]);
  assert.deepEqual(g.sizes, [1, 1, 1, 1, 2, 1, 1, 1]);
  assert.deepEqual(wire(g, START, 0)?.data, ["brief"]);
  assert.equal(wire(g, START, 1), undefined); // the script is wired to the source it uses, so its brief is not drawn again
  assert.deepEqual(g.given[1], ["brief"]);
  assert.deepEqual([wire(g, 0, 1)?.data, wire(g, 0, 1)?.optional], [["source"], true]); // a read it makes only when the source is there
  assert.deepEqual(wire(g, 2, 3)?.data, ["scenes"]);
  assert.deepEqual(wire(g, 2, 4)?.data, ["scenes"]);
  assert.deepEqual([wire(g, 3, 5)?.data, wire(g, 4, 5)?.data, wire(g, 4, 5)?.optional], [["visuals"], ["voices"], true]);
  assert.deepEqual(wire(g, 5, 6)?.data, ["clips"]);
  assert.deepEqual(g.end, { from: 7, data: "checked" });
});

test("a step nothing feeds sits after the one before it, with no wire, and the flow has no end until it is checked", () => {
  const g = flowGraph(reel("write_script", "stitch"), UNITS);
  assert.match(g.check.problems[0].text, /^Step 2: stitch needs clips, which no step before it makes\./);
  assert.deepEqual(g.layers, [1, 2]);
  assert.equal(g.wires.filter((w) => w.to === 1).length, 0);
  assert.equal(g.end, null);
  const unknown = flowGraph(reel("write_script", "nope", "split_scenes"), UNITS);
  assert.deepEqual(unknown.layers, [1, 2, 2]); // the unknown step waits after the script; the split is wired to the script as before
  assert.deepEqual(flowGraph({ name: "", kind: "reel", steps: [] }, UNITS).layers, []);
});

test("a part starts from its inputs and ends in what it hands back", () => {
  const g = flowGraph({ name: "Scene clip", kind: "part", steps: steps("draw_picture", "speak", "render_clip") }, UNITS);
  assert.deepEqual(g.check.inputs, ["scene", "brief"]);
  assert.deepEqual(wire(g, START, 0)?.data, ["scene", "brief"]);
  assert.deepEqual(wire(g, START, 1)?.data, ["scene"]);
  assert.deepEqual(g.layers, [1, 1, 2]);
  assert.deepEqual(g.given[2], ["scene"]); // the clip reads the scene too, but it is wired to the picture
  assert.deepEqual(g.end, { from: 2, data: "clip" });
});

test("nodes sit in columns, a column's steps stacked around the middle line; a wire that jumps a column runs in the channel underneath", () => {
  const g = flowGraph(reel(...IMAGES_VOICE), UNITS);
  assert.deepEqual(g.wires.at(-1), { from: 7, to: END, data: ["checked"], optional: false }); // what leaves the flow is a wire too
  const p = place(g);
  assert.deepEqual(p.start, { x: 0, y: ROW }); // the tallest column holds two steps, so the middle line is one step down
  assert.deepEqual(p.steps[2], { x: 3 * COL, y: ROW });
  assert.deepEqual([p.steps[3], p.steps[4]], [{ x: 4 * COL, y: ROW / 2 }, { x: 4 * COL, y: ROW * 1.5 }]);
  assert.deepEqual(p.end, { x: 8 * COL, y: ROW });
  const routed = g.wires.flatMap((w, i) => (p.routes[i] ? [[w.from, w.to, w.data[0], p.routes[i]?.y]] : []));
  assert.deepEqual(routed, [[2, 5, "scenes", 2 * ROW + 16], [1, 7, "script", 2 * ROW + 32]]); // one lane each, under the band
  assert.equal(p.routes.filter((r) => r?.x != null).length, 0); // one band: nothing runs down the side
  assert.equal(p.width, 8 * COL + NODE);
  assert.equal(p.height, 2 * ROW + 16 * 2 + 16);
});

test("a long flow wraps into bands; a wire to the next band runs in the channel between them, one further down goes round the side", () => {
  const g = flowGraph(reel(...IMAGES_VOICE), UNITS);
  const p = place(g, 3); // three columns to a band: start..script | scenes..clip | stitch, check, end
  assert.deepEqual([p.start, p.steps[0], p.steps[1]], [{ x: 0, y: ROW / 2 }, { x: COL, y: ROW / 2 }, { x: 2 * COL, y: ROW / 2 }]);
  assert.equal(p.steps[2].x, 0); // the split starts the second band
  assert.ok(p.steps[2].y > p.steps[1].y + ROW);
  assert.deepEqual([p.steps[3].x, p.steps[4].x, p.steps[4].y - p.steps[3].y], [COL, COL, ROW]);
  assert.deepEqual([p.steps[6].x, p.steps[7].x, p.end?.x], [0, COL, 2 * COL]);
  const route = (from: number, to: number) => p.routes[g.wires.findIndex((w) => w.from === from && w.to === to)];
  assert.equal(route(0, 1), null); // neighbours in one band: a plain curve
  const down = route(1, 2); // the script, at the end of the first band, to the split at the start of the second
  assert.ok(down && down.x === null && down.y > p.steps[1].y && down.y < p.steps[2].y);
  const far = route(1, 7); // the script to the check, two bands down
  assert.ok(far && far.x !== null && far.x < 0 && far.y2 !== null && far.y2 > p.steps[5].y && far.y2 < p.steps[7].y);
  assert.equal(route(3, 5), null); // the picture is the clip's neighbour
  assert.equal(route(2, 5)?.inset, 14);
  const ys = p.routes.flatMap((r) => (r ? [r.y] : []));
  assert.equal(new Set(ys).size, ys.length); // no two wires share a lane
  assert.ok(p.width <= 2 * COL + NODE + 44 + 16);
});

test("the canvas picks the band length that needs the least zooming out, and prefers fewer bands", () => {
  const g = flowGraph(reel(...IMAGES_VOICE), UNITS);
  assert.equal(bestPer(g, 4000, 900), 9); // room for all nine columns in one row
  assert.equal(bestPer(g, 800, 530), 3); // three bands of three: four to a band would leave the end alone on a band of its own
  const p = place(g, 3);
  assert.ok(Math.min(1, 800 / p.width, 530 / p.height) > 1.5 * Math.min(1, 800 / place(g).width)); // much larger than one long row would be
  const part = flowGraph({ name: "Scene clip", kind: "part", steps: steps("draw_picture", "speak", "render_clip") }, UNITS);
  assert.equal(bestPer(part, 800, 530), 4); // four columns stay one row, a little smaller, rather than wrap the end alone
  assert.equal(bestPer(flowGraph({ name: "", kind: "reel", steps: [] }, UNITS), 860, 640), 3);
});

const v = (version: number, extra: Partial<BlockVersion> = {}): BlockVersion => ({
  version, name: "Warm pictures", note: "", tags: ["warm"], params: { quality: "medium" }, model: null, candidates: 3, judge: { provider: "anthropic" }, created_at: "2026-12-07", ...extra,
});
const WARM: BlockInfo = { ...v(2, { params: { quality: "high" } }), id: "warm-pictures", unit: "draw_picture", group: "Picture", archived: false, ok: true, effective: {}, used_by: [],
  history: [v(1), v(2, { params: { quality: "high" } })] };
const PART: PartInfo = { id: "scene-clip", version: 1, family: "part", kind: "part", name: "Scene clip", note: "", book: false, steps: steps("draw_picture", "speak", "render_clip"),
  archived: false, created_at: "2026-12-07", inputs: ["scene", "brief"], makes: "clip", ok: true };

test("a node says what its step is: its unit through its block, who does the work, and what was changed", () => {
  const plain = stepFacts({ unit: "draw_picture", params: { quality: "low" } }, BY_UNIT);
  assert.deepEqual([plain.title, plain.doer, plain.kind, plain.group, plain.changed], ["Draw the picture", "openai · gpt-image-2", "image", "Picture", 0]); // a default is not a change
  assert.equal(stepFacts({ unit: "draw_picture", params: { quality: "high" } }, BY_UNIT).changed, 1);
  const block = stepFacts({ unit: "block:warm-pictures", version: 1, params: { quality: "low" }, candidates: 1 }, BY_UNIT, [], [WARM]);
  assert.deepEqual([block.title, block.block?.version, block.block?.newest, block.unit?.name, block.changed], ["Warm pictures", 1, 2, "draw_picture", 2]);
  assert.equal(stepFacts({ unit: "split_scenes", params: {}, name: " Cut it up " }, BY_UNIT).title, "Cut it up");
  assert.deepEqual([stepFacts({ unit: "split_scenes", params: {} }, BY_UNIT).doer, stepFacts({ unit: "split_scenes", params: {} }, BY_UNIT).kind], ["code", "code"]);
  const part = stepFacts({ unit: "part:scene-clip", params: {} }, BY_UNIT, [PART]);
  assert.deepEqual([part.title, part.doer, part.kind], ["Scene clip", "part · 3 steps", "part"]);
  const gone = stepFacts({ unit: "block:warm-pictures", version: 9, params: {} }, BY_UNIT, [], [WARM]);
  assert.deepEqual([gone.error, gone.unit?.name], ["there is no block 'warm-pictures' version 9 in this workspace.", "draw_picture"]);
  assert.equal(stepFacts({ unit: "nope", params: {} }, BY_UNIT).error, "There is no unit 'nope'.");
});

// ---- the draft ------------------------------------------------------------------------------------------------------------------------

const run = (d: Draft, ...actions: DraftAction[]) => actions.reduce(draftReducer, d);
const RECIPE: Recipe = { id: "night-reels", version: 2, family: "reels", kind: "reel", name: "Night reels", note: "", book: true, archived: false, created_at: "2026-12-07",
  steps: [{ unit: "write_script", params: { scenes: 4 } }, { unit: "block:warm-pictures", version: 2 }] };

test("every step keeps its key while steps are added, moved and removed", () => {
  const start = blankDraft();
  assert.equal(nextKey(start), "s1");
  const d = run(start, { type: "add", unit: "write_script" }, { type: "add", unit: "block:warm-pictures", version: 2 }, { type: "add", unit: "speak" });
  assert.deepEqual(d.keys, ["s1", "s2", "s3"]);
  assert.deepEqual(d.flow.steps[1], { unit: "block:warm-pictures", version: 2, params: {} });
  const moved = run(d, { type: "move", key: "s3", by: -1 });
  assert.deepEqual([moved.keys, moved.flow.steps.map((s) => s.unit)], [["s1", "s3", "s2"], ["write_script", "speak", "block:warm-pictures"]]);
  assert.equal(run(moved, { type: "move", key: "s1", by: -1 }), moved); // already first: nothing changes
  const edited = run(moved, { type: "step", key: "s3", step: { unit: "speak", name: "Narrator", params: {} } }, { type: "remove", key: "s1" });
  assert.deepEqual([edited.keys, edited.flow.steps[0].name], [["s3", "s2"], "Narrator"]);
  assert.equal(nextKey(run(edited, { type: "add", unit: "stitch" })), "s5"); // a key is never used twice
  assert.equal(run(edited, { type: "remove", key: "s9" }), edited);
  assert.ok(edited.rev > d.rev);
});

test("a preset, a saved template or an empty one replaces the flow; a part books nothing", () => {
  const d = run(blankDraft(), { type: "add", unit: "speak" }, { type: "open", recipe: RECIPE });
  assert.deepEqual([d.editing, d.flow.name, d.flow.book, d.keys], ["night-reels", "Night reels", true, ["s2", "s3"]]);
  assert.deepEqual(d.flow.steps[1], { unit: "block:warm-pictures", version: 2, params: {} });
  const part = run(d, { type: "meta", patch: { kind: "part" } });
  assert.deepEqual([part.flow.kind, part.flow.book], ["part", false]);
  const preset = run(d, { type: "preset", preset: { note: "One picture per scene.", kind: "reel", book: true, steps: ["write_script", "split_scenes"] } });
  assert.deepEqual([preset.editing, preset.flow.name, preset.flow.note, preset.flow.steps.length], [null, "", "One picture per scene.", 2]);
  assert.deepEqual(run(preset, { type: "blank", kind: "part" }).flow, { name: "", note: "", kind: "part", book: false, steps: [] });
  const saved = run(preset, { type: "saved", id: "new-one" });
  assert.deepEqual([saved.editing, saved.rev], ["new-one", preset.rev]); // saving is not a change to the flow
});

test("a change can be taken back; typing in one field is one step back", () => {
  let h = startHistory();
  for (const a of [{ type: "add", unit: "write_script" }, { type: "meta", patch: { name: "N" } }, { type: "meta", patch: { name: "Ni" } }, { type: "meta", patch: { name: "Night" } },
    { type: "add", unit: "speak" }] as DraftAction[]) h = historyReducer(h, a);
  assert.deepEqual([h.now.flow.name, h.now.flow.steps.length, h.past.length], ["Night", 2, 3]);
  const rev = h.now.rev;
  h = historyReducer(h, { type: "undo" });
  assert.deepEqual([h.now.flow.name, h.now.flow.steps.length], ["Night", 1]);
  assert.ok(h.now.rev > rev); // an older check is not shown for the flow that came back
  h = historyReducer(h, { type: "undo" });
  assert.equal(h.now.flow.name, ""); // the whole name, not its last letter
  h = historyReducer(h, { type: "add", unit: "stitch" });
  assert.deepEqual(h.now.keys, ["s1", "s3"]); // the key of the step that was taken back is not handed out again
  h = historyReducer(historyReducer(historyReducer(h, { type: "undo" }), { type: "undo" }), { type: "undo" });
  assert.deepEqual([h.now.flow.steps.length, h.past.length], [0, 0]);
  assert.equal(historyReducer(h, { type: "undo" }), h);
  const kept = historyReducer(h, { type: "saved", id: "x" });
  assert.deepEqual([kept.now.editing, kept.past.length], ["x", 0]); // saving leaves nothing to take back
});

test("the draft is kept between visits and read back; anything that is not a flow reads as nothing", () => {
  const d = run(blankDraft(), { type: "open", recipe: RECIPE }, { type: "meta", patch: { note: "after dark" } });
  const back = readDraft(keepDraft(d));
  assert.deepEqual([back?.flow, back?.editing, back?.keys], [d.flow, "night-reels", ["s1", "s2"]]);
  for (const raw of [null, "", "{", "[]", "{\"flow\":{\"name\":1,\"steps\":[]}}", "{\"flow\":{\"name\":\"x\",\"steps\":[{\"unit\":3}]}}", "{\"flow\":{\"name\":\"x\"}}"])
    assert.equal(readDraft(raw), null);
  assert.deepEqual(readDraft("{\"flow\":{\"name\":\"x\",\"kind\":\"other\",\"book\":\"yes\",\"steps\":[{\"unit\":\"speak\"}]}}")?.flow,
    { name: "x", note: "", kind: "reel", book: false, steps: [{ unit: "speak", params: {} }] });
});

test("the draft says where it stands: empty, never saved, saved, or changed since it was saved", () => {
  assert.equal(draftState(blankDraft(), [RECIPE], UNITS).state, "empty");
  assert.equal(draftState(run(blankDraft(), { type: "add", unit: "speak" }), [RECIPE], UNITS).state, "new");
  const opened = run(blankDraft(), { type: "open", recipe: RECIPE });
  assert.deepEqual(draftState(opened, [RECIPE], UNITS), { state: "saved", saved: RECIPE });
  assert.equal(draftState(run(opened, { type: "meta", patch: { note: "after dark" } }), [RECIPE], UNITS).state, "edited");
  assert.equal(draftState(opened, [], UNITS).state, "new"); // the saved one is gone: what is left is a draft
});
