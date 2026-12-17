import type { GraphLink, GraphNode, Search, SearchEngineRead, SearchQuestion } from "./types";

const N = (id: string, kind: GraphNode["kind"], title: string, sub: string, state: GraphNode["state"] = "idle"): GraphNode => ({ id, kind, title, sub, state, stat: state === "locked" ? "locked" : "waiting", tool: null });
export const SEARCH_NODES: GraphNode[] = [
  N("site", "source", "Our own pages", "Read from the sitemap"),
  N("search_console", "source", "Search Console", "Needs one sign-in", "locked"),
  N("visits", "source", "Site visits", "By source"),
  N("claude", "source", "Claude with search", "Asked twice a question"),
  N("gemini", "source", "Gemini with search", "Needs a yes", "locked"),
  N("chatgpt", "source", "ChatGPT with search", "Needs a key", "locked"),
  N("collector", "rule", "Collector", "Stores each answer"),
  N("gap_finder", "rule", "Gap finder", "Where we are not named"),
  N("page_reader", "rule", "Page reader", "Checks our own pages"),
  N("planner", "agent", "Planner", "Picks the biggest gaps"),
  N("approval", "person", "Your pick", "Approve or hold a card"),
  N("writer", "agent", "Writer", "Writes the page"),
  N("checks", "rule", "Checks", "Facts, sources, markup"),
  N("publish", "rule", "Publish", "Pull request, then live"),
  N("measure", "rule", "Measure", "Asks again next run"),
];
export const SEARCH_LINKS: GraphLink[] = [
  ...["site", "search_console", "visits", "claude", "gemini", "chatgpt"].map((from) => ({ from, to: "collector", label: null })),
  { from: "collector", to: "gap_finder", label: "answers" },
  { from: "page_reader", to: "gap_finder", label: "our pages" },
  { from: "gap_finder", to: "planner", label: "gaps" },
  { from: "planner", to: "approval", label: "cards" },
  { from: "approval", to: "writer", label: "approved" },
  { from: "writer", to: "checks", label: "draft" },
  { from: "checks", to: "publish", label: "checked" },
  { from: "publish", to: "measure", label: "live page" },
];

const COL = 220;
const ROW = 76;
const R1 = ROW * 2.5 - 38;
const R2 = ROW * 6 + 40;
export const SEARCH_POSITIONS: Record<string, { x: number; y: number }> = {
  site: { x: 0, y: 0 },
  search_console: { x: 0, y: ROW },
  visits: { x: 0, y: ROW * 2 },
  claude: { x: 0, y: ROW * 3 },
  gemini: { x: 0, y: ROW * 4 },
  chatgpt: { x: 0, y: ROW * 5 },
  collector: { x: COL, y: R1 },
  gap_finder: { x: COL * 2, y: R1 },
  page_reader: { x: COL * 2, y: R1 - ROW * 1.5 },
  planner: { x: COL * 3, y: R1 },
  approval: { x: 0, y: R2 },
  writer: { x: COL, y: R2 },
  checks: { x: COL * 2, y: R2 },
  publish: { x: COL * 3, y: R2 },
  measure: { x: COL * 4, y: R2 },
};
export const SEARCH_LAYOUT = { positions: SEARCH_POSITIONS, thirdRow: R2 + ROW + 40 };
export const SEARCH_STEP_TARGETS = ["search-pages", "search-map", "search-visits", "search-gaps", "search-leaderboard", "search-gaps", "search-loop", "search-visits"];

const arr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
const obj = <T extends object>(v: unknown, base: T): T => ({ ...base, ...(v && typeof v === "object" && !Array.isArray(v) ? (v as Partial<T>) : {}) });

export const EMPTY_SEARCH: Search = {
  app: "",
  totals: { questions: 0, answers: 0, named_share: null, pages: 0, cited_domains: 0, cards_waiting: 0, last_run: null },
  steps: [],
  run: { state: "idle", started_at: null, spent_usd: 0, max_usd: 0, note: null },
  sources: [],
  questions: [],
  matrix: { rows: [], cols: [], cells: [] },
  domains: [],
  mentions: [],
  pages: [],
  visits: { days: null, search: null, ai: null, social: null, direct: null },
  latest: [],
  graph: { state: "idle", nodes: SEARCH_NODES, links: SEARCH_LINKS },
  trace: [],
};

export function normalizeSearch(raw: Partial<Search> | undefined | null): Search {
  const m: Partial<Search> = raw && typeof raw === "object" ? raw : {};
  const g = m.graph;
  const graph = g && Array.isArray(g.nodes) && g.nodes.length > 0 ? { ...EMPTY_SEARCH.graph, ...g, links: Array.isArray(g.links) ? g.links : [] } : EMPTY_SEARCH.graph;
  return {
    ...EMPTY_SEARCH,
    ...m,
    app: typeof m.app === "string" ? m.app : "",
    totals: obj(m.totals, EMPTY_SEARCH.totals),
    steps: arr(m.steps),
    run: obj(m.run, EMPTY_SEARCH.run),
    sources: arr(m.sources),
    questions: arr<SearchQuestion>(m.questions)
      .filter((q) => q && typeof q.id === "string")
      .map((q) => ({ ...q, text: q.text ?? "", query: q.query ?? "", group: q.group ?? "", visibility: Number.isFinite(q.visibility) ? q.visibility : 0, engines: arr<SearchEngineRead>(q.engines).map((e) => ({ ...e, competitors: arr(e.competitors), cited: arr(e.cited) })), top_domains: arr(q.top_domains) })),
    matrix: { rows: arr(m.matrix?.rows), cols: arr(m.matrix?.cols), cells: arr<Search["matrix"]["cells"][number]>(m.matrix?.cells).map((c) => ({ ...c, theirs: arr(c.theirs) })) },
    domains: arr<Search["domains"][number]>(m.domains).map((d) => ({ ...d, examples: arr(d.examples) })),
    mentions: arr<Search["mentions"][number]>(m.mentions).map((d) => ({ ...d, examples: arr(d.examples), move: d.move ?? "" })),
    pages: arr<Search["pages"][number]>(m.pages).map((p) => ({ ...p, schema: arr(p.schema), issues: arr(p.issues) })),
    visits: obj(m.visits, EMPTY_SEARCH.visits),
    latest: arr(m.latest),
    graph,
    trace: arr(m.trace),
  };
}

export const VERDICTS = ["named", "sometimes", "cited only", "absent"] as const;
// Tile colours on the light chart, and the word colour in the dark panels.
export const VERDICT_LOOK: Record<string, { tile: string; text: string }> = {
  named: { tile: "border-[#1f9d6b] bg-[#dff5ea] text-[#0f5c3e]", text: "text-green" },
  sometimes: { tile: "border-select bg-[#dde8ff] text-[#1b3f94]", text: "text-link" },
  "cited only": { tile: "border-warn bg-[#fdebc8] text-[#7a4b06]", text: "text-amber" },
  absent: { tile: "border-dashed border-[#8793a8] bg-white text-[#4a5568]", text: "text-muted" },
};

// "What are the best apps for video book summaries?" is already boiled down in `query`: take its first three words.
export function shortLabel(q: Pick<SearchQuestion, "query" | "text">): string {
  const words = (q.query || q.text).replace(/[?.!]/g, "").split(/\s+/).filter(Boolean);
  return words.slice(0, 3).join(" ") || "Question";
}

// Log scale across demand, evenly spaced in the given order when no question has one.
export function demandX(qs: SearchQuestion[]): { x: (q: SearchQuestion, i: number) => number; known: boolean } {
  const d = qs.map((q) => q.demand).filter((v): v is number => typeof v === "number" && v > 0);
  if (d.length === 0) return { known: false, x: (_q, i) => (qs.length <= 1 ? 0.5 : 0.06 + (0.88 * i) / (qs.length - 1)) };
  const lo = Math.log(Math.min(...d));
  const hi = Math.log(Math.max(...d));
  return { known: true, x: (q) => (typeof q.demand === "number" && q.demand > 0 ? (hi === lo ? 0.5 : 0.06 + (0.88 * (Math.log(q.demand) - lo)) / (hi - lo)) : 0.03) };
}
