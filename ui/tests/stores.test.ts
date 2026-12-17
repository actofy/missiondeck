import assert from "node:assert/strict";
import { test } from "node:test";
import { handleAct } from "../lib/act.ts";
import { byteCount, charCount, fit, groupLangs, readStores, readSuggestions, repeatedWords, repeatsFor, reviewOrder, sourceKind } from "../lib/stores.ts";

const TOKEN = "secret-token-value-123";
function setup() {
  const calls: { url: string; init: RequestInit }[] = [];
  const deps = {
    engineUrl: "http://engine.test", readToken: async () => TOKEN,
    fetchEngine: (async (url: string, init: RequestInit) => { calls.push({ url, init }); return Response.json({ ok: true, mission_id: "m_0123456789" }); }) as typeof fetch,
  };
  return { calls, deps };
}
const req = (body: unknown) => new Request("http://127.0.0.1:3450/api/act", {
  method: "POST",
  headers: { host: "127.0.0.1:3450", origin: "http://127.0.0.1:3450", "content-type": "application/json", "x-cc-ui": "1" },
  body: JSON.stringify(body),
});

test("the stores ops reach exactly their engine routes with a checked body", async () => {
  const { calls, deps } = setup();
  const send = (op: string, id: string, payload: object) => handleAct(req({ op, id, payload }), deps);
  assert.equal((await send("stores_refresh", "-", { app: "demo" })).status, 200);
  assert.equal(calls[0].url, "http://engine.test/api/stores/refresh");
  assert.equal((await send("stores_refresh", "-", {})).status, 400);
  assert.equal((await send("stores_fetch", "-", { app: "demo", topic: "tags" })).status, 200);
  assert.deepEqual(JSON.parse(calls[1].init.body as string), { app: "demo", topic: "tags" });
  assert.equal(calls[1].url, "http://engine.test/api/stores/fetch");
  const card = await send("suggestion_card", "rule.unused_bytes:app_store", { app: "demo" });
  assert.equal(card.status, 200);
  assert.equal(calls[2].url, "http://engine.test/api/stores/suggestions/rule.unused_bytes:app_store/card");
  assert.equal((await send("suggestion_dismiss", "s_1", { app: "demo" })).status, 200);
  assert.equal(calls[3].url, "http://engine.test/api/stores/suggestions/s_1/dismiss");
  assert.equal((await send("suggestion_card", "../x", { app: "demo" })).status, 400);
  assert.equal((await send("suggestion_dismiss", "a/b", { app: "demo" })).status, 400);
  assert.equal(calls.length, 4);
});

test("counts: characters as people see them, bytes as UTF-8", () => {
  assert.equal(charCount("abc"), 3);
  assert.equal(byteCount("abc"), 3);
  assert.equal(charCount("é"), 1);
  assert.equal(byteCount("é"), 2);
  assert.equal(charCount("😀"), 1);
  assert.equal(byteCount("😀"), 4);
});

test("fit says over, near and ok against a limit", () => {
  assert.deepEqual(fit(31, 30), { over: 1, left: -1, state: "over" });
  assert.equal(fit(28, 30).state, "near");
  assert.equal(fit(10, 30).state, "ok");
  assert.equal(fit(10, null).state, "none");
});

test("repeated words are found across fields, ignoring small words and case", () => {
  const r = repeatedWords([{ name: "name", text: "Demo: Book Summaries" }, { name: "subtitle", text: "Learn the book in 10 minutes" }, { name: "keywords", text: "book,summaries,learn,reading" }]);
  assert.deepEqual(r.map((x) => x.word), ["book", "learn", "summaries"]);
  assert.deepEqual(r.find((x) => x.word === "book")?.in, ["name", "subtitle", "keywords"]);
});

test("a store is read from the engine's real shape, and a missing part reads as empty", () => {
  assert.equal(readStores({}), null);
  const d = readStores({
    ios: {
      summary: { rating: 5, rating_count: 1, live_version: "1.6.9", editable_version: { version: "1.7.0", state: "PREPARE_FOR_SUBMISSION" }, read_at: "2026-12-07T00:24:12Z", source: "public" },
      listing: [{ locale: "en-US", state: "editable", version: "1.7.0", source: "api", at: "2026-12-07", fields: { name: { text: "Demo Book", chars: 11, bytes: 11, limit: 30 }, subtitle: { text: "Book learning" } } }],
      ranks: [{ keyword: "book", country: "us", position: 12, previous: 20, results: 160, source: "public", at: "2026-12-07" }, { keyword: "48", country: "us", position: null, previous: null }],
      funnel: { days: 28, source: "api", at: "2026-12-06", impressions: 100, downloads: 5, conversion: 0.1 },
      pages: [{ id: "x", name: "CPP", visible: true, keywords: { "en-US": ["self", "help"] }, versions: [{ version: "2", state: "APPROVED" }], source: "api" }],
    },
    android: { summary: { rating: 4.3, rating_count: null, installs_band: "50+", source: "public" }, listing: [], stats: null, keyword_listings: [{ key: "habits", live: false, source: "drive" }] },
    sources: [{ id: "play_bucket", store: "android", what: "Stats", source: "api", state: "missing", reason: "no bucket", at: "2026-12-07", offer: { what: "Ask the agent" } }],
    agent: { max_usd: 0.25, room_usd: 0.2, topics: [{ id: "tags", what: "Tags", store: "ios" }] },
  })!;
  const [a, g] = d.stores;
  assert.equal(a.id, "app_store");
  assert.equal(a.summary.rating.value, 5);
  assert.equal(a.summary.rating.source, "public");
  assert.equal(a.summary.editable, "1.7.0 (prepare for submission)");
  assert.equal(a.listing[0].fields[1].chars, 13);
  assert.equal(a.listing[0].fields[1].limit, 30, "limit falls back to the store's own");
  assert.equal(a.keywords[0].change, 8, "rank 20 to 12 is up eight");
  assert.equal(a.keywords[1].rank, null);
  assert.equal(a.funnel.installs.value, 5);
  assert.equal(a.funnel.period, "last 28 days");
  assert.deepEqual(a.pages[0].keywords, ["en-US: self, help"]);
  assert.deepEqual(repeatsFor("app_store", a.listing[0]).map((x) => x.word), ["book"]);
  assert.equal(g.summary.band, "50+");
  assert.equal(g.funnel.any, false);
  assert.equal(g.pages[0].state, "saved, not live");
  assert.equal(g.sources[0].kind, "missing");
  assert.equal(g.sources[0].offer, "Ask the agent");
  assert.equal(d.agent.max_usd, 0.25);
  assert.equal(a.topics[0].id, "tags");
  assert.equal(sourceKind("API"), "api");
  assert.equal(sourceKind("x"), "unknown");
});

test("fetch and find-more send the topic and the accepted price, and the quote comes back as an answer", async () => {
  const calls: { url: string; body: unknown }[] = [];
  const deps = {
    engineUrl: "http://engine.test", readToken: async () => TOKEN,
    fetchEngine: (async (url: string, init: RequestInit) => { calls.push({ url, body: JSON.parse(init.body as string) }); return Response.json({ ok: false, needs: "accept", quote: { max_usd: 0.25 } }); }) as typeof fetch,
  };
  const send = (op: string, payload: object) => handleAct(req({ op, id: "-", payload }), deps);
  const r = await send("stores_fetch", { app: "demo", topic: "tags" });
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true, needs: "accept", quote: { max_usd: 0.25 }});
  assert.equal((await send("stores_fetch", { app: "demo" })).status, 400);
  assert.equal((await send("stores_fetch", { app: "demo", topic: "../x" })).status, 400);
  assert.equal((await send("stores_fetch", { app: "demo", topic: "tags", accept_usd: 0.25 })).status, 200);
  assert.deepEqual(calls[1].body, { app: "demo", topic: "tags", accept_usd: 0.25 });
  assert.equal((await send("stores_more", { app: "demo" })).status, 200);
  assert.equal(calls[2].url, "http://engine.test/api/stores/suggestions/more");
  assert.equal((await send("stores_more", { app: "demo", accept_usd: -1 })).status, 400);
});

test("suggestions keep their evidence and drop untitled ones; reviews list unanswered first", () => {
  const s = readSuggestions([{ id: "a", store: "android", title: "Fill the bytes", evidence: [{ metric: "unused", value: "12 bytes", source: "api", at: "2026-12-06" }], template: "ios.metadata", quote_usd: 0.4 }, { id: "b" }]);
  assert.equal(s.length, 1);
  assert.equal(s[0].evidence[0].source, "api");
  assert.equal(s[0].store, "google_play");
  const r = reviewOrder([{ stars: 5, title: "", text: "", at: "2026-12-05", replied: true, where: "" }, { stars: 1, title: "", text: "", at: "2026-12-01", replied: false, where: "" }]);
  assert.equal(r[0].stars, 1);
});

test("a language that comes twice (live and editable) is grouped, live first, with unique keys", () => {
  const mk = (language: string, state: string, version: string) => ({ language, state, version, source: "api" as const, at: null, fields: [] });
  const g = groupLangs([mk("de-DE", "editable", "1.7.0"), mk("en-US", "editable", "1.7.0"), mk("de-DE", "live", "1.6.9"), mk("en-US", "live", "1.6.9")]);
  assert.equal(g.length, 2);
  assert.deepEqual(g[0].entries.map((e) => e.state), ["live", "editable"]);
  const keys = g.flatMap((x) => x.entries.map((e) => e.key));
  assert.equal(new Set(keys).size, 4);
});
