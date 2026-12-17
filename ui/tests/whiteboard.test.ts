import assert from "node:assert/strict";
import { test } from "node:test";
import {
  BOARD_IDS, alertsFor, bars, boardFrom, boardHref, boardMode, tabWord, cellLook, clock, dayFromHash, firstRun, fitScale, freshLines, heat, loudest, mood, openAttr, openFromAttr, openFromHash, openHash, promptPath, sameOpen,
  settle, shownState, tracePath, zoomTo, type AgentState, type CalDay, type Open, type WbAgent, type WbCardView, type Whiteboard,
} from "../lib/whiteboard.ts";

const agent = (id: string, over: Partial<WbAgent> = {}): WbAgent => ({
  id, name: id, stage: "video", role: "render", steps: [`unit.${id}`], state: "idle", working: [], queued: 0, later: 0, paused: 0, held_n: 0, held: null,
  done_24h: 0, failed_24h: 0, spent_24h_usd: 0, last: null, cards: [], more_cards: 0, ...over,
});
const day = (over: Partial<CalDay> = {}): CalDay => ({ day: "2026-12-10", posts: 0, posted: 0, measured: 0, scheduled: 0, confirming: 0, unconfirmed: 0, removed: 0, ...over });

test("a stage shows its loudest agent: stuck, then needs you, then held, then working", () => {
  assert.equal(loudest(["idle", "working", "needs_you"]), "needs_you");
  assert.equal(loudest(["held", "working"]), "held");
  assert.equal(loudest(["done", "stuck", "needs_you"]), "stuck");
  assert.equal(loudest(["done", "failed"]), "failed");
  assert.equal(loudest([]), "idle");
});

test("the board never claims live work it cannot see", () => {
  const live = { failed: false, have: true, lastOkAgeS: 2, workerOn: true, stop: false };
  assert.equal(boardMode(live), "live");
  assert.equal(boardMode({ ...live, have: false }), "down");
  assert.equal(boardMode({ ...live, failed: true, lastOkAgeS: 45 }), "down");
  assert.equal(boardMode({ ...live, lastOkAgeS: 15 }), "reconnecting");
  assert.equal(boardMode({ ...live, stop: true, workerOn: false }), "stopped", "the stop switch outranks a worker that is off");
  assert.equal(boardMode({ ...live, workerOn: false }), "worker_off");
  assert.equal(shownState("working", "down"), "unknown");
  assert.equal(shownState("idle", "reconnecting"), "unknown");
  assert.equal(shownState("stuck", "worker_off"), "queued", "stuck needs a live worker");
  assert.equal(shownState("working", "stopped"), "held");
  assert.equal(shownState("needs_you", "stopped"), "needs_you");
  assert.equal(shownState("done", "live"), "done");
});

test("each state has its own robot", () => {
  assert.equal(mood("working", false), "on");
  assert.equal(mood("needs_you", false), "you");
  assert.equal(mood("stuck", false), "stuck");
  assert.equal(mood("failed", false), "stuck");
  assert.equal(mood("held", false), "paused");
  assert.equal(mood("idle", false), "sleep");
  assert.equal(mood("unknown", false), "sleep");
  assert.equal(mood("working", true), "paused", "the stop switch seats every robot");
});

test("a new state shows only after it has held for three seconds", () => {
  const pending = {};
  let shown: Record<string, AgentState> = settle({}, [{ id: "a", state: "queued" }], pending, 0);
  assert.equal(shown.a, "queued", "a new agent shows at once");
  shown = settle(shown, [{ id: "a", state: "working" }], pending, 1000);
  assert.equal(shown.a, "queued");
  shown = settle(shown, [{ id: "a", state: "queued" }], pending, 2000);
  shown = settle(shown, [{ id: "a", state: "working" }], pending, 2500);
  shown = settle(shown, [{ id: "a", state: "working" }], pending, 5000);
  assert.equal(shown.a, "queued", "the flap back to queued restarted the clock");
  shown = settle(shown, [{ id: "a", state: "working" }], pending, 5500);
  assert.equal(shown.a, "working");
  const same = settle(shown, [{ id: "a", state: "working" }], pending, 9000);
  assert.equal(same, shown, "nothing new returns the same object");
});

test("a calendar day shows the loudest thing on it", () => {
  assert.equal(cellLook(day()), "none");
  assert.equal(cellLook(day({ posts: 2, posted: 2, measured: 2 })), "posted");
  assert.equal(cellLook(day({ posts: 2, posted: 2, measured: 1 })), "measuring");
  assert.equal(cellLook(day({ posts: 1, scheduled: 1 })), "scheduled");
  assert.equal(cellLook(day({ posts: 1, confirming: 1 })), "confirming");
  assert.equal(cellLook(day({ posts: 2, posted: 1, measured: 1, unconfirmed: 1 })), "unconfirmed");
  assert.equal(cellLook(day({ removed: 1 })), "removed");
  assert.equal(dayFromHash("#day=2026-12-08"), "2026-12-08");
  assert.equal(dayFromHash("#day=tomorrow"), null);
  assert.equal(dayFromHash("#m_ab12"), null);
});

test("tracing a card lights the agents it is at and the ones it already passed", () => {
  const agents = [
    agent("draw", { working: [{ mission_id: "m1", title: "Reel", state: "running", step: "unit.draw_picture", job_id: "j", started_at: null, heartbeat_s: 1, stalled: false, line: null }] }),
    agent("speak", { cards: [{ mission_id: "m2", title: "Other", state: "queued", step: "unit.speak" }] }),
    agent("write_script"),
  ];
  assert.deepEqual([...tracePath(agents, "m1", null)], ["draw"]);
  const card = { mission_id: "m1", title: "Reel", status: "running", pause_reason: null, lines: [], steps: [{ step: "unit.write_script", agent: "write_script", status: "done", at: "" }] } as WbCardView;
  assert.deepEqual([...tracePath(agents, "m1", card)].sort(), ["draw", "write_script"]);
  assert.equal(tracePath(agents, "m2", card).has("write_script"), false, "another card's steps never light");
  assert.equal(tracePath(agents, null, card).size, 0);
});

test("the board fits, and zooms to a panel", () => {
  assert.equal(fitScale(1500, 3000, 1500, null), 1);
  assert.equal(fitScale(1500, 3000, 750, null), 0.5);
  assert.equal(fitScale(1500, 3000, 1500, 600), 0.3, "never smaller than can be read at all");
  assert.equal(fitScale(1500, 1000, 3000, 2000), 1, "never larger than life");
  const z = zoomTo({ x: 500, y: 1000, w: 400, h: 300 }, 1000, 800);
  assert.equal(z.scale, 1.6);
  assert.equal(z.left, (500 + 200) * 1.6 - 500);
  assert.equal(zoomTo({ x: 0, y: 0, w: 100, h: 100 }, 1000, 800).left, 0, "never scrolls past the start");
});

test("charts: a zero week stays flat and the heat has five levels", () => {
  assert.deepEqual(bars([0, 0, 0]), [0, 0, 0]);
  assert.deepEqual(bars([1, 2, 4]), [25, 50, 100]);
  assert.deepEqual([0, 1, 2, 3, 4].map((v) => heat(v, 4)), [0, 1, 2, 3, 4]);
  assert.equal(heat(5, 0), 0);
});

test("bubbles: only new lines, one per agent, and none on the first read", () => {
  const a = [{ at: "1", step: "unit.speak", agent: "speak", text: "speaking" }];
  assert.equal(freshLines(undefined, a).size, 0);
  const b = [{ at: "3", step: "unit.speak", agent: "speak", text: "newest" }, { at: "2", step: "unit.speak", agent: "speak", text: "older" }, ...a];
  assert.deepEqual([...freshLines(a, b)], [["speak", "newest"]]);
});

test("small words", () => {
  assert.equal(clock(5), "5s");
  assert.equal(clock(125), "2m 05s");
  assert.equal(clock(3 * 3600 + 120), "3h 02m");
  assert.equal(clock(-4), "0s");
  assert.equal(promptPath("projects/demo/command-center/market-decode.md"), "/market-decode");
});


// ---- full control --------------------------------------------------------------------------------------------------------

test("every kind of open part survives the hash and the data attribute", () => {
  const all: Open[] = [
    { k: "agent", id: "check_reel" }, { k: "day", day: "2026-12-09" }, { k: "source", slug: "app-store" }, { k: "card", id: "m_dc3cb9a483" },
    { k: "part", kind: "spend", key: "2026-12-10T14" }, { k: "part", kind: "memory", key: null },
  ];
  for (const o of all) {
    assert.deepEqual(openFromAttr(openAttr(o)), o);
    assert.deepEqual(openFromHash(openHash(o)), o);
    assert.ok(sameOpen(o, openFromHash(openHash(o))));
  }
  assert.equal(openHash(null), "");
});

test("a made-up or hostile hash opens nothing", () => {
  for (const h of ["#card=../../etc", "#agent=Robert');", "#day=2026-1-1", "#part=spend:<script>", "#source=A B", "#nope=1", "#part=", ""]) assert.equal(openFromHash(h), null, h);
  assert.equal(openFromAttr(undefined), null);
});

test("a failed post is the loudest thing a calendar cell can say", () => {
  assert.equal(cellLook(day({ posts: 2, posted: 1, measured: 1, failed: 1 })), "failed");
  assert.equal(cellLook(day({ posts: 2, posted: 1, measured: 1, unconfirmed: 1 })), "unconfirmed");
});

test("alerts fire only for a new card waiting or a newly stuck agent", () => {
  const stuck = agent("draw", { state: "stuck" });
  assert.deepEqual(alertsFor(null, 3, [stuck]), [], "nothing on the first read");
  assert.deepEqual(alertsFor({ turn: 3, stuck: new Set(["draw"]) }, 3, [stuck]), []);
  assert.deepEqual(alertsFor({ turn: 3, stuck: new Set() }, 4, [stuck]), ["1 more card needs you.", "draw is stuck."]);
  assert.deepEqual(alertsFor({ turn: 4, stuck: new Set() }, 2, []), [], "fewer waiting is not news");
});

test("the first-run checklist shows only where nothing has ever run", () => {
  const wb = (reels: number, agents: WbAgent[], running = 0) => ({ panels: { reels: { reels, posted: 0, measured: 0 } }, agents, running_cards: running }) as unknown as Whiteboard;
  assert.ok(firstRun(wb(0, [agent("a")])));
  assert.ok(!firstRun(wb(1, [agent("a")])));
  assert.ok(!firstRun(wb(0, [agent("a", { state: "queued" })])));
  assert.ok(!firstRun(wb(0, [agent("a")], 1)));
  assert.ok(!firstRun({ ...wb(0, [agent("a")]), panels: { reels: null } } as unknown as Whiteboard), "an unread panel is not a first run");
});

test("the address names one whiteboard per lane, and anything else is the Posting board", () => {
  assert.equal(boardFrom(""), "posting");
  assert.equal(boardFrom("?board=search"), "search");
  assert.equal(boardFrom("?view=cpp&board=cpp"), "cpp");
  for (const bad of ["?board=", "?board=Search", "?board=../x", "?board=store&board=cpp", "?board=%3Cscript%3E"]) assert.ok((BOARD_IDS as readonly string[]).includes(boardFrom(bad)), bad);
  assert.equal(boardFrom("?board=store&board=cpp"), "store", "the first one counts");
  assert.equal(boardHref("posting"), "/whiteboard");
  for (const id of BOARD_IDS) assert.equal(boardFrom(new URL(boardHref(id), "http://x").search), id, "a tab's link opens its own board");
});

test("a board tab says its loudest state in words", () => {
  const t = { id: "search" as const, title: "Search", sub: "SEO", working: 0, needs_you: 0, stuck: false, last_at: null, quiet: false };
  assert.equal(tabWord(t), "idle");
  assert.equal(tabWord({ ...t, quiet: true }), "quiet");
  assert.equal(tabWord({ ...t, working: 2, quiet: true }), "2 working", "a busy board is never quiet");
  assert.equal(tabWord({ ...t, working: 2, needs_you: 1 }), "1 needs you");
  assert.equal(tabWord({ ...t, needs_you: 3 }), "3 need you");
  assert.equal(tabWord({ ...t, needs_you: 3, stuck: true }), "stuck");
});
