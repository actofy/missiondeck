import assert from "node:assert/strict";
import { test } from "node:test";
import { ago, factChips, tileFacts } from "../lib/tile.ts";
import type { Card } from "../lib/types.ts";

const NOW = Date.parse("2026-12-07T20:00:00Z");
const card = (over: Partial<Card> = {}): Card => ({
  id: "m_1", lane: "reels", title: "A reel", theme: null, result: null, why: null, question: null, cites: [], days: 1, day: null,
  lines: { metric: null, baseline: null, pass: null, stop: null, min_sample: null, decide_on: null }, basis: null, target: null, kill_rule: "",
  locks: { keys: [], cooldown_days: 0 }, show_me_first: false, costs: { buys: [], max_usd: 0, spent_usd: 0, model_usd: 0 },
  steps: [], publishes: [], checks: [], critic: null, pause_reason: null, later: false, back_at: null, signature: "s", sheet: null,
  phase: "you", need: null, ...over,
}) as Card;

test("a Market card says where it came from, its template, its facts and how far it got", () => {
  const f = tileFacts(card({
    title: "A tension text_hook reel",
    template_name: "Reels, daily",
    brief: { source: { area: "Market", reference: "", facts: { book: "019-how-to-win-friends-and-influence-people", format: "text_hook", hook: "tension" } } } as unknown as Card["brief"],
    steps: Array.from({ length: 6 }, () => ({ type: "x", publishes: false })),
    pipeline: { steps: [{ type: "a", state: "done", at: null, note: null }, { type: "b", state: "done", at: null, note: null }, { type: "c", state: "failed", at: null, note: null }], reels: [] },
    quote: { claude_max_usd: 1, buys_max_usd: 0, total_max_usd: 1, typical_usd: null, typical_n: 0 },
    spent_usd: 0.0418, need: "retry", phase_why: "no reel passed its checks.",
    created_at: "2026-12-07T19:30:37Z",
  }), NOW);
  assert.equal(f.from, "Market");
  assert.equal(f.template, "Reels, daily");
  assert.equal(f.title, "A tension text_hook reel");
  assert.deepEqual(f.chips.map((c) => c.k), ["book", "format", "hook"]);
  assert.equal(f.chips[0].v, "How to win friends and influence…");
  assert.ok(f.chips.every((c) => c.v.length <= 34));
  assert.deepEqual(f.steps, { done: 2, total: 6 });
  assert.equal(f.cost, "$0.04 of $1");
  assert.equal(f.age, "29m ago");
  assert.equal(f.note, "no reel passed its checks.");
  assert.equal(f.attention, true);
});

test("dates, links, ids and long paragraphs stay off the tile", () => {
  const chips = factChips({
    snapshot_date: "2026-12-04", source_url: "https://example.com", original_decision: "m_1",
    effort: "Small, about 1 hour: in App Store Connect, open each custom product page, assign keywords", metric: "installs_per_day", threshold: "50",
  });
  assert.deepEqual(chips.map((c) => c.k), ["metric", "threshold"]);
  assert.deepEqual(factChips(null), []);
});

test("a question card does not repeat its column, and a card with nothing to show stays bare", () => {
  const f = tileFacts(card({ lane: "decision", need: "answer", phase_why: "A question for you." }), NOW);
  assert.equal(f.note, null);
  assert.equal(f.attention, false);
  assert.equal(f.from, null);
  assert.equal(f.steps, null);
  assert.equal(f.cost, null);
  assert.equal(f.age, null);
});

test("age reads in minutes, hours, days and months", () => {
  assert.equal(ago("2026-12-07T19:59:30Z", NOW), "just now");
  assert.equal(ago("2026-12-07T17:00:00Z", NOW), "3h ago");
  assert.equal(ago("2026-12-04T07:00:00Z", NOW), "3d ago");
  assert.equal(ago("2026-08-01T00:00:00Z", NOW), "4mo ago");
  assert.equal(ago("not a date", NOW), null);
});
