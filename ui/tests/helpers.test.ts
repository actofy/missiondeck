import assert from "node:assert/strict";
import { test } from "node:test";
import { plainMessage } from "../lib/plain.ts";
import { PAUSE } from "../lib/queue.ts";
import { cardLink, historyLink, templateLink } from "../lib/tabs.ts";

test("a failure reads as a sentence", () => {
  assert.equal(plainMessage(400, "the sheet is missing"), "The sheet is missing.");
  assert.equal(plainMessage(400, "Done already!"), "Done already!");
  assert.match(plainMessage(409, "card changed: sig"), /read the card again/);
  assert.equal(plainMessage(409, "worker busy"), "Worker busy.");
});

test("queue links encode the id", () => {
  assert.equal(cardLink("m_0123456789"), "/queue#m_0123456789");
  assert.equal(cardLink("a b/c"), "/queue#a%20b%2Fc");
  assert.equal(historyLink("m_1"), "/queue#history/m_1");
  assert.equal(templateLink("reels.make video"), "/queue#t-reels.make%20video");
});

test("pause prefixes are the engine's own words", () => {
  assert.equal(PAUSE.preview, "preview");
  assert.equal(PAUSE.review, "review: ");
  assert.equal(PAUSE.look, "look: ");
  assert.equal(PAUSE.handoff, "needs a Claude session: ");
  assert.ok("needs a Claude session: x.md".startsWith(PAUSE.handoff));
});
