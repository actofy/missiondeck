// The Market's lanes (engine: cc/market_lanes.py, GET /api/v1/market/lanes): each lane, its last run and suggestion, its prices and its cards.
// Pure: the screen (components/market/Lanes.tsx) and the tests read these.

export type LaneSource = "youtube" | "instagram" | "tiktok" | "ad_library";
export type LaneState = "ready" | "running" | "waiting" | "locked";
export type MakeRef = { kind: "gap" | "pattern" | "reel"; ref: string };

export type LaneCard = {
  id: string; kind: "find" | "idea"; source_kind: "reel" | "pattern" | "gap"; ref: string; run_id: string; created_at: string; best: boolean;
  title: string | null; angle: string | null; why: string | null; thumb: string | null; url: string | null; account: string | null; platform: string | null;
  views: number | null; outlier: number | null; hook_type: string | null; format: string | null; opening: string | null; pattern: string | null;
  pattern_status: string | null; expired: boolean; make: MakeRef | null;
};

export type LaneRun = {
  kind: "stored" | "live" | "paid"; state: "running" | "waiting" | "done" | "stopped"; started_at: string; finished_at: string | null;
  found: number; added: number; spent_usd: number; mission_id: string | null; note: string | null;
};

export type Lane = {
  id: string; name: string; source: LaneSource; phrases: string[]; paid: boolean; state: LaneState; note: string | null;
  last_run: LaneRun | null; last_suggest: { started_at: string; spent_usd: number; note: string | null } | null; runs: number;
  price: { run_max_usd: number; run_free: boolean; suggest_max_usd: number };
  counts: { cards: number; finds: number; ideas: number; decoded: number }; cards: LaneCard[];
};

export type Lanes = { app: string; lanes: Lane[]; error: string | null; running: string | null };

export const EMPTY_LANES: Lanes = { app: "", lanes: [], error: null, running: null };

export function normalizeLanes(raw: unknown): Lanes {
  const r = (raw && typeof raw === "object" ? raw : {}) as Partial<Lanes>;
  return {
    app: typeof r.app === "string" ? r.app : "",
    lanes: Array.isArray(r.lanes) ? r.lanes.filter((l): l is Lane => !!l && typeof l.id === "string" && Array.isArray(l.cards)) : [],
    error: typeof r.error === "string" ? r.error : null,
    running: typeof r.running === "string" ? r.running : null,
  };
}

export const SOURCE_NAMES: Record<LaneSource, string> = { youtube: "YouTube", instagram: "Instagram", tiktok: "TikTok", ad_library: "Meta Ad Library" };

/** "YouTube · 2 phrases", "Instagram · paid". */
export function sourceLine(l: Pick<Lane, "source" | "phrases" | "paid">): string {
  const name = SOURCE_NAMES[l.source] ?? l.source;
  return l.paid ? `${name} · paid` : `${name} · ${l.phrases.length} phrase${l.phrases.length === 1 ? "" : "s"}`;
}

/** "just now", "5 min ago", "2 h ago", "yesterday", "4 days ago", else the date. */
export function ago(iso: string, now: number = Date.now()): string {
  const s = Math.max(0, (now - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  const d = Math.floor(s / 86400);
  if (d === 1) return "yesterday";
  if (d < 14) return `${d} days ago`;
  return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(new Date(iso));
}

/** The lane's one status line: "Running now", "Waiting for your yes in the Queue", "Last run 2 h ago", "Never run live". */
export function runLine(l: Lane, now: number = Date.now()): string {
  if (l.state === "running") return "Running now";
  if (l.state === "waiting") return "Waiting for your yes in the Queue";
  const r = l.last_run;
  if (!r || r.kind === "stored") return "Never run live";
  const at = ago(r.finished_at ?? r.started_at, now);
  return r.state === "stopped" ? `Last run stopped ${at}` : `Last run ${at}`;
}

/** What Run live costs, said before the click. */
export function runPrice(l: Lane): string {
  const cap = `$${l.price.run_max_usd.toFixed(2)}`;
  return l.paid ? `A priced card for ${SOURCE_NAMES[l.source]}, at most ${cap}, waits for your yes in the Queue.`
    : `Searching YouTube is free. Reading the new reels stops before ${cap}.`;
}

export const suggestPrice = (l: Lane) => `One model call, at most $${l.price.suggest_max_usd.toFixed(2)}.`;

/** Whether Suggest has anything to read: decoded finds. */
export const canSuggest = (l: Lane) => l.counts.decoded > 0 && l.state !== "running";

/** A card's short readout: "9.2× · 120K views" for a find, "Pattern · question" for an idea. */
export function cardMeta(c: LaneCard, fmt: { compact: (n: number) => string; times: (n: number) => string }): string {
  if (c.kind === "idea") return [c.source_kind === "gap" ? "Gap" : c.source_kind === "pattern" ? "Pattern" : "One reel", c.hook_type, c.format].filter(Boolean).join(" · ");
  return [typeof c.outlier === "number" ? fmt.times(c.outlier) : null, typeof c.views === "number" ? `${fmt.compact(c.views)} views` : null, c.expired ? "details expired" : null]
    .filter(Boolean).join(" · ") || (c.platform ?? "");
}
