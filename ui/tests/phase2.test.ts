import assert from "node:assert/strict";
import { test } from "node:test";
import { handleAct } from "../lib/act.ts";
import { staleness } from "../lib/stale.ts";
import { yourTurn, waitingWords, atMost } from "../lib/yourturn.ts";

const TOKEN = "secret-token-value-123";
type Call = { url: string; init: RequestInit };
function setup() {
  const calls: Call[] = [];
  const deps = {
    engineUrl: "http://engine.test",
    readToken: async () => TOKEN,
    fetchEngine: (async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return Response.json({ ok: true, stop: true, running: 0 });
    }) as typeof fetch,
  };
  return { calls, deps };
}
const req = (body: unknown, host = "127.0.0.1:3450") =>
  new Request("http://127.0.0.1:3450/api/act", {
    method: "POST",
    headers: { host, origin: `http://${host}`, "content-type": "application/json", "x-cc-ui": "1" },
    body: JSON.stringify(body),
  });

test("Stop everything and Start again go to the stop route, and the engine is told who pressed", async () => {
  const { calls, deps } = setup();
  assert.equal((await handleAct(req({ op: "stop_all", id: "-", payload: { on: true } }), deps)).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/settings/stop");
  assert.deepEqual(JSON.parse(String(calls[0].init.body)), { on: true });
  assert.equal((calls[0].init.headers as Record<string, string>)["X-CC-Actor"], "owner-ui");
  assert.equal((await handleAct(req({ op: "stop_all", id: "-", payload: { on: "yes" } }), deps)).status, 400);
});

test("a request with a foreign Host header is refused before anything is sent", async () => {
  const { calls, deps } = setup();
  const res = await handleAct(req({ op: "stop_all", id: "-", payload: { on: true } }, "attacker.example:3450"), deps);
  assert.equal(res.status, 403);
  assert.equal(calls.length, 0);
});

test("a stale screen turns amber after 10 seconds without an answer, and says since when", () => {
  const t = Date.UTC(2026, 11, 7, 6, 30, 0);
  assert.equal(staleness(null, t).stale, false);
  assert.equal(staleness(t - 9_000, t).stale, false);
  const s = staleness(t - 11_000, t);
  assert.equal(s.stale, true);
  assert.match(s.since ?? "", /^\d\d:\d\d$/);
});

test("the badge and Today read the same list", () => {
  const list = { count: 2, ids: ["a", "b"], items: [], timezone: "UTC", window: "now", source: "queue" };
  assert.equal(yourTurn({ queue: { waiting: [], running: [], paused: [], results: [], your_turn: list } })?.count, 2);
  assert.equal(yourTurn({ today: { your_turn: list } as never })?.ids.join(), "a,b");
  assert.equal(yourTurn({}), undefined);
  assert.equal(waitingWords(0), "today");
  assert.equal(waitingWords(3), "waiting 3 days");
  assert.equal(atMost(0), "no spend");
  assert.equal(atMost(1.5), "at most $1.50");
});
