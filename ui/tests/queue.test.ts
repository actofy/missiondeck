import assert from "node:assert/strict";
import { test } from "node:test";
import { ACTIVE_COLS, COLS, NO_SOURCE, OUTCOME_COLS, boardStageForHash, narrow, sourceCounts, columnFor, beat, findCard, group, mergeEvents, phasePill, place, controls } from "../lib/queue.ts";
import { ACTION_OPS, type Action, type Card, type Queue } from "../lib/types.ts";

const card = (o: Partial<Card>): Card => ({ id: "m_1", lane: "reels", title: "t", steps: [{ type: "x", publishes: false }], question: null, later: false, pause_reason: null, ...o }) as Card;
const q = (o: Partial<Queue>): Queue => ({ waiting: [], running: [], paused: [], results: [], ...o });
const isDecision = (c: Card) => c.steps.length === 0 && !!c.question;

test("a card is placed as the engine said, whatever list it came in", () => {
  const p = place(card({ phase: "results", need: null, phase_why: "Waits for its read." }), "running");
  assert.equal(p.phase, "results");
  assert.equal(p.why, "Waits for its read.");
  assert.equal(place(card({ phase: "you", need: "preview" }), "paused").need, "preview");
});

test("group puts each card once in its column, stalled in running, decisions first, later apart", () => {
  const g = group(
    q({
      waiting: [card({ id: "a", phase: "you", need: "yes" }), card({ id: "b", question: "?", steps: [], phase: "you", need: "answer" }), card({ id: "c", later: true, phase: "you", need: "yes" })],
      running: [card({ id: "d", phase: "stalled" }), card({ id: "e", phase: "ready" }), card({ id: "f", phase: "results" })],
      paused: [card({ id: "g", phase: "blocked", pause_reason: "weird" })],
      results: [card({ id: "h", phase: "done" }) as never],
    }),
    isDecision,
  );
  assert.deepEqual(g.cols.you.map((p) => p.card.id), ["b", "a"]);
  assert.deepEqual(g.aside.map((p) => p.card.id), ["c"]);
  assert.deepEqual(g.cols.running.map((p) => p.card.id), ["d"]);
  assert.deepEqual(g.cols.ready.map((p) => p.card.id), ["e"]);
  assert.deepEqual(g.cols.results.map((p) => p.card.id), ["f"]);
  assert.deepEqual(g.cols.blocked.map((p) => p.card.id), ["g"]);
  assert.deepEqual(g.cols.done.map((p) => p.card.id), ["h"]);
});

const from = (area: string | null, o: Partial<Card> = {}) => card({ brief: area === null ? undefined : { source: { area } } as Card["brief"], phase: "you", need: "yes", ...o });

test("pinned cards lead their column, the last pinned on top, and keep the order of the rest", () => {
  const g = group(q({ waiting: [
    card({ id: "a", phase: "you", need: "yes" }), card({ id: "b", question: "?", steps: [], phase: "you", need: "answer" }),
    card({ id: "p1", phase: "you", need: "yes", pinned_at: "2026-12-01T00:00:00Z" }), card({ id: "p2", phase: "you", need: "yes", pinned_at: "2026-12-05T00:00:00Z" }),
    card({ id: "l", later: true, phase: "you", need: "yes" }), card({ id: "lp", later: true, phase: "you", need: "yes", pinned_at: "2026-12-02T00:00:00Z" }),
  ] }), isDecision);
  assert.deepEqual(g.cols.you.map((p) => p.card.id), ["p2", "p1", "b", "a"]);
  assert.deepEqual(g.aside.map((p) => p.card.id), ["lp", "l"]);
});

test("sourceCounts names each source once, the most first, and the unrecorded last", () => {
  const counts = sourceCounts(q({ waiting: [from("Planner", { id: "1" }), from(null, { id: "2" }), from("Market", { id: "3" }), from("  ", { id: "6" })],
    running: [from("Market", { id: "4" })], results: [from("Market", { id: "4" }) as never, from("Weekly scout", { id: "5" }) as never] }));
  assert.deepEqual(counts, [{ name: "Market", count: 2 }, { name: "Planner", count: 1 }, { name: "Weekly scout", count: 1 }, { name: NO_SOURCE, count: 2 }]);
});

test("narrow keeps one source, or only pinned cards, and lays unsaved pins over", () => {
  const queue = q({ waiting: [from("Market", { id: "m" }), from("Planner", { id: "p", pinned_at: "2026-12-01T00:00:00Z" }), from(null, { id: "n" })],
    paused: [from("Market", { id: "mp", phase: "blocked" })] });
  const ids = (x: Queue) => [...x.waiting, ...x.paused].map((c) => c.id);
  assert.deepEqual(ids(narrow(queue, { source: "Market" })), ["m", "mp"]);
  assert.deepEqual(ids(narrow(queue, { source: NO_SOURCE })), ["n"]);
  assert.deepEqual(ids(narrow(queue, { pinnedOnly: true })), ["p"]);
  const laid = narrow(queue, { pins: { m: "2026-12-07T00:00:00Z", p: null }, pinnedOnly: true });
  assert.deepEqual(ids(laid), ["m"]);
  assert.deepEqual(ids(narrow(queue)), ["m", "p", "n", "mp"]);
});

test("findCard looks in every list", () => {
  assert.equal(findCard(q({ paused: [card({ id: "z", phase: "you", need: "preview" })] }), "z")?.need, "preview");
  assert.equal(findCard(q({}), "z"), null);
  assert.equal(findCard(undefined, "z"), null);
});

test("beat words", () => {
  assert.deepEqual(beat(null, true), { text: "at rest", live: false });
  assert.deepEqual(beat(4, false), { text: "at rest", live: false });
  assert.deepEqual(beat(4, true), { text: "live", live: true });
  assert.deepEqual(beat(40, true), { text: "silent 40 s", live: false });
  assert.equal(beat(300, true).text, "silent 5 min");
});

test("mergeEvents appends only newer lines and caps the list", () => {
  const a = [{ id: 1 }, { id: 2 }];
  assert.deepEqual(mergeEvents(a, [{ id: 2 }, { id: 3 }]).map((e) => e.id), [1, 2, 3]);
  assert.equal(mergeEvents(a, []), a);
  assert.equal(mergeEvents(a, [{ id: 3 }, { id: 4 }], 3).length, 3);
});

test("the default and task deep links show all stages while stage links focus the board", () => {
  for (const hash of ["", "#m_123", "#unknown", "#all"]) assert.equal(boardStageForHash(hash), "all");
  for (const hash of ["#ready", "#stage/ready"]) assert.equal(boardStageForHash(hash), "ready");
  assert.equal(boardStageForHash("#waiting"), "you");
  assert.equal(boardStageForHash("#stage/answered"), "answered");
});

test("an approved task stays traceable across the real worker stages", () => {
  const id = "m_fix";
  for (const [bucket, phase, need, column] of [
    ["waiting", "you", "yes", "you"], ["running", "ready", null, "ready"], ["running", "running", null, "running"],
    ["paused", "you", "release", "you"], ["running", "results", null, "results"], ["results", "done", null, "done"],
  ] as const) {
    const data = q({[bucket]:[card({id,phase,need})]});
    assert.equal(columnFor(findCard(data,id)!),column);
    assert.deepEqual(group(data,isDecision).cols[column].map(p => p.card.id),[id]);
  }
});

test("recorded answers and stopped work do not count as completed runs", () => {
  const row = (id: string, o: Partial<Card>) => card({id, phase:"done",...o}) as Queue["results"][number];
  const data = q({results:[
    row("answer",{status:"done", lane:"decision",question:"Proceed?",steps:[]}),
    row("stopped",{status:"killed"}),row("import",{status:"done",steps:[]}),row("nojob",{status:"done",pipeline:null}),row("work",{status:"done"}),
  ]});
  const {cols} = group(data,isDecision);
  assert.deepEqual(cols.answered.map(x => x.card.id),["answer"]);
  assert.deepEqual(cols.closed.map(x => x.card.id),["stopped","import","nojob"]);
  assert.deepEqual(cols.done.map(x => x.card.id),["work"]);
});

test("the default board shows only active work and old stage links still resolve", () => {
  assert.deepEqual(ACTIVE_COLS.map(c => c.id), ["you", "ready", "running", "blocked", "results"]);
  assert.deepEqual(OUTCOME_COLS.map(c => c.id), ["done", "answered", "closed"]);
  for (const id of ["ideas", "done", "answered", "closed"]) assert.equal(boardStageForHash("#stage/" + id), id);
});

test("the Turn panel draws exactly what the engine listed: buttons, then forms, Stop apart", () => {
  assert.deepEqual(controls(undefined), { buttons: [], forms: [], stop: null });
  assert.deepEqual(controls([]), { buttons: [], forms: [], stop: null });
  const a = (op: Action["op"]): Action => ({ op, label: op });
  const c = controls([a("retry"), a("adopt_pr"), a("stop"), a("close"), a("clear_hold")]);
  assert.deepEqual(c.buttons.map((x) => x.op), ["retry", "clear_hold"]);
  assert.deepEqual(c.forms.map((x) => x.op), ["adopt_pr", "close"]);
  assert.equal(c.stop?.op, "stop");
  // the engine's Scout link is a button-row item; an op this UI does not know is dropped, not drawn as a form
  assert.deepEqual(controls([a("scout")]).buttons.map((x) => x.op), ["scout"]);
  assert.deepEqual(controls([{ op: "future_op", label: "?" } as unknown as Action]), { buttons: [], forms: [], stop: null });
  // every op the contract names lands in exactly one place, so every one has a control
  for (const op of ACTION_OPS) {
    const r = controls([a(op)]);
    assert.equal(r.buttons.length + r.forms.length + (r.stop ? 1 : 0), 1, op);
  }
});

test("one pill word per phase, taken from the board's columns", () => {
  const words = { you: "Needs review", ready: "Queued", running: "Running", blocked: "Blocked", results: "Measuring", done: "Completed" } as const;
  for (const [phase, word] of Object.entries(words)) {
    assert.equal(COLS.find((c) => c.id === phase)?.title, word);
    assert.ok(phasePill(phase).text.endsWith(word), phase);
  }
  assert.equal(phasePill("waiting").text, phasePill("you").text); // the template list's older word
  assert.equal(phasePill("stalled").text, "! Stalled");
  assert.equal(phasePill("running", { silent: true }).text, "! Silent");
  assert.equal(phasePill("you", { release: true }).text, "Review release");
  assert.equal(phasePill("done", { col: "answered" }).text, "Answered");
  assert.equal(phasePill("done", { col: "done" }).text, "✓ Completed");
});
