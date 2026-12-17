import assert from "node:assert/strict";
import { test } from "node:test";
import { mergeSection, namedKeys, parseSection, sectionBody, setAt, type WsSection } from "../lib/wsettings.ts";

const S: WsSection[] = [
  { id: "basics", label: "Basics", part: "main", keys: ["name", "kind"], hint: "" },
  { id: "folders", label: "Folders", part: "main", keys: ["sources"], hint: "" },
  { id: "market", label: "Market", part: "market", hint: "" },
  { id: "other", label: "Other", part: "main", keys: [], hint: "" },
];
const named = namedKeys(S);
const full = { name: "Acme", sources: { dir: "/a" }, extra: 1, kind: "store" };

test("a tab edits only its own keys and the rest of the document is kept", () => {
  assert.deepEqual(sectionBody(S[1], full, named), { sources: { dir: "/a" } });
  assert.deepEqual(mergeSection(S[1], full, { sources: { dir: "/b" } }, named), { name: "Acme", extra: 1, kind: "store", sources: { dir: "/b" } });
  assert.deepEqual(sectionBody(S[3], full, named), { extra: 1 });
  assert.deepEqual(mergeSection(S[3], full, { extra: 2, more: true }, named), { name: "Acme", sources: { dir: "/a" }, kind: "store", extra: 2, more: true });
  assert.throws(() => mergeSection(S[3], full, { name: "x" }, named), /own tab/);
  assert.deepEqual(mergeSection(S[2], {}, { max_usd: 3 }, named), { max_usd: 3 });
});

test("setAt changes or removes one value without touching the original", () => {
  const v = { a: [1, 2, 3], b: { c: "x" } };
  assert.deepEqual(setAt(v, ["a", 1], undefined), { a: [1, 3], b: { c: "x" } });
  assert.deepEqual(setAt(v, ["b", "c"], "y"), { a: [1, 2, 3], b: { c: "y" } });
  assert.deepEqual(v, { a: [1, 2, 3], b: { c: "x" } });
});

test("the JSON box must hold a mapping", () => {
  assert.deepEqual(parseSection('{"a": 1}'), { a: 1 });
  assert.match(parseSection("[1]") as string, /mapping/);
  assert.match(parseSection("{a:") as string, /not valid JSON/);
});
