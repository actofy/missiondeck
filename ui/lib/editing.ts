import type { Editing, EditingItem, GraphLink, GraphNode } from "./types";

// The editing loop, drawn before the engine has answered so the graph is never empty. Ids are the contract's.
const N = (id: string, kind: GraphNode["kind"], title: string, sub: string): GraphNode => ({ id, kind, title, sub, state: "idle", stat: "waiting", tool: null });
export const EDITING_NODES: GraphNode[] = [
  N("results", "source", "Our own results", "What each reel kept"),
  N("parts", "rule", "Parts of each reel", "Opening, story, ending"),
  N("market", "source", "Market patterns", "What works for others"),
  N("gaps", "rule", "Gap finder", "Where we have posted none"),
  N("writer", "agent", "Writer", "Writes the words"),
  N("sheet", "agent", "Shot sheet", "Plans the pictures"),
  N("maker", "rule", "Maker", "Cuts and voices the reel"),
  N("checker", "rule", "Second check", "Measures before it ships"),
  N("rulebook", "store", "Rulebook", "Rules from your comments"),
  N("booker", "rule", "Booker", "Picks the slots"),
  N("poster", "rule", "Poster", "Posts at the slot"),
  N("measure", "rule", "Measure", "Reads hold after 24 hours"),
  N("ad_candidate", "person", "Ad candidate", "Your pick for an ad"),
];
export const EDITING_LINKS: GraphLink[] = [
  { from: "results", to: "parts", label: "reels" },
  { from: "parts", to: "gaps", label: "what we use" },
  { from: "market", to: "gaps", label: "what works" },
  { from: "gaps", to: "writer", label: "gaps" },
  { from: "writer", to: "sheet", label: "words" },
  { from: "sheet", to: "maker", label: "sheets" },
  { from: "maker", to: "checker", label: "new reel" },
  { from: "rulebook", to: "checker", label: "rules" },
  { from: "checker", to: "booker", label: "shipped" },
  { from: "booker", to: "poster", label: "slots" },
  { from: "poster", to: "measure", label: "posts" },
  { from: "measure", to: "ad_candidate", label: "winners" },
];

// Two rows: the making on the first, the checking, rules, posting and reading on the second.
const COL = 220;
const R2 = 170;
export const EDITING_POSITIONS: Record<string, { x: number; y: number }> = {
  results: { x: 0, y: 0 },
  parts: { x: COL, y: 0 },
  market: { x: COL * 2, y: 0 },
  gaps: { x: COL * 3, y: 0 },
  writer: { x: COL * 4, y: 0 },
  sheet: { x: COL * 5, y: 0 },
  maker: { x: COL * 6, y: 0 },
  checker: { x: 0, y: R2 },
  rulebook: { x: COL, y: R2 },
  booker: { x: COL * 2, y: R2 },
  poster: { x: COL * 3, y: R2 },
  measure: { x: COL * 4, y: R2 },
  ad_candidate: { x: COL * 5, y: R2 },
};
export const EDITING_LAYOUT = { positions: EDITING_POSITIONS, thirdRow: R2 + 150 };

// Which section each numbered step belongs to, in the order the contract lists them (read, decode, market, match, pick, rewrite, sheet, make, check, rule).

const arr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
const obj = <T extends object>(v: unknown, base: T): T => ({ ...base, ...(v && typeof v === "object" && !Array.isArray(v) ? (v as Partial<T>) : {}) });

export const EMPTY_EDITING: Editing = {
  app: "",
  totals: { posts: 0, measured: 0, above_line: 0, median_hold: null, rules: 0, gaps: 0, last_pull: null },
  pass_line: { value: null, kill: null, kind: null, channel: null },
  steps: [],
  items: [],
  matrix: { rows: [], cols: [], cells: [], note: null },
  making: { done: 0, of: 0, tools: [], items: [] },
  inspector: [],
  rules: [],
  posting: { slots: [], limits: { per_platform_per_day: null, min_hours_between: null, same_book_gap_days: null }, reads: [] },
  graph: { state: "idle", nodes: EDITING_NODES, links: EDITING_LINKS },
  trace: [],
  run: { state: "idle", started_at: null, spent_usd: 0, max_usd: 0, note: null },
};

// Whatever the engine sent, merged over the empty shape, so a thin or missing answer still draws.
export function normalizeEditing(raw: Partial<Editing> | undefined | null): Editing {
  const m: Partial<Editing> = raw && typeof raw === "object" ? raw : {};
  const g = m.graph;
  const graph = g && Array.isArray(g.nodes) && g.nodes.length > 0 ? { ...EMPTY_EDITING.graph, ...g, links: Array.isArray(g.links) ? g.links : [] } : EMPTY_EDITING.graph;
  return {
    ...EMPTY_EDITING,
    ...m,
    app: typeof m.app === "string" ? m.app : "",
    totals: obj(m.totals, EMPTY_EDITING.totals),
    pass_line: obj(m.pass_line, EMPTY_EDITING.pass_line),
    steps: arr<Editing["steps"][number]>(m.steps),
    items: arr<EditingItem>(m.items).filter((i) => i && typeof i.id === "string"),
    matrix: { ...obj(m.matrix, EMPTY_EDITING.matrix), rows: arr<string>(m.matrix?.rows), cols: arr<string>(m.matrix?.cols), cells: arr<Editing["matrix"]["cells"][number]>(m.matrix?.cells) },
    making: { ...obj(m.making, EMPTY_EDITING.making), tools: arr<Editing["making"]["tools"][number]>(m.making?.tools), items: arr<Editing["making"]["items"][number]>(m.making?.items) },
    inspector: arr<Editing["inspector"][number]>(m.inspector).map((r) => ({ ...r, checks: arr<Editing["inspector"][number]["checks"][number]>(r.checks) })),
    rules: arr<Editing["rules"][number]>(m.rules),
    posting: { slots: arr<Editing["posting"]["slots"][number]>(m.posting?.slots), limits: obj(m.posting?.limits, EMPTY_EDITING.posting.limits), reads: arr<Editing["posting"]["reads"][number]>(m.posting?.reads) },
    graph,
    trace: arr<Editing["trace"][number]>(m.trace),
    run: obj(m.run, EMPTY_EDITING.run),
  };
}

// The chart's ranges: age is on a log scale, hold from 0 to 100% in a straight line.
export const AGE_MIN = 0.7;
export const AGE_MAX = 200;
