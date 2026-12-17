import assert from "node:assert/strict";
import { test } from "node:test";
import { handleAct } from "../lib/act.ts";
import { comparison, cppUpstream, earlierVersions, featureFrames, firstThree, frameDuration, nextFrame, parseStoreLocation, preferredVersion, revealScroll, storeUrl, storesOpen } from "../lib/cpp.ts";

const pages = Array.from({ length: 7 }, (_, i) => ({ position: i + 1, id: "image-" + i }));
const family = { sequences: { iphone: pages, ipad: pages.slice(0, 6) } };

test("first three keeps order and does not borrow the other device", () => {
  assert.deepEqual(firstThree(family, "iphone"), pages.slice(0, 3));
  assert.equal(family.sequences.iphone.length, 7);
  const preview = firstThree(family, "iphone");
  preview.pop();
  assert.equal(family.sequences.iphone.length, 7);
  assert.deepEqual(firstThree({ sequences: { ipad: [{ id: "ipad" }] } }, "iphone"), []);
  assert.deepEqual(firstThree({ sequences: { ipad: [{ id: "ipad" }] } }, "ipad"), [{ id: "ipad" }]);
});

test("comparison uses earlier versions of the same family only", () => {
  const v4 = { id: "four", version: 4, revision: 1, label: "V4", payload: { families: { main: family } } };
  const v5 = { id: "five", version: 5, revision: 1, label: "V5", payload: { families: { main: family } } };
  const unrelated = { id: "other", version: 3, revision: 1, payload: { families: { stoic: family } } };
  assert.deepEqual(earlierVersions([v4, unrelated, v5], v5, "main"), [v4]);
  assert.deepEqual(comparison(v4, v5, "main", "iphone").map((row) => [row.label, row.pages.map((page) => page.position)]), [["V4", [1, 2, 3]], ["V5", [1, 2, 3]]]);
});

test("motion helpers never substitute a phone frame and stay in range", () => {
  const feature = { frames: { iphone: [{ id: "phone-concept", duration_ms: 1800 }] } };
  assert.deepEqual(featureFrames(feature, "ipad"), []);
  assert.equal(featureFrames(feature, "iphone")[0].id, "phone-concept");
  assert.equal(frameDuration({ duration_ms: 100 }), 500);
  assert.equal(frameDuration({ duration_ms: 99000 }), 8000);
  assert.equal(frameDuration({ duration_ms: 1800 }), 1800);
  assert.equal(nextFrame(0, 3), 1);
  assert.equal(nextFrame(2, 3), 0);
  assert.equal(nextFrame(0, 0), 0);
});

test("an explicit current design wins over the latest draft", () => {
  const v4 = { id: "v4", version: 4, payload: { families: { main: family } } };
  const v5 = { id: "v5", version: 5, payload: { families: { main: family } } };
  assert.equal(preferredVersion([v4, v5], { main: { version_id: "v4" } }, "main")?.id, "v4");
  assert.equal(preferredVersion([v4, v5], { main: { version_id: null } }, "main")?.id, "v5");
  assert.equal(preferredVersion([v4, v5], {}, "main")?.id, "v5");
});

test("the version row scrolls inside itself", () => {
  assert.equal(revealScroll(0, 350, 650, 173, 1000), 561.5);
  assert.equal(revealScroll(100, 350, 150, 173, 1000), 100);
  assert.equal(revealScroll(500, 350, 0, 173, 1000), 0);
  assert.equal(revealScroll(0, 900, 650, 173, 850), 0);
});

test("store links keep the stores hash and survive reload", () => {
  assert.equal(storesOpen("/search#stores"), true);
  assert.equal(storesOpen("/search"), false);
  assert.equal(storesOpen("/search#store"), false);
  assert.equal(storeUrl({ view: "overview", family: "", version: "", device: "iphone", tab: "gallery" }), "/search#stores");
  const cpp = storeUrl({ view: "cpp", family: "main", version: "v7-r1-5c36bed3c7", device: "ipad", tab: "screens" });
  assert.equal(cpp, "/search?view=cpp&device=ipad&family=main&version=v7-r1-5c36bed3c7&tab=screens#stores");
  assert.deepEqual(parseStoreLocation(cpp), { view: "cpp", family: "main", version: "v7-r1-5c36bed3c7", device: "ipad", tab: "screens" });
  assert.equal(parseStoreLocation("/search?view=mascots#stores").view, "mascots");
  assert.equal(parseStoreLocation("/search?view=cpp&family=../x#stores").family, "");
  assert.equal(storesOpen("/search?view=cpp"), true);
});

test("binary downloads are an allowlist", () => {
  const app = new URLSearchParams("app=demo");
  assert.equal(cppUpstream(["asset", "a".repeat(64)], app), `/api/v1/cpp/asset/${"a".repeat(64)}?app=demo`);
  const download = new URLSearchParams("app=demo&download=1");
  assert.match(cppUpstream(["asset", "ab".repeat(32)], download) || "", /download=1/);
  assert.equal(cppUpstream(["mascot", "reading.png"], app), "/api/v1/cpp/mascot/reading.png?app=demo");
  assert.equal(cppUpstream(["mascots.zip"], app), "/api/v1/cpp/mascots.zip?app=demo");
  assert.equal(cppUpstream(["asset", "../secret"], app), null);
  assert.equal(cppUpstream(["mascot", "reading.png"], new URLSearchParams("app=demo&path=/etc")), null);
  assert.equal(cppUpstream(["state"], app), null);
  assert.equal(cppUpstream(["mascot", "nope.png"], app), null);
});

test("cpp writes stay on their own routes and reject a path", async () => {
  const calls: { url: string; body: string }[] = [];
  const deps = {
    engineUrl: "http://engine.test", readToken: async () => "token",
    fetchEngine: (async (url: string, init: RequestInit) => { calls.push({ url, body: String(init.body) }); return Response.json({ ok: true, revision: 1 }); }) as typeof fetch,
  };
  const req = (body: unknown) => new Request("http://127.0.0.1:3450/api/act", {
    method: "POST", headers: { host: "127.0.0.1:3450", origin: "http://127.0.0.1:3450", "content-type": "application/json", "x-cc-ui": "1" }, body: JSON.stringify(body),
  });
  const review = await handleAct(req({ op: "cpp_review", id: "-", payload: { app: "demo", version_id: "v4-r1-4539b282dc", family: "main", status: "unreviewed", notes: "A design note", revision: 0 } }), deps);
  assert.equal(review.status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/cpp/review");
  assert.equal(JSON.parse(calls[0].body).path, undefined);
  const current = await handleAct(req({ op: "cpp_current", id: "-", payload: { app: "demo", family: "main", version_id: null, revision: 2 } }), deps);
  assert.equal(current.status, 200);
  assert.equal(JSON.parse(calls[1].body).version_id, null);
  assert.equal((await handleAct(req({ op: "cpp_refresh", id: "-", payload: { app: "demo" } }), deps)).status, 200);
  assert.equal(calls[2].url, "http://engine.test/api/cpp/refresh");
  assert.equal((await handleAct(req({ op: "cpp_refresh", id: "-", payload: { app: "demo", path: "/etc" } }), deps)).status, 200);
  assert.equal(JSON.parse(calls[3].body).path, undefined);
  assert.equal((await handleAct(req({ op: "cpp_review", id: "-", payload: { app: "demo", version_id: "../x", family: "main", status: "unreviewed", notes: "x", revision: 0 } }), deps)).status, 400);
  assert.equal(calls.length, 4);
});
