import type { GraphLink, GraphNode, Market, MarketItem } from "./types";

// The loop as the engine describes it, drawn before any sweep so the graph is never empty.
const N = (id: string, kind: GraphNode["kind"], title: string, sub: string, stat: string, tool: string | null = null, state: GraphNode["state"] = "idle"): GraphNode => ({ id, kind, title, sub, state, stat, tool });
export const LOOP_NODES: GraphNode[] = [
  N("own_results", "source", "Our own reels", "What we posted", "no sweep yet"),
  N("youtube", "source", "YouTube Shorts", "Official API", "no sweep yet", "YouTube Data API"),
  N("instagram", "source", "Instagram Reels", "Needs a priced card", "locked", null, "locked"),
  N("tiktok", "source", "TikTok", "Needs a priced card", "locked", null, "locked"),
  N("ad_library", "source", "Meta Ad Library", "Needs a priced card", "locked", null, "locked"),
  N("collector", "rule", "Collector", "Gathers and removes repeats", "waiting"),
  N("gate", "rule", "Outlier gate", "Keeps reels that beat their account", "waiting"),
  N("vision", "agent", "Picture reader", "Reads the opening and the title", "waiting"),
  N("extractor", "agent", "Signal extractor", "Hook, format, beats, ask", "waiting"),
  N("library", "store", "Pattern library", "Patterns with their source reels", "waiting"),
  N("scorer", "rule", "Pattern scorer", "Outlier size and number of accounts", "waiting"),
  N("approval", "person", "Your pick", "Approve, hold or reject", "waiting"),
  N("writer", "agent", "Opening writer", "Writes openings for our books", "waiting"),
  N("judge", "agent", "Judge", "Checks wording before it is kept", "off", null, "off"),
  N("maker", "rule", "Reel maker", "Builds a card from chosen parts", "waiting"),
  N("queue", "store", "Queue", "Cards waiting for your answer", "waiting"),
];
export const LOOP_LINKS: GraphLink[] = [
  ...["own_results", "youtube", "instagram", "tiktok", "ad_library"].map((from) => ({ from, to: "collector", label: null })),
  { from: "collector", to: "gate", label: "collected reels" },
  { from: "gate", to: "vision", label: "outliers kept" },
  { from: "gate", to: "extractor", label: "outliers kept" },
  { from: "vision", to: "library", label: "pictures read" },
  { from: "extractor", to: "library", label: "signals" },
  { from: "library", to: "scorer", label: "patterns" },
  { from: "scorer", to: "approval", label: "ranked patterns" },
  { from: "approval", to: "writer", label: "approved" },
  { from: "writer", to: "judge", label: "openings" },
  { from: "judge", to: "maker", label: "checked openings" },
  { from: "maker", to: "queue", label: "new card" },
];

// Fixed positions: a snake of two rows. Row one: the five sources in a tight column, collector, gate, the
// vision/extractor pair, library. Row two: scorer, approval, writer, judge, maker, queue. Ids the contract adds
// later are placed in a third row.
export const NODE_W = 164;
const COL = 220;
const ROW = 76;
const R1 = ROW * 2; // top of the single nodes in row one, centred on the sources column
const R2 = ROW * 5 + 60; // row two
export const POSITIONS: Record<string, { x: number; y: number }> = {
  own_results: { x: 0, y: 0 },
  youtube: { x: 0, y: ROW },
  instagram: { x: 0, y: ROW * 2 },
  tiktok: { x: 0, y: ROW * 3 },
  ad_library: { x: 0, y: ROW * 4 },
  collector: { x: COL, y: R1 },
  gate: { x: COL * 2, y: R1 },
  vision: { x: COL * 3, y: R1 - 56 },
  extractor: { x: COL * 3, y: R1 + 56 },
  library: { x: COL * 4, y: R1 },
  scorer: { x: 0, y: R2 },
  approval: { x: COL, y: R2 },
  writer: { x: COL * 2, y: R2 },
  judge: { x: COL * 3, y: R2 },
  maker: { x: COL * 4, y: R2 },
  queue: { x: COL * 5, y: R2 },
};
export const THIRD_ROW = R2 + ROW + 40;

export const EMPTY_MARKET: Market = {
  app: "",
  totals: { captured: 0, kept: 0, decoded: 0, accounts: 0, patterns: 0, approved: 0, median_age_days: null, gate_x: 3, last_sweep: null },
  decoding: { done: 0, of: 0, running: false },
  run: { state: "idle", started_at: null, spent_usd: 0, max_usd: 0 },
  sources: [],
  items: [],
  accounts: [],
  graph: { state: "idle", nodes: LOOP_NODES, links: LOOP_LINKS },
  trace: [],
};

// Whatever the engine sent, merged over the empty shape, so a thin or missing answer still draws.
export function normalizeMarket(raw: Partial<Market> | undefined): Market {
  const m: Partial<Market> = raw && typeof raw === "object" ? raw : {};
  const graph = m.graph && Array.isArray(m.graph.nodes) && m.graph.nodes.length > 0 ? { ...EMPTY_MARKET.graph, ...m.graph, links: Array.isArray(m.graph.links) ? m.graph.links : [] } : EMPTY_MARKET.graph;
  return {
    ...EMPTY_MARKET,
    ...m,
    totals: { ...EMPTY_MARKET.totals, ...(m.totals ?? {}) },
    decoding: { ...EMPTY_MARKET.decoding, ...(m.decoding ?? {}) },
    run: { ...EMPTY_MARKET.run, ...(m.run ?? {}) },
    sources: Array.isArray(m.sources) ? m.sources : [],
    items: Array.isArray(m.items) ? m.items : [],
    accounts: Array.isArray(m.accounts) ? m.accounts : [],
    trace: Array.isArray(m.trace) ? m.trace : [],
    graph,
  };
}

export const VERDICT = {
  strong: { text: "strong signal", cls: "text-green" },
  study: { text: "worth studying", cls: "text-amber" },
  ordinary: { text: "ordinary", cls: "text-muted" },
} as const;

export function readout(i: MarketItem, fmt: { compact: (n: number) => string; times: (n: number) => string }): string {
  const bits: string[] = [];
  bits.push(i.outlier !== null ? `It got ${fmt.times(i.outlier)} the account's usual views` : "The account's usual views are not known");
  if (i.rank !== null && i.of !== null) bits.push(`ranks #${i.rank} of ${i.of} in its search`);
  if (i.views_per_day !== null && i.age_days !== null) bits.push(`gathers ${fmt.compact(i.views_per_day)} views a day over ${Math.max(1, Math.round(i.age_days))} days`);
  return `${bits.length > 2 ? `${bits.slice(0, -1).join(", ")} and ${bits[bits.length - 1]}` : bits.join(" and ")}.`;
}

// True when the page asks for less motion; a stable snapshot for useSyncExternalStore.
export const REDUCED_QUERY = "(prefers-reduced-motion: reduce)";

// How a refused "make a card" reads: 409 with "no free slot" means the lane is full, any other 409 means the review held it back.
export const failKind = (status: number, message: string): "full" | "held" | "error" => (status === 409 ? (/^no free slot/i.test(message) ? "full" : "held") : "error");
