import assert from "node:assert/strict";
import { test } from "node:test";
import { day, figure, isShare, plural, round1, stamp, usd, usd2, usdFine } from "../lib/format.ts";

test("usd rounds to the cent and drops zeros on whole amounts", () => {
  assert.equal(usd(5), "$5");
  assert.equal(usd(4.5), "$4.50");
  assert.equal(usd(1.236), "$1.24");
  assert.equal(usd(2.999), "$3");
  assert.equal(usd(0), "$0");
});

test("usd2 always shows two decimals", () => {
  assert.equal(usd2(5), "$5.00");
  assert.equal(usd2(0.1 + 0.2), "$0.30");
});

test("usdFine keeps fractions of a cent", () => {
  assert.equal(usdFine(0.0042), "$0.0042");
  assert.equal(usdFine(0.5), "$0.50");
  assert.equal(usdFine(0), "$0.00");
});

test("plural counts with the right word", () => {
  assert.equal(plural(1, "reel"), "1 reel");
  assert.equal(plural(0, "reel"), "0 reels");
  assert.equal(plural(3, "reel"), "3 reels");
  assert.equal(plural(2, "box", "boxes"), "2 boxes");
  assert.equal(plural(1, "box", "boxes"), "1 box");
});

test("day takes a plain day or a full timestamp", () => {
  assert.equal(day("2026-10-21"), "Oct 21");
  assert.equal(day("2026-10-21T23:59:00Z"), "Oct 21");
  assert.equal(day("2026-10-21 08:00:00"), "Oct 21");
});

test("stamp is the day and the minute", () => {
  assert.equal(stamp("2026-12-07T09:30:15Z"), "2026-12-07 09:30");
  assert.equal(stamp("2026-12-07 09:30:15"), "2026-12-07 09:30");
});

test("round1 keeps one decimal at most", () => {
  assert.equal(round1(8.04), "8");
  assert.equal(round1(8.46), "8.5");
  assert.equal(round1(9), "9");
});

test("shares read as percentages, other figures as plain numbers", () => {
  assert.equal(isShare("reels.watch_ratio"), true);
  assert.equal(isShare("reels.views"), false);
  assert.equal(isShare(null), false);
  assert.equal(figure("reels.watch_ratio", 0.456), "45.6%");
  assert.equal(figure("reels.views", 12.3456), "12.35");
  assert.equal(figure(null, 3), "3");
});
