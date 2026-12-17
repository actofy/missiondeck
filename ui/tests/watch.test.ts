import assert from "node:assert/strict";
import { test } from "node:test";
import { timerLabel } from "../lib/posting.ts";

test("the timer is only fine while something can post", () => {
  assert.equal(timerLabel({ timer: { installed: true }, posting: { can_post: true } }), "Timer on");
  assert.equal(timerLabel({ timer: { installed: true } }), "Timer on");
  assert.equal(timerLabel({ timer: { installed: true }, posting: { can_post: false } }), "Timer on, nothing can post");
  assert.equal(timerLabel({ timer: { installed: false }, posting: { can_post: false } }), "Timer off");
});
