import assert from "node:assert/strict";
import { test } from "node:test";
import { failKind } from "../lib/market.ts";
import { NOT_READ, stars, val } from "../lib/stores.ts";

test("a refused card reads as full, held or error", () => {
  assert.equal(failKind(409, "No free slot in the next 14 days"), "full");
  assert.equal(failKind(409, "The review turned this card down"), "held");
  assert.equal(failKind(500, "No free slot"), "error");
  assert.equal(failKind(0, "This interface could not be reached."), "error");
});

test("a number that was not read says so", () => {
  const n = { value: null, source: "unknown" as const, at: null };
  assert.equal(val(n), NOT_READ);
  assert.equal(val({ ...n, value: 1200 }, (v) => `${v / 1000}K`), "1.2K");
  assert.equal(val({ ...n, value: 7 }), "7");
});

test("stars draw five, clamped, with the number", () => {
  assert.equal(stars(4), "★★★★☆ 4 of 5");
  assert.equal(stars(4.6), "★★★★★ 4.6 of 5");
  assert.equal(stars(0), "☆☆☆☆☆ 0 of 5");
  assert.equal(stars(9), "★★★★★ 9 of 5");
});
