import assert from "node:assert/strict";
import { test } from "node:test";
import { ago, canSuggest, cardMeta, normalizeLanes, runLine, runPrice, sourceLine, suggestPrice, type Lane, type LaneCard } from "../lib/lanes.ts";

const NOW = Date.parse("2026-12-08T12:00:00Z");
const fmt = { compact: (n: number) => `${Math.round(n / 1000)}K`, times: (n: number) => `${n}×` };

function lane(over: Partial<Lane> = {}): Lane {
  return {
    id: "big-ideas", name: "Big ideas", source: "youtube", phrases: ["stoicism", "psychology facts"], paid: false, state: "ready", note: null,
    last_run: { kind: "live", state: "done", started_at: "2026-12-08T09:58:00Z", finished_at: "2026-12-08T10:00:00Z", found: 40, added: 3, spent_usd: 0.02, mission_id: null, note: null },
    last_suggest: null, runs: 1, price: { run_max_usd: 0.5, run_free: true, suggest_max_usd: 0.15 },
    counts: { cards: 3, finds: 3, ideas: 0, decoded: 2 }, cards: [], ...over,
  };
}

function card(over: Partial<LaneCard> = {}): LaneCard {
  return {
    id: "lc_1", kind: "find", source_kind: "reel", ref: "mi_1", run_id: "lr_1", created_at: "2026-12-08T10:00:00Z", best: false, title: "T", angle: null, why: null,
    thumb: null, url: null, account: null, platform: "youtube", views: 120000, outlier: 9.2, hook_type: null, format: null, opening: null, pattern: null,
    pattern_status: null, expired: false, make: { kind: "reel", ref: "mi_1" }, ...over,
  };
}

test("normalizeLanes keeps only well-formed lanes and survives nothing", () => {
  assert.deepEqual(normalizeLanes(undefined), { app: "", lanes: [], error: null, running: null });
  const got = normalizeLanes({ app: "demo", lanes: [lane(), { id: 3 }, null, { id: "x" }], error: null, running: "big-ideas" });
  assert.equal(got.lanes.length, 1);
  assert.equal(got.running, "big-ideas");
  assert.equal(normalizeLanes({ lanes: [], error: "lane 1: bad id" }).error, "lane 1: bad id");
});

test("a lane says its source, its last run and what a click costs before the click", () => {
  assert.equal(sourceLine(lane()), "YouTube · 2 phrases");
  assert.equal(sourceLine(lane({ source: "ad_library", paid: true, phrases: [] })), "Meta Ad Library · paid");
  assert.equal(runLine(lane(), NOW), "Last run 2 h ago");
  assert.equal(runLine(lane({ state: "running" }), NOW), "Running now");
  assert.equal(runLine(lane({ state: "waiting" }), NOW), "Waiting for your yes in the Queue");
  assert.equal(runLine(lane({ last_run: null }), NOW), "Never run live");
  assert.equal(runLine(lane({ last_run: { ...lane().last_run!, kind: "stored" } }), NOW), "Never run live");
  assert.equal(runLine(lane({ last_run: { ...lane().last_run!, state: "stopped" } }), NOW), "Last run stopped 2 h ago");
  assert.equal(runPrice(lane()), "Searching YouTube is free. Reading the new reels stops before $0.50.");
  assert.equal(runPrice(lane({ source: "instagram", paid: true, price: { run_max_usd: 0.11, run_free: false, suggest_max_usd: 0.15 } })),
    "A priced card for Instagram, at most $0.11, waits for your yes in the Queue.");
  assert.equal(suggestPrice(lane()), "One model call, at most $0.15.");
});

test("Suggest needs decoded finds and no run going", () => {
  assert.equal(canSuggest(lane()), true);
  assert.equal(canSuggest(lane({ counts: { cards: 3, finds: 3, ideas: 0, decoded: 0 } })), false);
  assert.equal(canSuggest(lane({ state: "running" })), false);
});

test("ago reads like a person", () => {
  assert.equal(ago("2026-12-08T11:59:30Z", NOW), "just now");
  assert.equal(ago("2026-12-08T11:55:00Z", NOW), "5 min ago");
  assert.equal(ago("2026-12-07T11:00:00Z", NOW), "yesterday");
  assert.equal(ago("2026-12-04T12:00:00Z", NOW), "4 days ago");
  assert.equal(ago("2026-11-01T12:00:00Z", NOW), "Nov 1");
});

test("a card's readout: the outlier and views for a find, the kind for an idea", () => {
  assert.equal(cardMeta(card(), fmt), "9.2× · 120K views");
  assert.equal(cardMeta(card({ expired: true, views: null }), fmt), "9.2× · details expired");
  assert.equal(cardMeta(card({ kind: "idea", source_kind: "pattern", hook_type: "promise", format: "list" }), fmt), "Pattern · promise · list");
  assert.equal(cardMeta(card({ kind: "idea", source_kind: "gap", hook_type: "question" }), fmt), "Gap · question");
});
