import assert from "node:assert/strict";
import { test } from "node:test";
import { handleAct } from "../lib/act.ts";

const TOKEN = "secret-token-value-123";
const SIG = "a".repeat(64);
const ID = "m_0123456789";

type Call = { url: string; init: RequestInit };

function setup(engine: (call: Call) => Response | Promise<Response> = () => Response.json({ ok: true, status: "approved" })) {
  const calls: Call[] = [];
  const deps = {
    engineUrl: "http://engine.test",
    readToken: async () => TOKEN,
    fetchEngine: (async (url: string, init: RequestInit) => {
      calls.push({ url, init });
      return engine({ url, init });
    }) as typeof fetch,
  };
  return { calls, deps };
}

function req(body: unknown, headers: Record<string, string> = {}, method = "POST") {
  return new Request("http://127.0.0.1:3450/api/act", {
    method,
    headers: { host: "127.0.0.1:3450", origin: "http://127.0.0.1:3450", "content-type": "application/json", "x-cc-ui": "1", ...headers },
    body: method === "POST" ? (typeof body === "string" ? body : JSON.stringify(body)) : undefined,
  });
}

const decide = (payload: object = { action: "yes", sig: SIG }) => ({ op: "decide", id: ID, payload });

test("retrying a finding sends the reviewed attempt and new evidence", async () => {
  const { calls, deps } = setup();
  const payload = {app:"demo", job_id:"j_0123456789ab", recorded_at:"2026-12-07T02:38:39Z", evidence:"New fixture in the worktree"};
  const retry = (p:object) => handleAct(req({op:"retry_finding", id:ID, payload:p}), deps);
  assert.equal((await retry({...payload, evidence:" "})).status, 400);
  assert.equal((await retry(payload)).status, 200);
  assert.equal(calls.length, 1);
  assert.ok(calls[0].url.endsWith(`/api/missions/${ID}/retry-finding`));
  assert.deepEqual(JSON.parse(String(calls[0].init.body)), payload);
});

test("a good decide goes to exactly the engine route, with the token header, and the reply is plain JSON", async () => {
  const { calls, deps } = setup();
  const res = await handleAct(req(decide()), deps);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true, status: "approved" });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, `http://engine.test/api/missions/${ID}/decide`);
  const headers = calls[0].init.headers as Record<string, string>;
  assert.equal(headers["X-CC-Token"], TOKEN);
  assert.equal(calls[0].init.credentials, "omit");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { action: "yes", sig: SIG });
});

test("only the five routes are reachable", async () => {
  const want: Record<string, string> = { decide: "decide", tweak: "tweak", resume: "resume", stop: "stop", promote: "promote" };
  for (const [op, tail] of Object.entries(want)) {
    const { calls, deps } = setup();
    const payload = op === "decide" ? { action: "later", sig: SIG } : op === "tweak" ? { days: 2 } : {};
    assert.equal((await handleAct(req({ op, id: ID, payload }), deps)).status, 200, op);
    assert.ok(calls[0].url.endsWith(`/${tail}`), calls[0].url);
    assert.ok(calls[0].url.includes(op === "promote" ? "/api/ideas/" : "/api/missions/"));
  }
  for (const op of ["settings", "stop_all", "__proto__", "constructor", "../x", "", 5]) {
    const { calls, deps } = setup();
    assert.equal((await handleAct(req({ op, id: ID, payload: {} }), deps)).status, 400, String(op));
    assert.equal(calls.length, 0);
  }
});

test("bad ids are refused before anything is sent", async () => {
  for (const id of ["m_01234567890", "m_012345678", "M_0123456789", "m_012345678g", "../settings/stop", "m_0123456789/../x", "m_0123456789?x=1", "", null, 7]) {
    const { calls, deps } = setup();
    const res = await handleAct(req({ op: "resume", id, payload: {} }), deps);
    assert.equal(res.status, 400, String(id));
    assert.equal(calls.length, 0);
  }
});

test("other hosts, origins, missing or wrong headers and methods get a plain 403 and nothing is sent", async () => {
  const cases: [string, Request][] = [
    ["wrong host", req(decide(), { host: "evil.example" })],
    ["host with other port", req(decide(), { host: "127.0.0.1:3440" })],
    ["no origin", req(decide(), { origin: "" })],
    ["other origin", req(decide(), { origin: "http://evil.example" })],
    ["origin for the other allowed host", req(decide(), { origin: "http://localhost:3450" })],
    ["cross-site fetch", req(decide(), { "sec-fetch-site": "cross-site" })],
    ["no custom header", req(decide(), { "x-cc-ui": "" })],
    ["wrong custom header", req(decide(), { "x-cc-ui": "0" })],
    ["form content type", req(decide(), { "content-type": "application/x-www-form-urlencoded" })],
    ["text content type", req(decide(), { "content-type": "text/plain" })],
  ];
  for (const [name, r] of cases) {
    const { calls, deps } = setup();
    const res = await handleAct(r, deps);
    assert.equal(res.status, 403, name);
    assert.equal(await res.text(), "Forbidden", name);
    assert.equal(calls.length, 0, name);
  }
  const { deps } = setup();
  assert.equal((await handleAct(req(null, {}, "GET"), deps)).status, 405);
  const ok = await handleAct(req(decide(), { host: "localhost:3450", origin: "http://localhost:3450", "sec-fetch-site": "same-origin" }), deps);
  assert.equal(ok.status, 200);
});

test("a no needs a reason; tweak and stop bodies keep only known fields", async () => {
  let s = setup();
  assert.equal((await handleAct(req(decide({ action: "no", sig: SIG })), s.deps)).status, 400);
  assert.equal((await handleAct(req(decide({ action: "no", sig: SIG, reason: "   " })), s.deps)).status, 400);
  assert.equal((await handleAct(req(decide({ action: "maybe", sig: SIG })), s.deps)).status, 400);
  assert.equal((await handleAct(req(decide({ action: "yes", sig: "short" })), s.deps)).status, 400);
  assert.equal(s.calls.length, 0);
  assert.equal((await handleAct(req(decide({ action: "no", sig: SIG, reason: " too costly " })), s.deps)).status, 200);
  assert.deepEqual(JSON.parse(s.calls[0].init.body as string), { action: "no", sig: SIG, reason: "too costly" });
  s = setup();
  assert.equal((await handleAct(req(decide({ action: "back", sig: SIG })), s.deps)).status, 200);
  assert.deepEqual(JSON.parse(s.calls[0].init.body as string), { action: "back", sig: SIG });

  s = setup();
  await handleAct(req({ op: "tweak", id: ID, payload: { days: 3, per_day: 2, status: "approved", card_sig: "x", buy_max: [1.5] } }), s.deps);
  assert.deepEqual(JSON.parse(s.calls[0].init.body as string), { days: 3, per_day: 2, buy_max: [1.5] });
  s = setup();
  assert.equal((await handleAct(req({ op: "tweak", id: ID, payload: { days: 99 } }), s.deps)).status, 400);
  assert.equal((await handleAct(req({ op: "tweak", id: ID, payload: { buy_max: ["x"] } }), s.deps)).status, 400);
  assert.equal((await handleAct(req({ op: "tweak", id: ID, payload: { status: "approved" } }), s.deps)).status, 400);
  assert.equal(s.calls.length, 0);
});

test("engine errors become plain sentences, a stale card is a 409, and the token never reaches the browser", async () => {
  let s = setup(() => Response.json({ detail: "card changed since it was shown; review it again" }, { status: 409 }));
  let res = await handleAct(req(decide()), s.deps);
  assert.equal(res.status, 409);
  assert.deepEqual(await res.json(), { ok: false, message: "card changed since it was shown; review it again" });

  s = setup(() => Response.json({ detail: `oops ${TOKEN} leaked` }, { status: 409 }));
  res = await handleAct(req(decide()), s.deps);
  assert.ok(!(await res.text()).includes(TOKEN));

  s = setup(() => Response.json({ detail: "bad token" }, { status: 403 }));
  res = await handleAct(req(decide()), s.deps);
  const forbidden = await res.text();
  assert.ok(!forbidden.includes(TOKEN) && !forbidden.includes("bad token"));
  assert.equal(res.status, 502);

  s = setup(() => new Response("<html>boom</html>", { status: 500 }));
  res = await handleAct(req(decide()), s.deps);
  assert.equal(res.status, 502);
  assert.equal((await res.json()).message, "The engine could not do that.");

  s = setup(() => { throw new Error(`connect failed with ${TOKEN}`); });
  res = await handleAct(req(decide()), s.deps);
  assert.equal(res.status, 502);
  assert.ok(!(await res.text()).includes(TOKEN));

  s = setup(() => Response.json({ ok: true, status: "approved", echo: "fine" }));
  res = await handleAct(req(decide()), s.deps);
  assert.ok(!JSON.stringify([...res.headers]).includes(TOKEN));
});

test("a missing token file is a plain error and nothing is sent", async () => {
  const s = setup();
  s.deps.readToken = async () => { throw new Error("ENOENT /secret/path"); };
  const res = await handleAct(req(decide()), s.deps);
  assert.equal(res.status, 500);
  assert.ok(!(await res.text()).includes("/secret"));
  assert.equal(s.calls.length, 0);
});

const PART_A = "part_0123456789";
const PART_B = "part_abcdef0123";
const mix = (payload: object = {}) => ({
  op: "mix",
  payload: { app: "demo", book: "014-autobiography-of-benjamin-franklin", chapter: 1, openings: [PART_A, PART_B], endings: [PART_B], format: "text_hook", ...payload },
});

test("a good mix goes to the engine's mix route with the token, needs no card id, and sends only the checked fields", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, status: "waiting", id: ID }));
  const res = await handleAct(req({ ...mix({ extra: "dropped", channels: ["instagram", "tiktok"] }), id: "ignored" }), deps);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true, status: "waiting", id: ID });
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://engine.test/api/mix");
  assert.equal((calls[0].init.headers as Record<string, string>)["X-CC-Token"], TOKEN);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), {
    app: "demo", book: "014-autobiography-of-benjamin-franklin", chapter: 1, openings: [PART_A, PART_B], endings: [PART_B], format: "text_hook", channels: ["instagram", "tiktok"],
  });
  const plain = setup();
  await handleAct(req(mix()), plain.deps);
  assert.ok(!("channels" in JSON.parse(plain.calls[0].init.body as string)));
});

test("a mix with a bad book, chapter, part, count, format or channel is refused before the engine is called", async () => {
  const six = (n: number) => Array.from({ length: n }, (_, i) => `part_${i.toString(16).padStart(10, "0")}`);
  const bad: Record<string, object> = {
    app: { app: "Demo!" }, book: { book: "../etc" }, "book without digits": { book: "franklin" }, chapter0: { chapter: 0 }, chapter100: { chapter: 100 }, "chapter text": { chapter: "1" },
    "chapter fraction": { chapter: 1.5 }, "no openings": { openings: [] }, "7 openings": { openings: six(7) }, "opening not an id": { openings: ["part_xyz"] }, "opening upper case": { openings: ["part_ABCDEF0123"] },
    "duplicate ending": { endings: [PART_A, PART_A] }, "endings text": { endings: PART_A }, clip: { format: "clip" }, motion: { format: "motion" }, "format number": { format: 5 },
    "channel path": { channels: ["a/b"] }, "no channels": { channels: [] }, "7 channels": { channels: ["a", "b", "c", "d", "e", "f", "g"] },
  };
  for (const [name, payload] of Object.entries(bad)) {
    const { calls, deps } = setup();
    const res = await handleAct(req(mix(payload)), deps);
    assert.equal(res.status, 400, name);
    assert.equal(calls.length, 0, name);
  }
  const { calls, deps } = setup();
  assert.equal((await handleAct(req({ op: "mix" }), deps)).status, 400);
  assert.equal((await handleAct(req({ op: "mix", payload: { ...mix().payload, openings: six(6), endings: six(6) } }), deps)).status, 200);
  assert.equal(calls.length, 1);
});

test("a mix is held to the same host, origin, header and size rules as every other action", async () => {
  const { calls, deps } = setup();
  assert.equal((await handleAct(req(mix(), { host: "evil.example" }), deps)).status, 403);
  assert.equal((await handleAct(req(mix(), { origin: "http://evil.example" }), deps)).status, 403);
  assert.equal((await handleAct(req(mix(), { "x-cc-ui": "0" }), deps)).status, 403);
  assert.equal((await handleAct(req(mix(), { "content-type": "text/plain" }), deps)).status, 403);
  assert.equal((await handleAct(req("x".repeat(5000)), deps)).status, 413);
  assert.equal(calls.length, 0);
});

test("the engine's reason for holding a mix back reaches the screen, with the token scrubbed", async () => {
  const { deps } = setup(() => Response.json({ detail: `No free slot, so no card was made: x ${TOKEN}` }, { status: 409 }));
  const res = await handleAct(req(mix()), deps);
  assert.equal(res.status, 409);
  const body = (await res.json()) as { ok: boolean; message: string };
  assert.equal(body.ok, false);
  assert.ok(body.message.startsWith("No free slot") && !body.message.includes(TOKEN));
});

const quickFix = (payload: object = {}) => ({ op: "quick_fix", payload: { app: "demo", signal_id: "sig_err_0_bad-state", ...payload } });

test("a good quick fix goes to the engine's product route with the token, needs no card id, and sends only the checked fields", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, id: ID, title: "t" }));
  const res = await handleAct(req({ ...quickFix({ extra: "dropped", title: "no" }), id: "ignored" }), deps);
  assert.equal(res.status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/product/quick-fix");
  assert.equal((calls[0].init.headers as Record<string, string>)["X-CC-Token"], TOKEN);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", signal_id: "sig_err_0_bad-state" });
});

test("a quick fix with a bad app or problem id is refused before the engine is called", async () => {
  const { calls, deps } = setup();
  for (const payload of [{ app: "Bad App" }, { app: 1 }, { signal_id: "m_0123456789" }, { signal_id: "sig_" }, { signal_id: "sig_a b" }, { signal_id: "sig_../x" }, { signal_id: `sig_${"a".repeat(121)}` }, { signal_id: null }]) {
    assert.equal((await handleAct(req(quickFix(payload)), deps)).status, 400, JSON.stringify(payload));
  }
  assert.equal((await handleAct(req({ op: "quick_fix" }), deps)).status, 400);
  assert.equal(calls.length, 0);
  assert.equal((await handleAct(req({ ...quickFix(), op: "quick_fix" }, { "x-cc-ui": "0" }), deps)).status, 403);
});

test("when the engine answers 200 but made no card, the reason reaches the screen as a refusal", async () => {
  const { deps } = setup(() => Response.json({ ok: false, reason: `Give the fix a title. ${TOKEN}`, id: null }));
  const res = await handleAct(req(quickFix()), deps);
  assert.equal(res.status, 409);
  const body = (await res.json()) as { ok: boolean; message: string };
  assert.equal(body.ok, false);
  assert.ok(body.message.startsWith("Give the fix a title") && !body.message.includes(TOKEN));
});

const PATTERN_ID = "mp_81c0d2e4aa";

test("market_run goes to the run route with only the app, needs no id, and a bad app is refused", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, state: "running" }));
  const res = await handleAct(req({ op: "market_run", id: "ignored", payload: { app: "demo", extra: "dropped" } }), deps);
  assert.equal(res.status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/market/run");
  assert.equal((calls[0].init.headers as Record<string, string>)["X-CC-Token"], TOKEN);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo" });
  for (const payload of [{}, { app: "Bad App" }, { app: 3 }]) assert.equal((await handleAct(req({ op: "market_run", payload }), deps)).status, 400);
  assert.equal(calls.length, 1);
});

test("market_decide goes to the pattern's decide route with the checked app and action only", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, status: "approved" }));
  for (const action of ["approve", "hold", "reject", "reset"]) {
    const res = await handleAct(req({ op: "market_decide", id: PATTERN_ID, payload: { app: "demo", action, extra: 1 } }), deps);
    assert.equal(res.status, 200, action);
    assert.deepEqual(JSON.parse(calls[calls.length - 1].init.body as string), { app: "demo", action });
  }
  assert.equal(calls[0].url, `http://engine.test/api/market/patterns/${PATTERN_ID}/decide`);
  const before = calls.length;
  for (const payload of [{ app: "demo", action: "yes" }, { app: "demo" }, { action: "approve" }, { app: "Bad App", action: "approve" }, { app: "demo", action: ["approve"] }]) {
    assert.equal((await handleAct(req({ op: "market_decide", id: PATTERN_ID, payload }), deps)).status, 400, JSON.stringify(payload));
  }
  assert.equal(calls.length, before);
});

test("market_decide and market_write accept only a pattern id, never a card id or a path", async () => {
  const { calls, deps } = setup();
  for (const op of ["market_decide", "market_write"]) {
    const payload = op === "market_decide" ? { app: "demo", action: "hold" } : { app: "demo", book: "014" };
    for (const id of [ID, "mp_81c0d2e4a", "mp_81c0d2e4aaa", "MP_81c0d2e4aa", "mp_81c0d2e4ag", `${PATTERN_ID}/../x`, `${PATTERN_ID}?a=1`, "", null, 5]) {
      assert.equal((await handleAct(req({ op, id, payload }), deps)).status, 400, `${op} ${String(id)}`);
    }
  }
  assert.equal(calls.length, 0);
  assert.equal((await handleAct(req({ op: "resume", id: PATTERN_ID, payload: {} }), deps)).status, 400, "a pattern id is not a card id");
});

test("market_write goes to the pattern's write route with the app and a three-digit book, and the answer comes back", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, openings: [{ id: "part_0a1b2c3d4e", text: "x" }], usd: 0.01 }));
  const res = await handleAct(req({ op: "market_write", id: PATTERN_ID, payload: { app: "demo", book: "014", extra: "dropped" } }), deps);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true, openings: [{ id: "part_0a1b2c3d4e", text: "x" }], usd: 0.01 });
  assert.equal(calls[0].url, `http://engine.test/api/market/patterns/${PATTERN_ID}/write`);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", book: "014" });
  for (const book of ["14", "0140", "014-franklin", "abc", "", null, 14]) {
    assert.equal((await handleAct(req({ op: "market_write", id: PATTERN_ID, payload: { app: "demo", book } }), deps)).status, 400, String(book));
  }
  assert.equal(calls.length, 1);
});

test("numbers_refresh goes to the refresh route with only the app, needs no id, and a bad app is refused", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, state: "running" }));
  const res = await handleAct(req({ op: "numbers_refresh", id: "ignored", payload: { app: "demo", extra: "dropped" } }), deps);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { ok: true, state: "running" });
  assert.equal(calls[0].url, "http://engine.test/api/numbers/refresh");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo" });
  for (const payload of [{}, { app: "Bad App" }, { app: 3 }]) assert.equal((await handleAct(req({ op: "numbers_refresh", payload }), deps)).status, 400);
  assert.equal(calls.length, 1);
});

test("market_card goes to the pattern's card route with only the app (a stray book is dropped), and the answer comes back", async () => {
  const answer = { ok: true, id: ID, title: "t", videos: 7, openings: ["x"], usd: 0.02, critic: { score: 6, pass_mark: 7 } };
  const { calls, deps } = setup(() => Response.json(answer));
  const res = await handleAct(req({ op: "market_card", id: PATTERN_ID, payload: { app: "demo", book: "014", extra: "dropped" } }), deps);
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), answer);
  assert.equal(calls[0].url, `http://engine.test/api/market/patterns/${PATTERN_ID}/card`);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo" });
  for (const id of [ID, "mp_81c0d2e4a", `${PATTERN_ID}/../x`, "", null]) {
    assert.equal((await handleAct(req({ op: "market_card", id, payload: { app: "demo" } }), deps)).status, 400, String(id));
  }
  for (const app of ["Bad App", "", null, 3]) {
    assert.equal((await handleAct(req({ op: "market_card", id: PATTERN_ID, payload: { app } }), deps)).status, 400, String(app));
  }
  assert.equal(calls.length, 1);
});

test("a market answer of ok false reaches the screen as a refusal in the engine's words", async () => {
  const { deps } = setup(() => Response.json({ ok: false, reason: "A run is already going." }));
  const res = await handleAct(req({ op: "market_run", payload: { app: "demo" } }), deps);
  assert.equal(res.status, 409);
  assert.deepEqual(await res.json(), { ok: false, message: "A run is already going." });
});

const studio = (payload: object = {}) => ({
  op: "studio_propose",
  payload: { app: "demo", channels: ["instagram", "tiktok"], engine: "hybrid_local", archetype: "auto", count: 2, focus: " one book a day ", confirm: false, ...payload },
});

test("studio_propose goes to the studio route with the checked fields only, needs no id, and the quote comes back", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, confirm: false, worst_case_usd: 0.05, cards: [], reason: "costs at most $0.05" }));
  const res = await handleAct(req({ ...studio({ extra: "dropped" }), id: "ignored" }), deps);
  assert.equal(res.status, 200);
  assert.equal((await res.json()).worst_case_usd, 0.05);
  assert.equal(calls[0].url, "http://engine.test/api/studio/propose");
  assert.equal((calls[0].init.headers as Record<string, string>)["X-CC-Token"], TOKEN);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", channels: ["instagram", "tiktok"], engine: "hybrid_local", archetype: "auto", count: 2, focus: "one book a day", confirm: false });
  await handleAct(req(studio({ focus: undefined, confirm: true })), deps);
  assert.deepEqual(JSON.parse(calls[1].init.body as string).focus, "");
  assert.equal(JSON.parse(calls[1].init.body as string).confirm, true);
});

test("studio_propose refuses bad engine, style, count, channels, focus or confirm before the engine is called", async () => {
  const { calls, deps } = setup();
  const bad: object[] = [
    { app: "Bad App" }, { engine: "Hybrid" }, { engine: "a".repeat(41) }, { engine: "" }, { archetype: "../x" }, { archetype: null },
    { count: 0 }, { count: 7 }, { count: 1.5 }, { count: "2" }, { channels: [] }, { channels: ["instagram", "instagram"] }, { channels: "instagram" },
    { channels: ["Bad Channel"] }, { channels: ["a", "b", "c", "d", "e", "f", "g"] }, { focus: "x".repeat(201) }, { focus: 5 }, { confirm: "true" }, { confirm: undefined },
  ];
  for (const payload of bad) assert.equal((await handleAct(req(studio(payload)), deps)).status, 400, JSON.stringify(payload));
  assert.equal((await handleAct(req({ op: "studio_propose" }), deps)).status, 400);
  assert.equal(calls.length, 0);
  assert.equal((await handleAct(req(studio({ count: 6, focus: "x".repeat(200) })), deps)).status, 200);
  assert.equal((await handleAct(req(studio(), { "x-cc-ui": "0" }), deps)).status, 403);
});

test("a studio answer of ok false reaches the screen in the engine's words", async () => {
  const { deps } = setup(() => Response.json({ ok: false, confirm: false, cards: [], reason: "Needs HEYGEN_API_KEY first." }));
  const res = await handleAct(req(studio()), deps);
  assert.equal(res.status, 409);
  assert.deepEqual(await res.json(), { ok: false, message: "Needs HEYGEN_API_KEY first." });
});

const RULE_ID = "rule_0a1b2c3d4e";
const QUESTION_ID = "q_3f9a1c2b7d";
const ok = (extra: object = {}) => setup(() => Response.json({ ok: true, ...extra }));

test("editing_comment goes to the comment route with one reel id, a second and the trimmed text, and the rule comes back", async () => {
  const { calls, deps } = ok({ rule: { id: RULE_ID, text: "Keep the music down." }, usd: 0.001 });
  const res = await handleAct(req({ op: "editing_comment", id: "ignored", payload: { app: "demo", asset_id: "a_0a1b2c", at_s: 7.4, text: "  music too loud ", extra: 1 } }), deps);
  assert.equal(res.status, 200);
  assert.equal((await res.json()).usd, 0.001);
  assert.equal(calls[0].url, "http://engine.test/api/editing/comment");
  assert.equal((calls[0].init.headers as Record<string, string>)["X-CC-Token"], TOKEN);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", asset_id: "a_0a1b2c", at_s: 7.4, text: "music too loud" });
  await handleAct(req({ op: "editing_comment", payload: { app: "demo", post_id: "s1205-s1r-09:instagram", at_s: 0, text: "abc" } }), deps);
  assert.deepEqual(JSON.parse(calls[1].init.body as string), { app: "demo", post_id: "s1205-s1r-09:instagram", at_s: 0, text: "abc" });
});

test("editing_comment refuses a missing or double reel id, a bad id, second or text before the engine is called", async () => {
  const { calls, deps } = ok();
  const good = { app: "demo", asset_id: "a_0a1b2c", at_s: 7, text: "too loud" };
  const bad: object[] = [
    { asset_id: undefined }, { post_id: "x" }, { asset_id: "b_12345" }, { asset_id: "a_" }, { asset_id: "a_" + "x".repeat(81) }, { asset_id: "a_bad id" }, { asset_id: "a_x/y" }, { asset_id: 5 },
    { asset_id: undefined, post_id: "bad id" }, { asset_id: undefined, post_id: "a".repeat(81) }, { asset_id: undefined, post_id: "" }, { asset_id: undefined, post_id: "a/b" },
    { at_s: -1 }, { at_s: 3601 }, { at_s: "7" }, { at_s: NaN }, { at_s: null }, { text: "ab" }, { text: "  ab  " }, { text: "x".repeat(301) }, { text: 5 }, { app: "Bad App" },
  ];
  for (const p of bad) assert.equal((await handleAct(req({ op: "editing_comment", payload: { ...good, ...p } }), deps)).status, 400, JSON.stringify(p));
  assert.equal(calls.length, 0);
  for (const p of [{ at_s: 3600 }, { at_s: 0 }, { text: "x".repeat(300) }, { asset_id: undefined, post_id: "a".repeat(80) }, { asset_id: "a_s1205-s1r-09" }, { asset_id: "a_" + "x".repeat(80) }]) {
    assert.equal((await handleAct(req({ op: "editing_comment", payload: { ...good, ...p } }), deps)).status, 200, JSON.stringify(p));
  }
});

test("editing_rule goes to the rule's route with either the switch or the new words, never both, and only a rule id is accepted", async () => {
  const { calls, deps } = ok({ rule: { id: RULE_ID } });
  assert.equal((await handleAct(req({ op: "editing_rule", id: RULE_ID, payload: { app: "demo", active: false, extra: 1 } }), deps)).status, 200);
  assert.equal(calls[0].url, `http://engine.test/api/editing/rules/${RULE_ID}`);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", active: false });
  assert.equal((await handleAct(req({ op: "editing_rule", id: RULE_ID, payload: { app: "demo", text: "  Keep the music down. " } }), deps)).status, 200);
  assert.deepEqual(JSON.parse(calls[1].init.body as string), { app: "demo", text: "Keep the music down." });
  const bad: [string | null, object][] = [
    [RULE_ID, { app: "demo" }], [RULE_ID, { app: "demo", active: true, text: "Keep it down." }], [RULE_ID, { app: "demo", active: "yes" }], [RULE_ID, { app: "demo", text: "ab" }],
    [RULE_ID, { app: "demo", text: "x".repeat(301) }], [RULE_ID, { app: "Bad App", active: true }],
    ["rule_0a1b2c3d4", { app: "demo", active: true }], ["rule_0a1b2c3d4ef", { app: "demo", active: true }], ["RULE_0a1b2c3d4e", { app: "demo", active: true }], ["rule_0a1b2c3d4g", { app: "demo", active: true }],
    [`${RULE_ID}/../x`, { app: "demo", active: true }], [ID, { app: "demo", active: true }], ["", { app: "demo", active: true }], [null, { app: "demo", active: true }],
  ];
  for (const [id, payload] of bad) assert.equal((await handleAct(req({ op: "editing_rule", id, payload }), deps)).status, 400, `${String(id)} ${JSON.stringify(payload)}`);
  assert.equal(calls.length, 2);
});

test("editing_gap sends only the app, hook type and format, and refuses anything that is not plain lower-case words", async () => {
  const { calls, deps } = ok({ id: "m_0123456789", title: "Promise, list" });
  const res = await handleAct(req({ op: "editing_gap", id: "ignored", payload: { app: "demo", hook_type: "promise", format: "text hook", extra: 1 } }), deps);
  assert.equal(res.status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/editing/gap");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", hook_type: "promise", format: "text hook" });
  for (const p of [{ hook_type: "Promise" }, { hook_type: "" }, { hook_type: "a".repeat(31) }, { format: "list!" }, { format: "../x" }, { format: 5 }, { hook_type: undefined }, { app: "Bad App" }]) {
    assert.equal((await handleAct(req({ op: "editing_gap", payload: { app: "demo", hook_type: "promise", format: "list", ...p } }), deps)).status, 400, JSON.stringify(p));
  }
  assert.equal(calls.length, 1);
});

test("search_run and search_propose go to their routes with only the app, need no id, and a bad app is refused", async () => {
  const { calls, deps } = ok({ state: "running" });
  for (const [op, path] of [["search_run", "/api/search/run"], ["search_propose", "/api/search/propose"]]) {
    assert.equal((await handleAct(req({ op, id: "ignored", payload: { app: "demo", extra: "dropped" } }), deps)).status, 200, op);
    assert.equal(calls[calls.length - 1].url, `http://engine.test${path}`);
    assert.deepEqual(JSON.parse(calls[calls.length - 1].init.body as string), { app: "demo" });
    for (const payload of [{}, { app: "Bad App" }, { app: 3 }]) assert.equal((await handleAct(req({ op, payload }), deps)).status, 400, op);
  }
  assert.equal(calls.length, 2);
});

test("search_card goes to the question's route with a kind of page, refresh or compare, and only a question id is accepted", async () => {
  const { calls, deps } = ok({ id: "m_0123456789", title: "A page" });
  for (const kind of ["page", "refresh", "compare"]) {
    assert.equal((await handleAct(req({ op: "search_card", id: QUESTION_ID, payload: { app: "demo", kind, extra: 1 } }), deps)).status, 200, kind);
    assert.equal(calls[calls.length - 1].url, `http://engine.test/api/search/questions/${QUESTION_ID}/card`);
    assert.deepEqual(JSON.parse(calls[calls.length - 1].init.body as string), { app: "demo", kind });
  }
  for (const payload of [{ app: "demo" }, { app: "demo", kind: "delete" }, { app: "demo", kind: "Page" }, { app: "Bad App", kind: "page" }, { app: "demo", kind: 1 }]) {
    assert.equal((await handleAct(req({ op: "search_card", id: QUESTION_ID, payload }), deps)).status, 400, JSON.stringify(payload));
  }
  for (const id of ["q_3f9a1c2b7", "q_3f9a1c2b7dd", "Q_3f9a1c2b7d", "q_3f9a1c2b7g", `${QUESTION_ID}/../x`, `${QUESTION_ID}?a=1`, ID, RULE_ID, "", null]) {
    assert.equal((await handleAct(req({ op: "search_card", id, payload: { app: "demo", kind: "page" } }), deps)).status, 400, String(id));
  }
  assert.equal(calls.length, 3);
});

test("search_mention goes to the mentions route with the site name, and a bad name is refused", async () => {
  const { calls, deps } = ok({ ok: true, id: "m_0123456789" });
  assert.equal((await handleAct(req({ op: "search_mention", payload: { app: "demo", domain: "reddit.com", extra: 1 } }), deps)).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/search/mentions");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", domain: "reddit.com" });
  for (const domain of ["Reddit.com", "https://reddit.com", "../x", "a..b.com", ""]) {
    assert.equal((await handleAct(req({ op: "search_mention", payload: { app: "demo", domain } }), deps)).status, 400, domain);
  }
  assert.equal(calls.length, 1);
});

test("the new routes keep the host, origin and header rules, and the engine's reason reaches the screen", async () => {
  const { calls, deps } = ok();
  const run = { op: "search_run", payload: { app: "demo" } };
  assert.equal((await handleAct(req(run, { origin: "http://evil.example" }), deps)).status, 403);
  assert.equal((await handleAct(req(run, { "x-cc-ui": "0" }), deps)).status, 403);
  assert.equal((await handleAct(req(run, {}, "GET"), deps)).status, 405);
  assert.equal(calls.length, 0);
  const held = setup(() => Response.json({ ok: false, reason: "A run is already going." }));
  const res = await handleAct(req(run), held.deps);
  assert.equal(res.status, 409);
  assert.deepEqual(await res.json(), { ok: false, message: "A run is already going." });
  const gap = setup(() => Response.json({ ok: false, reason: `The lane is full. ${TOKEN}` }));
  assert.deepEqual(await (await handleAct(req({ op: "editing_gap", payload: { app: "demo", hook_type: "promise", format: "list" } }), gap.deps)).json(), { ok: false, message: "The lane is full. " });
});

test("schedule_set goes to the job's route with the switch, a checked frequency or a reset, and keeps only known fields", async () => {
  const { calls, deps } = ok({ job: { id: "brain.morning" } });
  const send = (payload: object, id = "brain.morning") => handleAct(req({ op: "schedule_set", id, payload }), deps);
  assert.equal((await send({ app: "demo", enabled: false, extra: 1 })).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/schedules/brain.morning");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", enabled: false });
  const every: [object, object][] = [
    [{ kind: "hours", hours: 168, x: 1 }, { kind: "hours", hours: 168 }],
    [{ kind: "daily", hour: 0 }, { kind: "daily", hour: 0 }],
    [{ kind: "weekly", day: "sun", hour: 23 }, { kind: "weekly", day: "sun", hour: 23 }],
    [{ kind: "monthly", day_of_month: 28, hour: 7 }, { kind: "monthly", day_of_month: 28, hour: 7 }],
  ];
  for (const [given, kept] of every) {
    assert.equal((await send({ app: "demo", enabled: true, every: given })).status, 200, JSON.stringify(given));
    assert.deepEqual(JSON.parse(calls[calls.length - 1].init.body as string), { app: "demo", enabled: true, every: kept });
  }
  assert.equal((await send({ app: "demo", reset: true })).status, 200);
  assert.deepEqual(JSON.parse(calls[calls.length - 1].init.body as string), { app: "demo", reset: true });
  assert.equal((await send({ app: "demo", enabled: true }, "search.run")).status, 200);
  assert.equal(calls[calls.length - 1].url, "http://engine.test/api/schedules/search.run");
});

test("schedule_set refuses empty, mixed or out-of-bounds changes and any id that is not a job id", async () => {
  const { calls, deps } = ok();
  const bad: object[] = [
    {}, { app: "Bad App", enabled: true }, { app: "demo" }, { app: "demo", enabled: "yes" }, { app: "demo", reset: false }, { app: "demo", reset: true, enabled: true },
    { app: "demo", every: "daily" }, { app: "demo", every: { kind: "yearly" } }, { app: "demo", every: { kind: "hours", hours: 0 } }, { app: "demo", every: { kind: "hours", hours: 169 } },
    { app: "demo", every: { kind: "hours", hours: 1.5 } }, { app: "demo", every: { kind: "daily", hour: 24 } }, { app: "demo", every: { kind: "daily", hour: -1 } }, { app: "demo", every: { kind: "daily" } },
    { app: "demo", every: { kind: "weekly", day: "monday", hour: 7 } }, { app: "demo", every: { kind: "weekly", hour: 7 } }, { app: "demo", every: { kind: "monthly", day_of_month: 0, hour: 7 } },
    { app: "demo", every: { kind: "monthly", day_of_month: 29, hour: 7 } }, { app: "demo", every: { kind: "monthly", day_of_month: 5 } },
  ];
  for (const payload of bad) assert.equal((await handleAct(req({ op: "schedule_set", id: "brain.morning", payload }), deps)).status, 400, JSON.stringify(payload));
  for (const id of ["", "Brain.morning", "a b", "a/b", "../x", "a".repeat(61), null, 5]) {
    assert.equal((await handleAct(req({ op: "schedule_set", id, payload: { app: "demo", enabled: true } }), deps)).status, 400, String(id));
  }
  assert.equal(calls.length, 0);
  assert.equal((await handleAct(req({ op: "schedule_set", id: "a".repeat(60), payload: { app: "demo", enabled: true } }), deps)).status, 200);
});

test("prefs, a command and a paid market pull go only to their routes, and a bad one is refused", async () => {
  const { calls, deps } = ok({ ok: true });
  assert.equal((await handleAct(req({ op: "prefs_set", id: "limits", payload: { app: "demo", values: { cards_per_lane: 3 }, extra: 1 } }), deps)).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/prefs/limits");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", values: { cards_per_lane: 3 } });
  assert.equal((await handleAct(req({ op: "prefs_set", id: "caps", payload: { app: "demo", values: {} } }), deps)).status, 400);
  assert.equal((await handleAct(req({ op: "command", id: "-", payload: { app: "demo", text: "  Fix the biggest drop.  " } }), deps)).status, 200);
  assert.equal(calls[calls.length - 1].url, "http://engine.test/api/command");
  assert.deepEqual(JSON.parse(calls[calls.length - 1].init.body as string), { app: "demo", text: "Fix the biggest drop." });
  assert.equal((await handleAct(req({ op: "command", id: "-", payload: { app: "demo", text: "no" } }), deps)).status, 400);
  assert.equal((await handleAct(req({ op: "market_pull", id: "-", payload: { app: "demo" } }), deps)).status, 200);
  assert.equal(calls[calls.length - 1].url, "http://engine.test/api/market/pull");
  assert.equal((await handleAct(req({ op: "market_pull", id: "-", payload: { app: "nope app" } }), deps)).status, 400);
});

const RUN = { show_me_first: true, ask_before: ["reels.book"], retries: 2, claude_max_usd: 1.5, models: { worker: "claude-haiku-5-5" } };

test("template_save goes to the template's route with only the five settings and a trimmed note", async () => {
  const { calls, deps } = setup();
  const res = await handleAct(req({ op: "template_save", id: "reels.daily", payload: { settings: RUN, note: "  fewer tries  ", extra: 1 } }), deps);
  assert.equal(res.status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/templates/reels.daily");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { settings: RUN, note: "fewer tries" });
});

test("template_save refuses a bad id or a bad setting before anything is sent", async () => {
  const bad: [string, unknown][] = [
    ["../x", RUN], ["Reels", RUN], ["reels.daily", {}], ["reels.daily", { retries: 0 }], ["reels.daily", { retries: 6 }], ["reels.daily", { retries: 1.5 }],
    ["reels.daily", { claude_max_usd: 21 }], ["reels.daily", { claude_max_usd: -1 }], ["reels.daily", { claude_max_usd: "2" }], ["reels.daily", { show_me_first: "yes" }],
    ["reels.daily", { ask_before: ["a b"] }], ["reels.daily", { ask_before: ["a", "a"] }], ["reels.daily", { models: { worker: "x y" } }], ["reels.daily", { models: [] }],
    ["reels.daily", { other: 1 }], ["reels.daily", null],
  ];
  for (const [id, settings] of bad) {
    const { calls, deps } = setup();
    assert.equal((await handleAct(req({ op: "template_save", id, payload: { settings } }), deps)).status, 400, JSON.stringify([id, settings]));
    assert.equal(calls.length, 0);
  }
  const { calls, deps } = setup();
  assert.equal((await handleAct(req({ op: "template_save", id: "reels.daily", payload: { settings: { retries: 2 }, note: "x".repeat(301) } }), deps)).status, 400);
  assert.equal(calls.length, 0);
});

test("plan_set sends the run settings to the card's plan route and needs a card id", async () => {
  const { calls, deps } = setup();
  assert.equal((await handleAct(req({ op: "plan_set", id: ID, payload: { run: { retries: 4, claude_max_usd: 0 } } }), deps)).status, 200);
  assert.equal(calls[0].url, `http://engine.test/api/missions/${ID}/plan`);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { run: { retries: 4, claude_max_usd: 0 } });
  for (const [id, payload] of [["reels.daily", { run: RUN }], [ID, {}], [ID, { run: { retries: 9 } }]] as [string, object][]) {
    const t = setup();
    assert.equal((await handleAct(req({ op: "plan_set", id, payload }), t.deps)).status, 400);
    assert.equal(t.calls.length, 0);
  }
});

test("adding an app sends the name, the id and the type, and a bad type is refused", async () => {
  const { calls, deps } = setup();
  assert.equal((await handleAct(req({ op: "app_create", payload: { name: "Shops", slug: "shops", kind: "outreach", extra: 1 } }), deps)).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/apps/scaffold");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { name: "Shops", slug: "shops", kind: "outreach" });
  for (const payload of [{ name: "Shops", slug: "shops" }, { name: "Shops", slug: "Bad", kind: "store" }, { name: "", slug: "shops", kind: "store" }, { name: "Shops", slug: "shops", kind: "newsletter" }]) {
    assert.equal((await handleAct(req({ op: "app_create", payload }), deps)).status, 400, JSON.stringify(payload));
  }
  assert.equal(calls.length, 1);
});

test("pushing an outreach idea goes to that idea and only an idea id is accepted", async () => {
  const { calls, deps } = setup();
  assert.equal((await handleAct(req({ op: "outreach_push", id: "oi_0123456789", payload: { app: "shops", extra: 1 } }), deps)).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/outreach/ideas/oi_0123456789/push");
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "shops" });
  assert.equal((await handleAct(req({ op: "outreach_push", id: "m_0123456789", payload: { app: "shops" } }), deps)).status, 400);
  assert.equal(calls.length, 1);
});

test("routing a decision sends only the displayed template, workspace and two signatures", async () => {
  const { calls, deps } = setup();
  const payload = { app:"demo", template_id:"pipeline.fix", source_signature:SIG, plan_signature:"b".repeat(64) };
  const send = (p: object) => handleAct(req({op:"decision_work",id:ID,payload:p}),deps);
  assert.equal((await send({...payload, plan_signature:""})).status,400);
  assert.equal((await send({...payload, template_id:"../no"})).status,400);
  assert.equal((await send({...payload, include_repair:"true"})).status,400);
  assert.equal((await send({...payload, steps:["unchecked"]})).status,200);
  assert.equal(calls.length,1); assert.equal(calls[0].url,`http://engine.test/api/missions/${ID}/decision-work`);
  assert.deepEqual(JSON.parse(calls[0].init.body as string),payload);
  assert.equal((await send({...payload, template_id:"billing.reconcile", include_repair:true})).status,200);
  assert.deepEqual(JSON.parse(calls[1].init.body as string),{...payload,template_id:"billing.reconcile",include_repair:true});
});
test("review and release evidence require a scoped reference or a release identifier", async () => {
  const { calls, deps }=setup();
  const send=(op:string,payload:object)=>handleAct(req({op,id:ID,payload}),deps);
  assert.equal((await send("review_evidence",{app:"demo",summary:"checked",reference:""})).status,400);
  assert.equal((await send("review_evidence",{app:"demo",summary:"checked",reference:"qa-log-2"})).status,200);
  assert.equal((await send("release_evidence",{app:"demo",version:"",pr_url:"",checks:"Tests pass"})).status,400);
  assert.equal((await send("release_evidence",{app:"demo",version:"build-2",pr_url:"",checks:"Tests pass"})).status,200);
  assert.equal(calls.length,2);
});

test("production checks bind a release and require a direct artifact link", async () => {
  const { calls, deps } = setup();
  const send = (payload:object) => handleAct(req({op:"acceptance",id:ID,payload}),deps);
  const input = {app:"demo",version:"build-2",passed:false,summary:"Paid purchase was absent in the production dashboard.",reference:"https://ci.example/logs/10"};
  for (const ref of ["https://ci.example","https://ci.example/test?token=x","", "file:///private/key"]) {
    assert.equal((await send({...input,reference:ref})).status,400);
  }
  assert.equal((await send(input)).status,200);
  assert.deepEqual(JSON.parse(calls[0].init.body as string),input);
});

test("the two growth-emergency actions are allowed with a card id or an app", async () => {
  const sent: string[] = [];
  const deps = { engineUrl: "http://e", readToken: async () => "tok", fetchEngine: (async (u: string) => { sent.push(u); return new Response(JSON.stringify({ ok: true }), { status: 200 }); }) as unknown as typeof fetch };
  const req = (op: string, id: string, payload: object) => new Request("http://127.0.0.1:3450/api/act", { method: "POST", headers: { host: "127.0.0.1:3450", origin: "http://127.0.0.1:3450", "content-type": "application/json", "x-cc-ui": "1" }, body: JSON.stringify({ op, id, payload }) });
  assert.equal((await handleAct(req("held_send", "m_0123456789", { app: "demo" }), deps)).status, 200);
  assert.equal((await handleAct(req("held_send", "bad", { app: "demo" }), deps)).status, 400);
  assert.equal((await handleAct(req("restart_posting", "-", { app: "demo", accept_usd: 0.4 }), deps)).status, 200);
  assert.equal((await handleAct(req("restart_posting", "-", { app: "demo", accept_usd: 500 }), deps)).status, 400);
  assert.deepEqual(sent, ["http://e/api/today/held/m_0123456789/send", "http://e/api/today/restart-posting"]);
});

test("coding actions forward only the reviewed attempt and a bounded report or evidence", async () => {
  const attempt = { app: "demo", job_id: "j_0123456789ab", recorded_at: "2026-12-06T22:01:23.456Z" };
  for (const [op, field, route] of [["retry_finding", "evidence", "retry-finding"], ["coding_finding", "report", "coding-finding"]]) {
    const { calls, deps } = setup();
    const send = (payload: object) => handleAct(req({ op, id: ID, payload }), deps);
    for (const invalid of [{ app: null }, { recorded_at: "" }, { job_id: "" }, { [field]: " " }, { [field]: "x".repeat(2001) }])
      assert.equal((await send({ ...attempt, [field]: "detail", ...invalid })).status, 400);
    assert.equal(calls.length, 0);
    assert.equal((await send({ ...attempt, [field]: " detail ", ignore: true })).status, 200);
    assert.ok(calls[0].url.endsWith(`/api/missions/${ID}/${route}`));
    assert.deepEqual(JSON.parse(calls[0].init.body as string), { ...attempt, [field]: "detail" });
  }
});

test("adopt_pr needs a link and the owner's tick that the changes were looked at", async () => {
  const { calls, deps } = setup();
  const send = (payload: object) => handleAct(req({ op: "adopt_pr", id: ID, payload }), deps);
  const ok = { app: "demo", pr_url: " https://github.com/demo/demo-web/pull/82 ", accept_scope: true };
  for (const bad of [{ accept_scope: false }, { accept_scope: undefined }, { pr_url: "http://github.com/o/r/pull/1" }, { pr_url: "" }, { app: "" }])
    assert.equal((await send({ ...ok, ...bad })).status, 400);
  assert.equal(calls.length, 0);
  assert.equal((await send({ ...ok, extra: 1 })).status, 200);
  assert.equal(calls[0].url, `http://engine.test/api/missions/${ID}/adopt-pr`);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", pr_url: "https://github.com/demo/demo-web/pull/82", accept_scope: true });
});

test("close sends a kind, an optional note, and the other card when it is a duplicate", async () => {
  const { calls, deps } = setup();
  const send = (payload: object) => handleAct(req({ op: "close", id: ID, payload }), deps);
  assert.equal((await send({ app: "demo", kind: "killed" })).status, 400);
  assert.equal((await send({ app: "demo", kind: "duplicate" })).status, 400);
  assert.equal((await send({ app: "demo", kind: "duplicate", duplicate_of: "nope" })).status, 400);
  assert.equal((await send({ app: "demo", kind: "not_needed", note: "x".repeat(301) })).status, 400);
  assert.equal(calls.length, 0);
  assert.equal((await send({ app: "demo", kind: "satisfied", note: " done in #82 ", duplicate_of: "m_0123456789" })).status, 200);
  assert.equal((await send({ app: "demo", kind: "duplicate", duplicate_of: "m_abcdef0123" })).status, 200);
  assert.ok(calls[0].url.endsWith(`/api/missions/${ID}/close`));
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", kind: "satisfied", note: "done in #82" });
  assert.deepEqual(JSON.parse(calls[1].init.body as string), { app: "demo", kind: "duplicate", duplicate_of: "m_abcdef0123" });
});

test("clear_hold names the step, and mark_sent says whether a note was sent", async () => {
  const { calls, deps } = setup();
  const hold = (payload: object) => handleAct(req({ op: "clear_hold", id: ID, payload }), deps);
  assert.equal((await hold({ app: "demo" })).status, 400);
  assert.equal((await hold({ app: "demo", job_id: "j_0123456789ab" })).status, 200);
  assert.equal(calls[0].url, `http://engine.test/api/missions/${ID}/clear-hold`);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", job_id: "j_0123456789ab" });
  const sent = (id: string, payload: object) => handleAct(req({ op: "mark_sent", id, payload }), deps);
  assert.equal((await sent("ot_0123456789", { app: "demo", sent: "yes" })).status, 400);
  assert.equal((await sent(ID, { app: "demo", sent: true })).status, 400); // a card id is not a note id
  assert.equal((await sent("ot_0123456789", { app: "demo", sent: false })).status, 200);
  assert.equal(calls[1].url, "http://engine.test/api/outreach/ot_0123456789/delivery");
  assert.deepEqual(JSON.parse(calls[1].init.body as string), { app: "demo", sent: false });
});

test("pin says on or off, and goes to the card's pin route", async () => {
  const { calls, deps } = setup();
  const pin = (payload: object) => handleAct(req({ op: "pin", id: ID, payload }), deps);
  assert.equal((await pin({ app: "demo" })).status, 400);
  assert.equal((await pin({ app: "demo", on: "yes" })).status, 400);
  assert.equal(calls.length, 0);
  assert.equal((await pin({ app: "demo", on: true })).status, 200);
  assert.equal(calls[0].url, `http://engine.test/api/missions/${ID}/pin`);
  assert.deepEqual(JSON.parse(calls[0].init.body as string), { app: "demo", on: true });
});

test("an op that works on an app is refused once, before its body is read, when the app is missing or odd", async () => {
  const { calls, deps } = setup();
  for (const op of ["adopt_pr", "close", "clear_hold", "pin", "cursor_edits", "outreach_run", "stores_refresh", "retry_finding"])
    for (const app of [undefined, "", "Not An App", 7])
      assert.equal((await handleAct(req({ op, id: ID, payload: { app, kind: "satisfied" } }), deps)).status, 400, `${op} ${String(app)}`);
  assert.equal(calls.length, 0);
});

test("the outreach playbook op is gone", async () => {
  const { calls, deps } = setup();
  assert.equal((await handleAct(req({ op: "outreach_playbook", id: "-", payload: { app: "demo" } }), deps)).status, 400);
  assert.equal(calls.length, 0);
});

test("market_lane_run and market_lane_suggest go to the lane's route with only the app, and accept only a lane id", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, state: "running" }));
  for (const [op, tail] of [["market_lane_run", "run"], ["market_lane_suggest", "suggest"]] as const) {
    const res = await handleAct(req({ op, id: "big-ideas", payload: { app: "demo", extra: "dropped" } }), deps);
    assert.equal(res.status, 200, op);
    assert.equal(calls[calls.length - 1].url, `http://engine.test/api/market/lanes/big-ideas/${tail}`);
    assert.deepEqual(JSON.parse(calls[calls.length - 1].init.body as string), { app: "demo" });
    const before = calls.length;
    for (const id of ["Big Ideas", "-lead", "a".repeat(33), "big-ideas/../run", "big-ideas?x=1", "", null, 5]) {
      assert.equal((await handleAct(req({ op, id, payload: { app: "demo" } }), deps)).status, 400, `${op} ${String(id)}`);
    }
    assert.equal((await handleAct(req({ op, id: "big-ideas", payload: { app: "Bad App" } }), deps)).status, 400);
    assert.equal(calls.length, before);
  }
});


test("a key typed on the board goes to the engine once and is checked first", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, name: "APOLLO_API_KEY", origin: "board" }));
  const save = (id: string, payload: object) => handleAct(req({ op: "key_save", id, payload }), deps);
  assert.equal((await save("APOLLO_API_KEY", { value: "short" })).status, 400);
  assert.equal((await save("APOLLO_API_KEY", { value: "has a space in it" })).status, 400);
  assert.equal((await save("APOLLO_API_KEY", { value: 'quote"inside-123' })).status, 400);
  assert.equal((await save("apollo; rm", { value: "sk-0123456789abcdef" })).status, 400);
  assert.equal(calls.length, 0, "nothing malformed reaches the engine");
  const ok = await save("APOLLO_API_KEY", { value: "  sk-0123456789abcdef  " });
  assert.equal(ok.status, 200);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://engine.test/api/keys/APOLLO_API_KEY");
  assert.deepEqual(JSON.parse(String(calls[0].init.body)), { value: "sk-0123456789abcdef" });
  assert.ok(!JSON.stringify(await ok.json()).includes("sk-0123456789abcdef"), "the answer never carries the key");
});

test("a refused key answers with the engine's words and no value", async () => {
  const { deps } = setup(() => Response.json({ ok: false, reason: "APOLLO_API_KEY is set in .env. Change it there." }));
  const r = await handleAct(req({ op: "key_save", id: "APOLLO_API_KEY", payload: { value: "sk-0123456789abcdef" } }), deps);
  assert.equal(r.status, 409);
  const body = await r.json();
  assert.match(body.message, /\.env/);
  assert.ok(!JSON.stringify(body).includes("sk-0123456789abcdef"));
});

test("confirm now, test and remove send the workspace or nothing else", async () => {
  const { calls, deps } = setup(() => Response.json({ ok: true, state: "running" }));
  assert.equal((await handleAct(req({ op: "posts_confirm", id: "-", payload: { app: "demo", extra: 1 } }), deps)).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/whiteboard/posts/confirm");
  assert.deepEqual(JSON.parse(String(calls[0].init.body)), { app: "demo" });
  assert.equal((await handleAct(req({ op: "key_test", id: "OPENAI_API_KEY", payload: {} }), deps)).status, 200);
  assert.equal(calls[1].url, "http://engine.test/api/keys/OPENAI_API_KEY/test");
  assert.equal((await handleAct(req({ op: "key_remove", id: "OPENAI_API_KEY", payload: {} }), deps)).status, 200);
  assert.equal(calls[2].url, "http://engine.test/api/keys/OPENAI_API_KEY/remove");
});
