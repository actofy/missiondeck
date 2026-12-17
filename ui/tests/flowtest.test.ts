import assert from "node:assert/strict";
import { test } from "node:test";
import { acceptFor, liveChoices, mapStates, mediaKind, nodeRuns, rowWords, scriptOf, testSummary, tryUrl } from "../lib/flowtest.ts";
import type { FlowTest, PaidCall, TestRow } from "../lib/types.ts";

const row = (key: string, state: TestRow["state"], extra: Partial<TestRow> = {}): TestRow => ({ key, label: key, runs: "stand-in", state, ...extra });
const step = (n: number, unit: string, state: TestRow["state"], extra: Partial<TestRow> = {}) => row(`step-${n}`, state, { n, unit, label: unit, ...extra });
const flowTest = (rows: TestRow[], extra: Partial<FlowTest> = {}): FlowTest => ({
  id: "20261207-101500-test-abc123", app: "demo", name: "Images + voice", kind: "reel", book: true, mode: "rehearse", live: [], accept_usd: 0, worst_usd: 0,
  state: "running", started_at: "2026-12-07T10:15:00+00:00", finished_at: null, brief: {}, rows, spent_usd: 0, error: null, video: null, checked: null, trace: [], ...extra,
});

test("a live test offers each capability the flow calls, with who answers and its worst cost; Claude is not a buy", () => {
  const calls: PaidCall[] = [
    { step: "write_script", capability: "text", provider: "anthropic", model: "claude", source: null, calls: 1, each_usd: 0 },
    { step: "speak", capability: "speech", provider: "cartesia", model: "sonic-2", source: "cartesia", calls: 5, each_usd: 0.006 },
    { step: "draw_picture", capability: "image", provider: "openai", model: "gpt-image-2", source: "openai", calls: 5, each_usd: 0.011 },
    { step: "draw_picture", capability: "image", provider: "openai", model: "gpt-image-2", source: "openai", calls: 1, each_usd: 0.011 },
  ];
  const c = liveChoices(calls);
  assert.deepEqual(c.map((x) => x.cap), ["text", "image", "speech"]); // the order the words are listed in, not the order of the calls
  assert.deepEqual(c[0], { cap: "text", label: "Script", who: "anthropic claude", usd: 0, paid: false });
  assert.deepEqual(c[1], { cap: "image", label: "Pictures", who: "openai gpt-image-2", usd: 0.066, paid: true });
  assert.equal(c[2].usd, 0.03);
  assert.equal(acceptFor(c, ["speech"]), 0.03);
  assert.equal(acceptFor(c, ["image", "speech"]), 0.1); // 0.096, rounded up to the cent
  assert.equal(acceptFor(c, ["text"]), 0);
  assert.equal(acceptFor(c, []), 0);
});

test("each row says where it is in a few words, and the test in one line", () => {
  assert.equal(rowWords(step(4, "draw_picture", "running", { items: { done: 2, of: 5 } })), "running · 2 of 5");
  assert.equal(rowWords(step(2, "write_script", "running")), "running…");
  assert.equal(rowWords(step(2, "write_script", "done", { ms: 2140 })), "done in 2.1 s");
  assert.equal(rowWords(step(2, "write_script", "done", { ms: 75_000 })), "done in 1 min 15 s");
  assert.equal(rowWords(step(2, "write_script", "error")), "failed");
  assert.equal(rowWords(step(2, "write_script", "waiting")), "waiting");
  const rows = [row("input", "done"), step(1, "decode_source", "done"), step(2, "write_script", "done"), step(3, "draw_picture", "running", { items: { done: 1, of: 3 } }), step(4, "stitch", "waiting"), row("book", "waiting")];
  assert.equal(testSummary(flowTest(rows)), "Step 3 of 4: draw_picture (1 of 3 done)");
  const done = flowTest(rows.map((r) => ({ ...r, state: "done" as const })), { state: "done", finished_at: "2026-12-07T10:15:42+00:00", checked: { passed: true, reasons: [] } });
  assert.equal(testSummary(done), "Done in 42 s: the reel passed every check. Nothing was spent.");
  const held = { ...done, mode: "live" as const, spent_usd: 0.03, checked: { passed: false, reasons: ["too short"] } };
  assert.equal(testSummary(held), "Done in 42 s: the check held the reel: too short. Spent $0.03.");
  const failed = flowTest([row("input", "done"), step(1, "write_script", "error", { error: "boom" }), step(2, "stitch", "skipped")], { state: "stopped", error: "write_script: boom" });
  assert.equal(testSummary(failed), "Stopped at write_script: write_script: boom. Nothing was spent.");
});

test("the canvas shows each step's state by its place in the flow; the built-in's map adds booking and leaves out measuring", () => {
  const t = flowTest([row("input", "done"), step(1, "write_script", "done", { ms: 900 }), step(2, "speak", "running", { items: { done: 1, of: 2 } }), step(3, "stitch", "waiting"), row("book", "waiting")]);
  assert.deepEqual(nodeRuns(t, 4), [{ state: "done", text: "done in 0.9 s" }, { state: "running", text: "running · 1 of 2" }, { state: "waiting", text: "waiting" }, null]);
  assert.deepEqual(nodeRuns(null, 2), [null, null]);
  const types = ["unit.write_script", "unit.speak", "unit.stitch", "reels.book", "reels.measure", "reels.result"];
  assert.deepEqual(mapStates(t, types), ["done", "running", "todo", "todo", "todo", "todo"]);
  const ended = { ...t, state: "stopped" as const, rows: [row("input", "done"), step(1, "write_script", "done"), step(2, "speak", "error"), step(3, "stitch", "skipped"), row("book", "skipped")] };
  assert.deepEqual(mapStates(ended, types), ["done", "stopped", "skip", "skip", "skip", "skip"]);
  assert.deepEqual(mapStates(null, types), types.map(() => "neutral"));
});

test("a script is read from a step's result only when it is one, and test files are linked under the engine's try folder", () => {
  const out = { hook_text: "Start now", scenes: [{ on_screen: "One", narration: "Say one", image_prompt: "a door" }, 7], posts: [{ channel: "youtube", caption: "c", title: "T" }, { channel: "instagram", caption: "d" }] };
  assert.deepEqual(scriptOf(out), { hook: "Start now", scenes: [{ on_screen: "One", narration: "Say one", image_prompt: "a door" }], posts: [{ channel: "youtube", caption: "c", title: "T" }, { channel: "instagram", caption: "d" }] });
  for (const not of [null, "text", [1], { scenes: [] }, { hook_text: "x", scenes: "no" }]) assert.equal(scriptOf(not), null);
  assert.equal(mediaKind("3-draw_picture/item-0/run/pic.png"), "picture");
  assert.equal(mediaKind("a/b.JPG"), "picture");
  assert.equal(mediaKind("a/voice.mp3"), "sound");
  assert.equal(mediaKind("a/reel.mp4"), "video");
  assert.equal(mediaKind("a/notes.txt"), null);
  assert.equal(tryUrl("http://e", "demo", "20261207-101500-test-abc123", "4-speak/item 1/v.mp3"), "http://e/media/try/demo/20261207-101500-test-abc123/4-speak/item%201/v.mp3");
});
