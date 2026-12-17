import assert from "node:assert/strict";
import { test } from "node:test";
import { madeOf, providerLine } from "../lib/agent.ts";
import { handleAct } from "../lib/act.ts";
import { changeWords, changed } from "../lib/runs.ts";
import { nodeStates, workerKind } from "../lib/stepmap.ts";
import type { RunEvent, RunSettings } from "../lib/types.ts";

const ev = (id: number, kind: string, data: unknown = null): RunEvent => ({ id, at: "2026-12-06T10:00:00Z", kind, step: "agent.code", text: "x", cost_usd: 0, data });

test("madeOf reads the newest done event with a PR link", () => {
  const events = [ev(1, "agent"), ev(2, "done", { pr_url: "https://github.com/o/r/pull/1", branch: "cc/a", files: ["a.ts", "b.ts"], cost_usd: 0.42 }), ev(3, "done", { pr_url: "https://github.com/o/r/pull/2", branch: "cc/b", files: 3, cost_usd: 1 })];
  const m = madeOf(events);
  assert.equal(m?.pr_url, "https://github.com/o/r/pull/2");
  assert.equal(m?.count, 3);
  assert.deepEqual(m?.files, []);
  assert.equal(madeOf(events.slice(0, 2))?.files.length, 2);
});

test("madeOf ignores events with no web PR link and tolerates odd data", () => {
  assert.equal(madeOf([]), null);
  assert.equal(madeOf([ev(1, "done", null), ev(2, "done", { pr_url: "javascript:alert(1)" }), ev(3, "agent", { pr_url: "https://x.y/z" })]), null);
  const m = madeOf([ev(1, "done", { pr_url: "https://a.b/c", files: "no", cost_usd: "free" })]);
  assert.deepEqual([m?.files, m?.count, m?.cost_usd, m?.branch], [[], 0, null, null]);
});

test("the agent step is named and typed, and a review gates the step map", () => {
  assert.equal(workerKind("agent.code", []), "Agent");
  assert.deepEqual(nodeStates([{ state: "done" }, { state: "paused" }], "review", "you"), ["done", "gate"]);
  assert.deepEqual(nodeStates([{ state: "paused" }], "look", "you"), ["gate"]);
});

test("the agent setting is a template setting that is worded and sent only when it changes", () => {
  const S: RunSettings = { show_me_first: true, ask_before: [], retries: 2, claude_max_usd: 3, models: {} };
  const on = { ...S, agent: true };
  assert.deepEqual(changed(S, S), {});
  assert.deepEqual(changed(S, on), { agent: true });
  assert.deepEqual(changed({ ...S, agent: false }, S), {});
  assert.match(changeWords(S, on)[0], /draft PR/);
  assert.match(changeWords(on, S)[0], /no longer/);
});

test("provider budget labels preserve the separate limits, including zero", () => {
  assert.equal(providerLine("Anthropic", { month_usd: 3.2, cap_usd: 50 }), "Anthropic $3.20 / $50");
  assert.equal(providerLine("OpenAI", { month_usd: 1, cap_usd: 0 }), "OpenAI $1 / $0");
  assert.equal(providerLine("Other", { month_usd: 0, cap_usd: null }), "Other $0");
});

const TOKEN = "tok";
function run(body: unknown, engine: (url: string) => Response = () => Response.json({ ok: true, mission_id: "m_abcdef0123" })) {
  const calls: { url: string; body: string }[] = [];
  const deps = { engineUrl: "http://e.test", readToken: async () => TOKEN, fetchEngine: (async (url: string, init: RequestInit) => { calls.push({ url, body: String(init.body) }); return engine(url); }) as typeof fetch };
  const req = new Request("http://127.0.0.1:3450/api/act", { method: "POST", headers: { host: "127.0.0.1:3450", origin: "http://127.0.0.1:3450", "content-type": "application/json", "x-cc-ui": "1" }, body: JSON.stringify(body) });
  return handleAct(req, deps).then((res) => ({ res, calls }));
}

test("agent_card posts to the card's agent route with an empty body and returns the new card", async () => {
  const { res, calls } = await run({ op: "agent_card", id: "m_0123456789", payload: { evil: 1 } });
  assert.equal(res.status, 200);
  assert.equal((await res.json()).mission_id, "m_abcdef0123");
  assert.deepEqual(calls.map((c) => [c.url, c.body]), [["http://e.test/api/missions/m_0123456789/agent", "{}"]]);
});

test("agent_card needs a card id and passes the engine's 409 reason on", async () => {
  assert.equal((await run({ op: "agent_card", id: "../x", payload: {} })).res.status, 400);
  assert.equal((await run({ op: "agent_card", id: "p_0123456789", payload: {} })).calls.length, 0);
  const { res } = await run({ op: "agent_card", id: "m_0123456789", payload: {} }, () => Response.json({ detail: "not paused on a handoff" }, { status: 409 }));
  assert.equal(res.status, 409);
  assert.equal((await res.json()).message, "not paused on a handoff");
});

test("template_save accepts the agent setting as a boolean only", async () => {
  const ok = await run({ op: "template_save", id: "product.fix", payload: { settings: { agent: true } } });
  assert.equal(ok.res.status, 200);
  assert.deepEqual(JSON.parse(ok.calls[0].body), { settings: { agent: true } });
  assert.equal((await run({ op: "template_save", id: "product.fix", payload: { settings: { agent: "yes" } } })).res.status, 400);
});

test("budget editor only sends a valid dollar amount to a provider budget route", async () => {
  const saved = await run({op:"provider_budget", id:"openai", payload:{cap_usd:12.34, app:"irrelevant", secret:"discard"}});
  assert.deepEqual(saved.calls.map(c=>[c.url,JSON.parse(c.body)]), [["http://e.test/api/pricing/openai/budget",{cap_usd:12.34}]]);
  assert.equal((await run({op:"provider_budget", id:"anthropic", payload:{cap_usd:0}})).res.status,200);
  for (const v of [-1,0.001,"",null,true]) assert.equal((await run({op:"provider_budget",id:"openai",payload:{cap_usd:v}})).calls.length,0);
  assert.equal((await run({op:"provider_budget",id:"../x",payload:{cap_usd:5}})).calls.length,0);
});
