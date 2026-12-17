// The Whiteboard (GET /api/v1/whiteboard): the posting engine as a team of agents. Types and the pure rules the screen draws by.

export type AgentState = "stuck" | "needs_you" | "held" | "working" | "queued" | "failed" | "done" | "idle";
export type PauseKind = "approval" | "check" | "cap" | "stop";
export type WbSource = { slug: string; state: "live" | "stale" | "idle" | "missing" | string; age_hours: number | null; words?: string | null };
export const SOURCE_WORD: Record<string, string> = { live: "Live", stale: "Stale", idle: "Not scheduled", missing: "Missing" };
export type WbLine = { kind: string; text: string; at: string };
export type WbCard = { mission_id: string | null; title: string; state: string; step: string };
export type WbWork = WbCard & { job_id: string; started_at: string | null; heartbeat_s: number | null; stalled: boolean; line: WbLine | null };
export type WbAgent = {
  id: string; name: string; stage: string; role: string; steps: string[]; state: AgentState;
  working: WbWork[]; queued: number; later: number; paused: number; held_n: number; held: (WbCard & { kind: PauseKind; why: string | null }) | null;
  done_24h: number; failed_24h: number; spent_24h_usd: number;
  last: { title: string; mission_id: string | null; step: string; status: string; at: string } | null;
  cards: WbCard[]; more_cards: number;
  phase?: boolean; note?: string; // a phase of one run, free rules or a design library: not a job step (the lane boards)
};
type LogLine = { at: string; kind?: string; step: string | null; agent: string | null; text?: string; status?: string; mission_id?: string | null };
// ---- one whiteboard per lane ---------------------------------------------------------------------------------------------
export const BOARD_IDS = ["posting", "search", "store", "cpp"] as const;
export type BoardId = (typeof BOARD_IDS)[number];
export type WbBoardTab = { id: BoardId; title: string; sub: string; working: number; needs_you: number; stuck: boolean; last_at: string | null; quiet: boolean };
export type LaneStat = { label: string; value: string | number; tip: string };
export type LaneRow = { text: string; meta: string | null; state?: string; url?: string; mission_id?: string; href?: string };
export type LanePanel = { id: string; title: string; kind: "rows" | "log" | "stats"; empty: string; href: string | null; rows?: LaneRow[]; lines?: { at: string; title: string; text: string }[]; items?: LaneStat[] };
export type LaneParts = {
  inputs: { id: string; label: string; state: string; note: string | null }[] | null;
  tools: string[]; engine_line: string;
  context: { title: string; items: LaneStat[]; href: string }[] | null;
  outlet: { title: string; lines: LaneRow[] } | null;
  status: { cmd: string; rows: LaneStat[] } | null;
  pauses: { text: string; on: boolean; small: string }[] | null;
  actions: { op: string; label: string; cost: string }[];
  link: { href: string; label: string } | null;
  rails: { left: LanePanel[]; right: LanePanel[] } | null;
};

// The board in the address (?board=search). Anything else is the Posting board.
export function boardFrom(search: string): BoardId {
  const b = new URLSearchParams(search).get("board");
  return (BOARD_IDS as readonly string[]).includes(b ?? "") ? (b as BoardId) : "posting";
}
export const boardHref = (id: BoardId) => (id === "posting" ? "/whiteboard" : `/whiteboard?board=${id}`);

// A tab's one-line state, loudest first.
export function tabWord(t: WbBoardTab): string {
  if (t.stuck) return "stuck";
  if (t.needs_you) return `${t.needs_you} need${t.needs_you === 1 ? "s" : ""} you`;
  if (t.working) return `${t.working} working`;
  return t.quiet ? "quiet" : "idle";
}

export type Whiteboard = Partial<LaneParts> & {
  board?: { id: BoardId; title: string; sub: string; engine: string; check: string | null };
  boards?: WbBoardTab[] | null;
  app: string; at: string; stop: boolean; window_h: number; running_cards: number;
  worker: { on: boolean; heartbeat_s: number | null; job_id: string | null };
  agents: WbAgent[];
  stages: { id: string; n: number; title: string; agents: string[] }[];
  roles: { id: string; name: string; agents: string[] }[];
  sources: WbSource[] | null;
  // The cards on this board that wait for the owner, and how many wait in the lanes it does not draw.
  needs_you?: { count: number; items: { id: string; title: string; need: string | null; verb: string; why: string | null; days_waiting: number; step: string | null }[]; other_lanes: number } | null;
  channels: { id: string; route: string | null }[] | null;
  today: { scripts_written: number; pictures_drawn: number; reels_checked: number; posts_out: number; posts_measured: number; spent_month_usd: number; cap_month_usd: number } | null;
  panels: {
    signal_log: LogLine[] | null; edit_log: LogLine[] | null;
    tokens: { hour: string; usd: number; by_provider: Record<string, number> }[] | null;
    calendar: { timezone: string; today: string; unconfirmed_after_h: number; days: CalDay[] } | null;
    views: { day: string; posts: number; measured: number; views: number | null }[] | null; installs: { day: string; installs: number; downloads?: number | null; first_opens?: number | null; source?: "asc" | "posthog" | null }[] | null;
    market: { items: number; decoded: number; heat: { day: string; decoded: number }[]; patterns: Record<string, number> } | null;
    parts: { parts: number; by_kind: Record<string, number> } | null;
    reels: { reels: number; posted: number; posts?: number; measured: number } | null;
    render_queue: { asset_id: string; mission_id: string | null; title: string; stage: string; progress: number }[] | null;
    memory: { lessons: number; rules: number; patterns: number } | null;
    lanes: { short: number; long: number; worker_on: boolean; heartbeat_s: number | null; tick_on: boolean } | null;
    render_farm: Record<string, { running: number; queued: number; done_24h: number }> | null;
  };
};
export type PostState = "posted" | "scheduled" | "confirming" | "unconfirmed" | "failed" | "removed";
export type CalDay = { day: string; posts: number; posted: number; measured: number; scheduled: number; confirming: number; unconfirmed: number; failed?: number; removed: number };
export type WbDay = {
  day: string; timezone: string; total: number; more: number; unconfirmed_after_h: number;
  posts: { post_id: string; channel: string; at: string | null; state: PostState; url: string | null; views: number | null; watch_ratio: number | null; mission_id: string | null; title: string }[];
};
export type WbCardView = {
  mission_id: string; title: string; status: string; pause_reason: string | null;
  steps: { step: string; agent: string | null; status: string; at: string }[];
  lines: { at: string; kind: string; step: string | null; agent: string | null; text: string; cost_usd: number }[];
};

// Loudest first: a stage card's tag is its loudest agent's state.
const LOUD: AgentState[] = ["stuck", "needs_you", "held", "working", "queued", "failed", "done", "idle"];
export function loudest(states: AgentState[]): AgentState {
  return LOUD.find((s) => states.includes(s)) ?? "idle";
}

export const TAG: Record<AgentState, string> = { stuck: "STUCK", needs_you: "NEEDS YOU", held: "HELD", working: "WORKING", queued: "QUEUED", failed: "FAILED", done: "DONE ✓", idle: "IDLE" };
export const STATE_WORD: Record<AgentState, string> = { stuck: "Stuck", needs_you: "Needs you", held: "Held", working: "Working", queued: "Queued", failed: "Failed today", done: "Done today", idle: "Idle" };
export const PAUSE_WORD: Record<PauseKind, string> = { approval: "Waiting for your yes", check: "Something to check", cap: "Held by a cap", stop: "Held by the stop switch" };

// The board as a whole, before any agent: what the engine and the worker allow the board to claim.
export type BoardMode = "live" | "down" | "reconnecting" | "worker_off" | "stopped";
export function boardMode(o: { failed: boolean; have: boolean; lastOkAgeS: number | null; workerOn: boolean; stop: boolean }): BoardMode {
  if (!o.have || (o.failed && (o.lastOkAgeS === null || o.lastOkAgeS > 30))) return "down";
  if (o.lastOkAgeS !== null && o.lastOkAgeS > 10) return "reconnecting";
  if (o.stop) return "stopped";
  if (!o.workerOn) return "worker_off";
  return "live";
}

// What one agent may claim under the board's mode: a stale or stopped board never shows work as live.
export function shownState(state: AgentState, mode: BoardMode): AgentState | "unknown" {
  if (mode === "down" || mode === "reconnecting") return "unknown";
  if (mode === "worker_off" && (state === "working" || state === "stuck")) return "queued";
  if (mode === "stopped" && (state === "working" || state === "stuck" || state === "queued")) return "held";
  return state;
}

// A robot's look: moving when it works, amber when it waits for you, red when stuck, asleep when it has nothing, seated when the stop switch is on.
export type Mood = "on" | "you" | "stuck" | "sleep" | "ready" | "paused";
export function mood(state: AgentState | "unknown", stop: boolean): Mood {
  if (stop || state === "held") return "paused";
  if (state === "unknown") return "sleep";
  return state === "working" ? "on" : state === "needs_you" ? "you" : state === "stuck" || state === "failed" ? "stuck" : state === "idle" ? "sleep" : "ready";
}

// A calendar cell's look: the loudest thing on the day. Removed posts alone leave the day plain.
export type CellLook = "none" | "posted" | "measuring" | "scheduled" | "confirming" | "unconfirmed" | "failed" | "removed";
export function cellLook(d: CalDay): CellLook {
  if (d.failed) return "failed";
  if (d.unconfirmed) return "unconfirmed";
  if (d.posted) return d.measured < d.posted ? "measuring" : "posted";
  if (d.confirming) return "confirming";
  if (d.scheduled) return "scheduled";
  return d.removed ? "removed" : "none";
}
export const POST_WORD: Record<PostState, string> = { posted: "Posted", scheduled: "Scheduled", confirming: "Sent to Postiz · confirming", unconfirmed: "Not confirmed", failed: "Failed", removed: "Removed" };

// Card ids on an agent's path for one card: from the agents list (what is live now) and the card's own steps (what it already passed).
export function tracePath(agents: WbAgent[], missionId: string | null, card: WbCardView | null): Set<string> {
  const out = traceAgents(agents, missionId);
  if (card && card.mission_id === missionId) for (const s of card.steps) if (s.agent) out.add(s.agent);
  return out;
}

// Every agent that has touched this card: at work on it, holding it, queued with it, or last finished it.
function traceAgents(agents: WbAgent[], missionId: string | null): Set<string> {
  const out = new Set<string>();
  if (!missionId) return out;
  for (const a of agents) {
    const ids = [...a.working, ...a.cards].map((c) => c.mission_id).concat(a.held?.mission_id ?? null, a.last?.mission_id ?? null);
    if (ids.includes(missionId)) out.add(a.id);
  }
  return out;
}

// The scale that fits a board into a view, never larger than 1 and never so small it cannot be read at all.
export function fitScale(boardW: number, boardH: number, viewW: number, viewH: number | null, min = 0.3): number {
  if (boardW <= 0 || boardH <= 0) return 1;
  const s = Math.min(viewW / boardW, viewH ? viewH / boardH : Infinity, 1);
  return Math.max(min, Math.round(s * 1000) / 1000);
}

// The scale and scroll that centre one rectangle (in board pixels) in the view, filling at most 80% of it.
export function zoomTo(r: { x: number; y: number; w: number; h: number }, viewW: number, viewH: number, max = 1.6) {
  const s = Math.min(max, (viewW * 0.8) / r.w, (viewH * 0.8) / r.h);
  return { scale: Math.round(s * 1000) / 1000, left: Math.max(0, (r.x + r.w / 2) * s - viewW / 2), top: Math.max(0, (r.y + r.h / 2) * s - viewH / 2) };
}

export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}m`;
}

export function since(iso: string | null | undefined, now: number): number {
  if (!iso) return 0;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? 0 : Math.max(0, (now - t) / 1000);
}

export function ago(iso: string | null | undefined, now: number): string {
  if (!iso) return "";
  const s = since(iso, now);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export const hoursWord = (h: number | null | undefined) => (h === null || h === undefined ? "live" : h < 1 ? "now" : `${Math.round(h)}h`);

// Heights for a small bar chart, as shares of the tallest bar (a flat zero row stays flat).
export function bars(values: number[]): number[] {
  const top = Math.max(0, ...values);
  return values.map((v) => (top > 0 ? Math.round((Math.max(0, v) / top) * 100) : 0));
}

// A heatmap cell's level, 0 (none) to 4 (the busiest day).
export function heat(v: number, top: number): number {
  if (v <= 0 || top <= 0) return 0;
  return Math.min(4, Math.max(1, Math.ceil((v / top) * 4)));
}

// Speech bubbles: the newest ledger lines that were not on the board last time, one per agent, newest first.
export function freshLines(prev: LogLine[] | null | undefined, next: LogLine[] | null | undefined): Map<string, string> {
  const seen = new Set((prev ?? []).map((l) => `${l.at}|${l.step}|${l.text ?? l.status}`));
  const out = new Map<string, string>();
  if (!prev) return out; // the first read is history, not news
  for (const l of next ?? []) {
    const k = `${l.at}|${l.step}|${l.text ?? l.status}`;
    if (!seen.has(k) && l.agent && !out.has(l.agent)) out.set(l.agent, (l.text || l.status || "").slice(0, 60));
  }
  return out;
}

// A small coloured tile for a source, channel or tool: letters on a colour, never the brand's own artwork.
const GLYPHS: Record<string, [string, string]> = {
  revenuecat: ["#f25a5a", "RC"], purchases: ["#e0a43a", "$"], stripe: ["#635bff", "S"], "posthog-app": ["#f5c02b", "PH"], "posthog-web": ["#f0b429", "PW"],
  experiments: ["#6b5cf6", "Ex"], sentry: ["#362d59", "Se"], "asc-reports": ["#1a8cff", "A"], "asc-api": ["#1673d6", "A"], "apple-ads": ["#5a5a64", "Ad"],
  "meta-ads": ["#0a7cff", "∞"], "post-results": ["#3fae6e", "↗"], "search-console": ["#4285f4", "G"],
  youtube: ["#e62117", "▶"], instagram: ["linear-gradient(135deg,#f9a03f,#d62f75 55%,#7a3cc4)", "◎"], tiktok: ["#111", "♪"], facebook: ["#1877f2", "f"], pinterest: ["#e60023", "P"],
  anthropic: ["#d97757", "✳"], claude: ["#d97757", "✳"], openai: ["#111", "◍"], cartesia: ["#222", "C"], postiz: ["#7c3aed", "P"], langfuse: ["#0f766e", "LF"],
  gemini: ["#4b7bec", "G"], veo: ["#3c4043", "V"], apify: ["#97d700", "Ap"], elevenlabs: ["#000", "11"],
};
export function glyph(id: string): [string, string] {
  return GLYPHS[id] ?? ["#7a7d88", id.slice(0, 2).toUpperCase()];
}

// "projects/demo/command-center/market-decode.md" → "/market-decode"
export const promptPath = (name: string) => `/${name.split("/").pop()?.replace(/\.md$/, "") ?? name}`;

// A shown state changes only after the new one has held for `holdMs`, so a step that ends just as the next starts does not flap.
// `pending` remembers each agent's candidate and since when; a new agent shows its state at once.
export const HOLD_MS = 3000;
export function settle(shown: Record<string, AgentState>, agents: { id: string; state: AgentState }[], pending: Record<string, { state: AgentState; at: number }>, now: number, holdMs = HOLD_MS): Record<string, AgentState> {
  let next = shown;
  for (const a of agents) {
    const cur = shown[a.id];
    if (cur === undefined) {
      next = { ...next, [a.id]: a.state };
      continue;
    }
    if (cur === a.state) {
      delete pending[a.id];
      continue;
    }
    const p = pending[a.id];
    if (!p || p.state !== a.state) pending[a.id] = { state: a.state, at: now };
    else if (now - p.at >= holdMs) {
      next = { ...next, [a.id]: a.state };
      delete pending[a.id];
    }
  }
  return next;
}

// The date a calendar cell opens, read from and written to the address: #day=YYYY-MM-DD.
export const DAY_HASH = /^#day=(\d{4}-\d{2}-\d{2})$/;
export const dayFromHash = (hash: string) => DAY_HASH.exec(hash)?.[1] ?? null;

// ---- full control: one panel for every part ---------------------------------------------------------------------------
// What a click opens. The hash keeps it across a reload: #agent=, #day=, #source=, #card=, #part=kind or #part=kind:key.
export type Open = { k: "agent"; id: string } | { k: "day"; day: string } | { k: "source"; slug: string } | { k: "card"; id: string } | { k: "part"; kind: string; key: string | null };
const OPEN_KIND = /^[a-z_]{2,20}$/;
const OPEN_KEY = /^[A-Za-z0-9_.:-]{1,40}$/;
export function openFromAttr(v: string | undefined | null): Open | null {
  if (!v) return null;
  const [k, ...rest] = v.split(":");
  const val = rest.join(":");
  if (k === "agent" && /^[a-z_]{2,30}$/.test(val)) return { k, id: val };
  if (k === "day" && /^\d{4}-\d{2}-\d{2}$/.test(val)) return { k, day: val };
  if (k === "source" && /^[a-z0-9-]{2,40}$/.test(val)) return { k, slug: val };
  if (k === "card" && /^m_[0-9a-f]{10}$/.test(val)) return { k, id: val };
  if (k === "part") {
    const [kind, ...key] = val.split(":");
    const kk = key.join(":") || null;
    if (OPEN_KIND.test(kind) && (kk === null || OPEN_KEY.test(kk))) return { k, kind, key: kk };
  }
  return null;
}
export const openAttr = (o: Open): string =>
  o.k === "agent" ? `agent:${o.id}` : o.k === "day" ? `day:${o.day}` : o.k === "source" ? `source:${o.slug}` : o.k === "card" ? `card:${o.id}` : `part:${o.kind}${o.key ? `:${o.key}` : ""}`;
export function openFromHash(hash: string): Open | null {
  const m = /^#(agent|day|source|card|part)=(.+)$/.exec(hash);
  return m ? openFromAttr(`${m[1]}:${decodeURIComponent(m[2])}`) : null;
}
export const openHash = (o: Open | null): string => {
  if (!o) return "";
  const [k, ...rest] = openAttr(o).split(":");
  return `#${k}=${rest.join(":")}`;
};
export const sameOpen = (a: Open | null, b: Open | null) => (a && b ? openAttr(a) === openAttr(b) : a === b);

export type PartRow = { text: string; meta: string | null; mission_id?: string; url?: string; agent?: string; state?: string; provider?: string };
export type PartAction = { op: string; label: string; cost: string };
export type KeyOrigin = { name: string; kind: "key" | "file"; what: string; origin: "env" | "board" | "none"; saved_at: string | null; can_save: boolean; testable: boolean };
export type WbPart = {
  kind: string; key: string | null; title: string; sub: string | null; note: string | null;
  stats: { label: string; value: string | number }[]; sections: { title: string; empty: string; rows: PartRow[] }[]; actions: PartAction[];
  provider?: string; cap_usd?: number | null; key_info?: KeyOrigin | null;
};
export type WbSourceView = { slug: string; state: string; words: string | null; age_hours: number | null; last_fetch: string | null; newest_day: string | null; missing_key: string | null; key: KeyOrigin | null };
export type KeyTest = { name: string; state: "ok" | "refused" | "unreachable" | "no_test" | "missing"; note: string };

// The first run: nothing has ever run in this workspace, so the board shows a checklist in place of grey panels.
export function firstRun(wb: Whiteboard): boolean {
  const r = wb.panels.reels;
  return !!r && r.reels === 0 && r.posted === 0 && wb.agents.every((a) => a.state === "idle" && !a.last) && wb.running_cards === 0;
}

// Who should hear about it when the tab is in the background: a card newly waiting for you, or an agent newly stuck.
export function alertsFor(before: { turn: number; stuck: Set<string> } | null, turn: number, agents: WbAgent[]): string[] {
  if (!before) return [];
  const out: string[] = [];
  if (turn > before.turn) out.push(`${turn - before.turn} more card${turn - before.turn === 1 ? "" : "s"} need${turn - before.turn === 1 ? "s" : ""} you.`);
  for (const a of agents) if (a.state === "stuck" && !before.stuck.has(a.id)) out.push(`${a.name} is stuck.`);
  return out;
}
