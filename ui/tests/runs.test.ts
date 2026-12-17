import assert from "node:assert/strict";
import { test } from "node:test";
import { changeWords, changed, groupTemplates, quoteLines } from "../lib/runs.ts";
import type { RunSettings, Template } from "../lib/types.ts";

const S: RunSettings = { show_me_first: false, ask_before: [], retries: 3, claude_max_usd: 1, models: {} };
const t = (id: string, cards: number) => ({ id, cards }) as Template;

test("templates are grouped by lane and ordered by cards made", () => {
  const g = groupTemplates([t("decision", 4), t("seo.page", 0), t("reels.pull", 0), t("reels.daily", 7), t("aeo.page", 4), t("retro.weekly", 1), t("store_pages.review", 2)]);
  assert.deepEqual(g.map((x) => x.id), ["reels", "site", "store", "questions", "system"]);
  assert.deepEqual(g[0].items.map((x) => x.id), ["reels.daily", "reels.pull"]);
  assert.deepEqual(g[1].items.map((x) => x.id), ["aeo.page", "seo.page"]);
});

test("changes are only what differs, and are told in words", () => {
  const to: RunSettings = { ...S, retries: 2, ask_before: ["reels.book"], models: { worker: "claude-haiku-5-5" } };
  assert.deepEqual(changed(S, S), {});
  assert.deepEqual(changed(S, to), { ask_before: ["reels.book"], retries: 2, models: { worker: "claude-haiku-5-5" } });
  const w = changeWords(S, to, { worker: "claude-sonnet-5-5" });
  assert.equal(w.length, 3);
  assert.match(w.join(" "), /was claude-sonnet-5-5/);
  assert.deepEqual(changeWords(S, S), []);
});

test("the quote says the most, purchases and what recent cards spent", () => {
  assert.deepEqual(quoteLines({ claude_max_usd: 1, buys_max_usd: 0, total_max_usd: 1, typical_usd: null }), ["At most $1. It stops and asks before passing it."]);
  const l = quoteLines({ claude_max_usd: 1, buys_max_usd: 4.5, total_max_usd: 5.5, typical_usd: 0.42 });
  assert.equal(l.length, 3);
  assert.match(l[2], /about \$0\.42/);
});
