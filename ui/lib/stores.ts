// The Stores page's data: tolerant readers for GET /api/v1/stores and /stores/suggestions, and the small pure checks
// (character and byte counts, repeated words, source tags). Every reader accepts a missing or odd field and returns a plain value.

export type StoreId = "app_store" | "google_play";
export const STORE_NAME: Record<StoreId, string> = { app_store: "App Store", google_play: "Google Play" };

export type SourceKind = "api" | "public" | "agent" | "drive" | "rules" | "missing" | "unknown";
export type Num = { value: number | null; source: SourceKind; at: string | null };
export const NOT_READ = "Not read yet";
// A number that may not have been read: "Not read yet", or its value as the screen wants it.
export const val = (n: Num, f: (v: number) => string = String) => (n.value === null ? NOT_READ : f(n.value));
// 4 -> "★★★★☆ 4 of 5"
export const stars = (n: number) => {
  const k = Math.max(0, Math.min(5, Math.round(n)));
  return `${"★".repeat(k)}${"☆".repeat(5 - k)} ${n} of 5`;
};

export type Field = { name: string; label: string; text: string; chars: number; bytes: number; limit: number | null };
export type Lang = { language: string; state: string; version: string; source: SourceKind; at: string | null; fields: Field[] };
export type Keyword = { term: string; country: string; rank: number | null; results: number | null; change: number | null; source: SourceKind; at: string | null };
export type Page = { id: string; name: string; state: string; keywords: string[]; note: string; source: SourceKind; at: string | null };
export type Review = { stars: number; title: string; text: string; at: string | null; replied: boolean; where: string };
export type Question = { id: string; text: string; answers: { engine: string; named: boolean | null; source: string }[] };
export type SourceNote = { id: string; name: string; state: string; kind: SourceKind; at: string | null; note: string; offer: string };
export type Funnel = { impressions: Num; page_views: Num; installs: Num; conversion: Num; period: string; note: string; any: boolean };
export type Store = {
  id: StoreId;
  summary: { rating: Num; ratings: Num; version: string; editable: string; band: string; last_read_at: string | null; source: SourceKind };
  listing: Lang[];
  keywords: Keyword[];
  funnel: Funnel;
  pages: Page[];
  pagesNoun: string;
  reviews: Review[];
  tags: string[];
  sources: SourceNote[];
  topics: Topic[];
};
export type Topic = { id: string; what: string; store: string };
export type Agent = { max_usd: number; room_usd: number; reads_only: boolean };
export type Stores = { stores: Store[]; questions: Question[]; asked: number; named: number; agent: Agent; refreshedAt: string | null; refreshNote: string };
export type Evidence = { metric: string; value: string; source: SourceKind; at: string | null };
export type Suggestion = { id: string; store: StoreId | null; title: string; why: string; evidence: Evidence[]; impact: string; template: string; params: Record<string, unknown>; quote_usd: number | null; status: string; card: string };

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj => (typeof v === "object" && v !== null && !Array.isArray(v) ? (v as Obj) : {});
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
const str = (v: unknown): string => (typeof v === "string" ? v : typeof v === "number" ? String(v) : "");
const numOrNull = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

export function sourceKind(v: unknown): SourceKind {
  const s = str(v).toLowerCase();
  return s === "api" || s === "public" || s === "agent" || s === "drive" || s === "rules" || s === "missing" ? s : "unknown";
}
export const SOURCE_TEXT: Record<SourceKind, string> = { api: "API", public: "Public", agent: "Agent", drive: "Saved file", rules: "Rules", missing: "Missing", unknown: "Source not given" };

// UTF-8 bytes, which is how App Store Connect counts the keyword field.
export const byteCount = (s: string): number => new TextEncoder().encode(s).length;
// Characters as people see them (a pair of code units counts once).
export const charCount = (s: string): number => Array.from(s).length;

export function fieldCounts(text: string): { chars: number; bytes: number } {
  return { chars: charCount(text), bytes: byteCount(text) };
}
export type Fit = { over: number; left: number | null; state: "ok" | "near" | "over" | "none" };
// How full a field is against its limit. "near" is within 10%.
export function fit(chars: number, limit: number | null): Fit {
  if (limit === null || limit <= 0) return { over: 0, left: null, state: "none" };
  const left = limit - chars;
  return { over: Math.max(0, -left), left, state: left < 0 ? "over" : left <= limit * 0.1 ? "near" : "ok" };
}

export const LIMITS: Record<StoreId, Record<string, { label: string; limit: number }>> = {
  app_store: {
    name: { label: "Name", limit: 30 }, subtitle: { label: "Subtitle", limit: 30 }, keywords: { label: "Keyword field", limit: 100 },
    promotional_text: { label: "Promotional text", limit: 170 }, description: { label: "Description", limit: 4000 }, whats_new: { label: "What's new", limit: 4000 },
  },
  google_play: {
    title: { label: "Title", limit: 30 }, short_description: { label: "Short description", limit: 80 }, full_description: { label: "Full description", limit: 4000 },
  },
};
// The fields whose words count against each other.
export const REPEAT_GROUP: Record<StoreId, string[]> = { app_store: ["name", "subtitle", "keywords"], google_play: ["title", "short_description"] };

const SMALL = new Set(["the", "and", "for", "with", "you", "your", "app", "are", "not", "but", "all", "can", "new"]);
export function words(text: string): string[] {
  return (text.toLowerCase().match(/[\p{L}\p{N}']+/gu) ?? []).map((w) => w.replace(/^'+|'+$/g, "")).filter((w) => w.length >= 3 && !SMALL.has(w));
}
// Words that appear in more than one of the fields, or twice inside one comma list; each reported once with where it sits.
export function repeatedWords(fields: { name: string; text: string }[]): { word: string; in: string[] }[] {
  const seen = new Map<string, string[]>();
  for (const f of fields) for (const w of words(f.text)) seen.set(w, [...(seen.get(w) ?? []), f.name]);
  return [...seen.entries()].filter(([, where]) => where.length > 1).map(([word, where]) => ({ word, in: [...new Set(where)] })).sort((a, b) => a.word.localeCompare(b.word));
}
// The repeated words for one language of one store.
export function repeatsFor(store: StoreId, lang: Lang): { word: string; in: string[] }[] {
  const group = REPEAT_GROUP[store];
  return repeatedWords(lang.fields.filter((f) => group.includes(f.name)).map((f) => ({ name: f.name, text: f.text })));
}
// Does this word of a field repeat? Used to mark it in the text.
export function markWords(text: string, repeated: Set<string>): { t: string; hit: boolean }[] {
  return text.split(/([\p{L}\p{N}']+)/gu).filter((p) => p !== "").map((t) => ({ t, hit: repeated.has(t.toLowerCase().replace(/^'+|'+$/g, "")) }));
}

const numOf = (v: unknown, source: SourceKind, at: string | null): Num => ({ value: numOrNull(v), source, at });

function readFields(store: StoreId, raw: unknown): Field[] {
  return Object.entries(obj(raw)).map(([name, v]) => {
    const o = obj(v);
    const text = typeof v === "string" ? v : str(o.text);
    const known = LIMITS[store][name];
    const c = fieldCounts(text);
    return { name, label: known?.label ?? name.replace(/_/g, " ").replace(/^./, (x) => x.toUpperCase()), text, chars: numOrNull(o.chars) ?? c.chars, bytes: numOrNull(o.bytes) ?? c.bytes, limit: numOrNull(o.limit) ?? known?.limit ?? null };
  });
}
const readListing = (store: StoreId, raw: unknown): Lang[] =>
  arr(raw).map((l) => { const o = obj(l); return { language: str(o.locale || o.language), state: str(o.state), version: str(o.version), source: sourceKind(o.source), at: str(o.at) || null, fields: readFields(store, o.fields) }; }).filter((l) => l.language);

const SOURCE_STATES = new Set(["ok"]);
function readSources(raw: unknown, store: "ios" | "android"): SourceNote[] {
  return arr(raw).map(obj).filter((o) => o.store === store).map((o) => {
    const state = str(o.state);
    return { id: str(o.id), name: str(o.what || o.id), state, kind: SOURCE_STATES.has(state) ? sourceKind(o.source) : "missing", at: str(o.at) || null, note: str(o.reason), offer: str(obj(o.offer).what) };
  });
}

const rank = (o: Obj): Keyword => {
  const position = numOrNull(o.position), previous = numOrNull(o.previous);
  return { term: str(o.keyword), country: str(o.country), rank: position, results: numOrNull(o.results), change: position !== null && previous !== null ? previous - position : null, source: sourceKind(o.source), at: str(o.at) || null };
};
// Locale keyword lists of a custom page, flattened to "en-US: self, help".
const pageKeywords = (v: unknown): string[] => (Array.isArray(v) ? arr(v).map(str) : Object.entries(obj(v)).map(([loc, ks]) => `${loc}: ${arr(ks).map(str).join(", ")}`)).filter(Boolean);

function funnelOf(raw: unknown): Funnel {
  const f = obj(raw);
  const src = sourceKind(f.source), at = str(f.at) || null;
  const fun: Funnel = { impressions: numOf(f.impressions, src, at), page_views: numOf(f.page_views, src, at), installs: numOf(f.downloads ?? f.installs, src, at), conversion: numOf(f.conversion, src, at), period: numOrNull(f.days) !== null ? `last ${f.days} days` : str(f.period), note: str(f.note), any: false };
  fun.any = [fun.impressions, fun.page_views, fun.installs, fun.conversion].some((n) => n.value !== null);
  return fun;
}

export function readStores(raw: unknown): Stores | null {
  const r = obj(raw);
  if (!r.ios && !r.android) return null;
  const ios = obj(r.ios), and = obj(r.android);
  const topics = arr(obj(r.agent).topics).map(obj).map((t) => ({ id: str(t.id), what: str(t.what), store: str(t.store) })).filter((t) => t.id);
  const tags = arr(r.tags).map((t) => (typeof t === "string" ? t : str(obj(t).name || obj(t).tag))).filter(Boolean);
  const review = (v: unknown, where: (o: Obj) => string): Review => { const o = obj(v); return { stars: numOrNull(o.rating ?? o.stars) ?? 0, title: str(o.title), text: str(o.body ?? o.text), at: str(o.at) || null, replied: o.replied === true, where: where(o) }; };
  const is = obj(ios.summary), as = obj(and.summary);
  const isrc = sourceKind(is.source), asrc = sourceKind(as.source);
  const iat = str(is.read_at) || null, aat = str(as.read_at) || null;
  const ed = obj(is.editable_version);
  const appStore: Store = {
    id: "app_store",
    summary: { rating: numOf(is.rating, isrc, iat), ratings: numOf(is.rating_count, isrc, iat), version: str(is.live_version), editable: ed.version ? `${str(ed.version)} (${str(ed.state).toLowerCase().replace(/_/g, " ")})` : "", band: "", last_read_at: iat, source: isrc },
    listing: readListing("app_store", ios.listing),
    keywords: arr(ios.ranks).map(obj).map(rank).filter((k) => k.term),
    funnel: funnelOf(ios.funnel),
    pages: arr(ios.pages).map(obj).map((p, i) => ({ id: str(p.id) || `p${i}`, name: str(p.name), state: p.visible === false ? "hidden" : "visible", keywords: pageKeywords(p.keywords), note: arr(p.versions).map(obj).map((v) => `v${str(v.version)} ${str(v.state).toLowerCase().replace(/_/g, " ")}`).join(", "), source: sourceKind(p.source), at: str(p.at) || null })),
    pagesNoun: "Custom product pages",
    reviews: arr(ios.reviews).map((v) => review(v, (o) => str(o.territory))),
    tags,
    sources: readSources(r.sources, "ios"),
    topics: topics.filter((t) => t.store === "ios"),
  };
  const play: Store = {
    id: "google_play",
    summary: { rating: numOf(as.rating, asrc, aat), ratings: numOf(as.rating_count, asrc, aat), version: "", editable: "", band: str(as.installs_band), last_read_at: aat, source: asrc },
    listing: readListing("google_play", and.listing),
    keywords: [],
    funnel: funnelOf(and.stats),
    pages: arr(and.keyword_listings).map(obj).map((p, i) => ({ id: str(p.key) || `k${i}`, name: str(p.key), state: p.live === true ? "live" : "saved, not live", keywords: [], note: "", source: sourceKind(p.source), at: str(p.at) || null })),
    pagesNoun: "Keyword listings",
    reviews: arr(and.reviews).map((v) => review(v, () => "")),
    tags: [],
    sources: readSources(r.sources, "android"),
    topics: topics.filter((t) => t.store === "android"),
  };
  const ai = obj(r.ai_answers);
  const ag = obj(r.agent);
  return {
    stores: [appStore, play],
    questions: arr(ai.questions).map(obj).map((q) => ({ id: str(q.id), text: str(q.text), answers: arr(q.answers).map(obj).map((a) => ({ engine: str(a.engine), named: typeof a.named === "boolean" ? a.named : null, source: str(a.source) })) })).filter((q) => q.text),
    asked: numOrNull(ai.asked) ?? 0, named: numOrNull(ai.named) ?? 0,
    agent: { max_usd: numOrNull(ag.max_usd) ?? 0, room_usd: numOrNull(ag.room_usd) ?? 0, reads_only: ag.reads_only !== false },
    refreshedAt: str(r.refreshed_at) || null,
    refreshNote: str(obj(obj(r.run).refresh).note),
  };
}

export function readSuggestions(raw: unknown): Suggestion[] {
  const list = Array.isArray(raw) ? raw : arr(obj(raw).suggestions);
  return list.map((s, i) => {
    const o = obj(s);
    const store = str(o.store);
    return {
      id: str(o.id) || `s${i}`,
      store: (store === "ios" || store === "app_store" ? "app_store" : store === "android" || store === "google_play" ? "google_play" : null) as StoreId | null,
      title: str(o.title), why: str(o.why), impact: str(o.impact), template: str(o.template),
      params: obj(o.params), quote_usd: numOrNull(o.quote_usd), status: str(o.status) || "open", card: str(typeof o.card === "string" ? o.card : obj(o.card).mission_id || obj(o.card).id),
      evidence: arr(o.evidence).map((e) => { const x = obj(e); return { metric: str(x.metric), value: str(x.value), source: sourceKind(x.source), at: str(x.at) || null }; }),
    };
  }).filter((s) => s.title && s.status !== "dismissed");
}

// One language can come twice (the live version and the editable one): group them, live first, and give each a key that is unique.
export type LangGroup = { language: string; entries: (Lang & { key: string })[] };
export function groupLangs(list: Lang[]): LangGroup[] {
  const by = new Map<string, LangGroup>();
  list.forEach((l, i) => {
    const g = by.get(l.language) ?? { language: l.language, entries: [] };
    g.entries.push({ ...l, key: `${l.language}-${l.state}-${l.version}-${i}` });
    by.set(l.language, g);
  });
  const order = (l: Lang) => (l.state === "live" ? 0 : 1);
  return [...by.values()].map((g) => ({ ...g, entries: [...g.entries].sort((a, b) => order(a) - order(b)) }));
}

// Reviews with nothing said back come first, then newest.
export function reviewOrder(list: Review[]): Review[] {
  return [...list].sort((a, b) => Number(a.replied) - Number(b.replied) || (b.at ?? "").localeCompare(a.at ?? ""));
}

// "Dec 6, 2026" from an ISO time; blank when there is none.
export function shortDate(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric" }).format(d);
}
