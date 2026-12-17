import assert from "node:assert/strict";
import { test } from "node:test";
import { buildHash, chipOf, flowRows, ownHash, parseHash, tplHash } from "../lib/tplview.ts";
import type { Template } from "../lib/types.ts";

test("the address picks the view, the template or the card", () => {
  assert.deepEqual(parseHash("#templates"), { view: "templates", tpl: null, card: null });
  assert.deepEqual(parseHash("#t-reels.daily"), { view: "templates", tpl: "reels.daily", card: null });
  assert.deepEqual(parseHash("#m_ab12cd"), { view: "cards", tpl: null, card: "m_ab12cd" });
  assert.deepEqual(parseHash("#ideas"), { view: "cards", tpl: null, card: null });
  assert.deepEqual(parseHash(""), { view: "cards", tpl: null, card: null });
  assert.equal(parseHash(tplHash("reels.daily")).tpl, "reels.daily");
  assert.equal(parseHash("#%E0%A4%A").view, "cards");
});

test("your own templates open in the editor; the old Blocks tab's addresses still land there", () => {
  const edit = (open: string | null, block: string | null) => ({ view: "templates", tpl: null, card: null, edit: { open, block } });
  assert.deepEqual(parseHash(ownHash("night-reels")), edit("night-reels", null));
  assert.equal(ownHash("night-reels"), "#t-recipe:night-reels");
  assert.deepEqual(parseHash(tplHash("recipe:night-reels")), edit("night-reels", null)); // the family key, as a card names it
  assert.deepEqual(parseHash(buildHash()), edit(null, null));
  assert.deepEqual(parseHash(buildHash("warm-pictures")), edit(null, "warm-pictures"));
  assert.deepEqual(parseHash("#blocks"), edit(null, null));
  assert.deepEqual(parseHash("#blocks/warm-pictures"), edit(null, "warm-pictures"));
  assert.deepEqual(parseHash("#t-recipe:"), { view: "templates", tpl: "recipe:", card: null }); // no id: not one of yours
});

test("the chip names the key and version, flags a match, or says no template", () => {
  assert.equal(chipOf({ template_key: "reels.daily", template_version: 1 }).text, "reels.daily · v1");
  assert.equal(chipOf({ template: "reels.daily", template_version: 2 }).text, "reels.daily · v2");
  const m = chipOf({ template_key: "reels.daily", template_inferred: true });
  assert.equal(m.text, "reels.daily (matched)");
  assert.match(m.title, /matched .* from its steps/);
  assert.deepEqual(chipOf({}), { key: null, text: "no template", title: "This card is not tied to a template." });
});

const T = { id: "reels.daily", cards: 3, steps: ["reels.pull", "reels.book"], connections: [{ id: "k", name: "Apify key" }], roles: [{ role: "worker", default: "sonnet" }], settings: { models: { worker: "haiku" } } } as unknown as Template;

test("the flow falls back to the steps, and fills role, model and connections", () => {
  assert.equal(flowRows(T).length, 2);
  assert.equal(flowRows(T)[1].n, 2);
  const f = flowRows({ ...T, flow: [{ order: 2, type: "b", roles: ["worker"], connections: ["k"], code: { file: "cc/x.py", line: 9, function: "run" }, stops_for_you: true }, { order: 1, type: "a", stops_for_you: "Preview" }] });
  assert.equal(f[0].type, "a");
  assert.equal(f[0].stops, "Preview");
  assert.equal(f[1].model, "haiku");
  assert.deepEqual(f[1].connections, ["Apify key"]);
  assert.equal(f[1].code, "cc/x.py:9 run()");
  assert.equal(f[1].stops, "Stops for you");
});

test("a step with no stop reads as empty, even when gated", () => {
  const f = flowRows({ ...T, flow: [{ order: 1, type: "a", stops_for_you: null, gated: true }, { order: 2, type: "b", stops_for_you: "ask before" }] });
  assert.equal(f[0].stops, "");
  assert.equal(f[1].stops, "ask before");
});

test("task history links retain the target mission", () => {
  assert.deepEqual(parseHash("#history"), { view:"history", tpl:null, card:null });
  assert.deepEqual(parseHash("#history/m_42"), { view:"history", tpl:null, card:"m_42" });
});
