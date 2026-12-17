import assert from "node:assert/strict";
import { test } from "node:test";
import { handleAct } from "../lib/act.ts";
import { lastLine, OPEN, readPublish } from "../lib/cpp-publish.ts";

const shot = (id: string) => ({ id, md5: "m", label: "Screen", size: "1290x2796" });
const raw = {
  plan: {
    fingerprint: "bf5f6f9244a6b693",
    pages: [{ page_id: "db4e", name: "CPP-MAIN · Main v04", family: "Main", design: { label: "V7", review: "unreviewed" }, store: { version: "3", state: "APPROVED" },
      action: "new version", sets: { APP_IPHONE_67: [shot("a"), shot("b")], APP_IPAD_PRO_3GEN_129: [shot("c")] } }, { name: "no id" }],
    skipped: [{ name: "default1.7.0", why: "The app's main product page" }],
    notes: ["CPP Studio marks these designs as concepts", 3],
  },
  last: { id: "m_1", status: "paused", waits_for: "handoff", handoff: "/data/handoffs/m_1.md", pages: [] },
};

test("the publish reader keeps whole pages only and counts each device's screenshots", () => {
  const v = readPublish(raw);
  assert.equal(v.pages.length, 1);
  assert.deepEqual(v.pages[0], { page_id: "db4e", name: "CPP-MAIN · Main v04", family: "Main", design: "V7", review: "unreviewed", action: "new version", storeVersion: "v3 approved", iphone: 2, ipad: 1 });
  assert.deepEqual(v.skipped, [{ name: "default1.7.0", why: "The app's main product page" }]);
  assert.equal(v.fingerprint, "bf5f6f9244a6b693");
  assert.equal(v.notes.length, 2);
  assert.equal(v.last?.handoff, "/data/handoffs/m_1.md");
});

test("a malformed answer reads as nothing to publish, never as a list", () => {
  const v = readPublish({ plan: { pages: "x", fingerprint: "../../etc" }, last: { status: "waiting" } });
  assert.deepEqual(v.pages, []);
  assert.equal(v.fingerprint, "");
  assert.equal(v.last, null);
  assert.deepEqual(readPublish(null).pages, []);
});

test("the last card's line says where it stands", () => {
  const base = { id: "m_1", waitsFor: null, handoff: null, updatedAt: "", pages: [] };
  assert.match(lastLine({ ...base, status: "waiting" }), /yes in the Queue/);
  assert.match(lastLine({ ...base, status: "paused", waitsFor: "handoff" }), /Needs a Claude session/);
  const done = { ...base, status: "done", pages: [{ name: "A", result: "ready, not submitted", detail: "" }, { name: "B", result: "not changed", detail: "" }] };
  assert.match(lastLine(done), /1 of 2 pages/);
  assert.ok(OPEN.has("paused") && !OPEN.has("done"));
});

test("publish posts only the app and the fingerprint the owner saw", async () => {
  const calls: { url: string; body: string }[] = [];
  const deps = {
    engineUrl: "http://engine.test", readToken: async () => "token",
    fetchEngine: (async (url: string, init: RequestInit) => { calls.push({ url, body: String(init.body) }); return Response.json({ ok: true, id: "m_1" }); }) as typeof fetch,
  };
  const req = (body: unknown) => new Request("http://127.0.0.1:3450/api/act", {
    method: "POST", headers: { host: "127.0.0.1:3450", origin: "http://127.0.0.1:3450", "content-type": "application/json", "x-cc-ui": "1" }, body: JSON.stringify(body),
  });
  const ok = await handleAct(req({ op: "cpp_publish", id: "-", payload: { app: "demo", fingerprint: "bf5f6f9244a6b693", pages: ["x"], submit: true } }), deps);
  assert.equal(ok.status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/cpp/publish");
  assert.deepEqual(JSON.parse(calls[0].body), { app: "demo", fingerprint: "bf5f6f9244a6b693" });
  assert.equal((await handleAct(req({ op: "cpp_publish", id: "-", payload: { app: "demo" } }), deps)).status, 400);
  assert.equal(calls.length, 1);
});
