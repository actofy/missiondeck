import { sourceArea } from "./tile.ts";
import { ACTION_OPS, type Action, type ActionOp, type Card, type Need, type Phase, type Queue, type Result } from "./types.ts";

// The board's columns, left to right. A stalled card stays in Running.
export type Col = "you" | "ready" | "running" | "blocked" | "results" | "done" | "answered" | "closed";
type StageDefinition<Id extends string> = { id: Id; title: string; description: string; empty: string };
export const IDEAS_STAGE: StageDefinition<"ideas"> = {
  id: "ideas", title: "Ideas", description: "Proposals to consider for the queue.", empty: "No ideas yet.",
};
export const COLS: StageDefinition<Col>[] = [
  { id: "you", title: "Needs review", description: "Waiting for your approval or input.", empty: "Nothing needs you right now." },
  { id: "ready", title: "Queued", description: "Approved and waiting for a worker.", empty: "No jobs are waiting for a worker." },
  { id: "running", title: "Running", description: "A worker has started the task.", empty: "Nothing is running." },
  { id: "blocked", title: "Blocked", description: "Work is paused until an issue is resolved.", empty: "Nothing is blocked." },
  { id: "results", title: "Measuring", description: "Waiting for results to come in.", empty: "No runs are waiting for a measurement." },
  { id: "done", title: "Completed", description: "Tasks with finished runs.", empty: "No completed runs on the board." },
  { id: "answered", title: "Answered", description: "Questions with a recorded answer.", empty: "No recorded answers on the board." },
  { id: "closed", title: "Closed", description: "Stopped or archived tasks.", empty: "No other closed cards on the board." },
];

const OUTCOMES: ReadonlySet<Col> = new Set(["done", "answered", "closed"]);
export const ACTIVE_COLS = COLS.filter(stage => !OUTCOMES.has(stage.id));
export const OUTCOME_COLS = COLS.filter(stage => OUTCOMES.has(stage.id));

export type Placed = { card: Card; phase: Phase; need: Need | null; why: string | null; bucket: "waiting" | "running" | "paused" | "results" };

// A card as the engine placed it: its phase and what it needs, from the list it came in.
export const place = (card: Card, bucket: Placed["bucket"]): Placed => ({ card, phase: card.phase, need: card.need, why: card.phase_why ?? null, bucket });

// The one table of phase words is the board's columns: a card's pill says what its column says. A stalled card sits in Running, but its pill says so.
export function phasePill(phase: string, o: { silent?: boolean; release?: boolean; col?: Col | "idea" } = {}): { cls: string; text: string } {
  const ph = phase === "waiting" ? "you" : phase; // an older word for the same thing
  const word = ph === "stalled" ? "Stalled" : ph === "idea" ? "Idea" : COLS.find((c) => c.id === (o.col ?? ph))?.title ?? ph.charAt(0).toUpperCase() + ph.slice(1);
  if (ph === "running") return o.silent ? { cls: "gate", text: "! Silent" } : { cls: "run", text: `● ${word}` };
  if (ph === "you" || ph === "blocked" || ph === "stalled") return { cls: "gate", text: ph === "you" && o.release ? "Review release" : `! ${word}` };
  if (ph === "done") return o.col && o.col !== "done" ? { cls: "", text: word } : { cls: "ok", text: `✓ ${word}` };
  return { cls: "", text: `○ ${word}` };
}

export const colOf = (p: Phase): Col | "idea" => (p === "stalled" ? "running" : p === "idea" ? "idea" : p);

// The worker phase alone cannot tell a finished run from an answer or a stopped card.
export function columnFor(p: Placed): Col | "idea" {
  if (p.phase !== "done") return colOf(p.phase);
  const c = p.card;
  if (c.status && c.status !== "done") return "closed";
  if (!c.steps.length && (c.question || c.lane === "decision")) return "answered";
  if (!c.steps.length || c.pipeline === null || (c.pipeline && !c.pipeline.steps.some(s => s.state === "done"))) return "closed";
  return "done";
}

export type BoardStage = Col | "ideas" | "all";
export function boardStageForHash(hash: string): BoardStage {
  const h = hash.replace(/^#/, "").replace(/^stage\//, "");
  if (h === "waiting" || h === "later" || h === "set-aside") return "you";
  return h === "ideas" || COLS.some(c => c.id === h) ? h as BoardStage : "all";
}

// Every card once, in its column. Decisions come first in "you"; set-aside ("later") cards are returned apart.
export function group(q: Queue, isDecision: (c: Card) => boolean): { cols: Record<Col, Placed[]>; aside: Placed[] } {
  const cols: Record<Col, Placed[]> = { you: [], ready: [], running: [], blocked: [], results: [], done: [], answered: [], closed: [] };
  const aside: Placed[] = [];
  const seen = new Set<string>();
  const add = (c: Card, bucket: Placed["bucket"]) => {
    if (seen.has(c.id)) return;
    seen.add(c.id);
    const p = place(c, bucket);
    if (bucket === "waiting" && c.later) return void aside.push(p);
    const col = columnFor(p);
    if (col !== "idea") cols[col].push(p);
  };
  q.waiting.forEach((c) => add(c, "waiting"));
  q.paused.forEach((c) => add(c, "paused"));
  q.running.forEach((c) => add(c, "running"));
  q.results.forEach((c: Result) => add(c, "results"));
  cols.you.sort((a, b) => Number(isDecision(b.card)) - Number(isDecision(a.card)));
  for (const list of [...Object.values(cols), aside]) list.sort(pinnedFirst); // stable: the order above holds among pinned and among the rest
  return { cols, aside };
}

// Pinned cards lead their column, the one pinned last on top.
const pinnedFirst = (a: Placed, b: Placed) => (b.card.pinned_at ?? "").localeCompare(a.card.pinned_at ?? "");

// The board's "From" filter: where each card came from (its brief's source area).
export const NO_SOURCE = "Not recorded";
export const sourceOf = (c: Card): string => sourceArea(c) ?? NO_SOURCE;
const LISTS = ["waiting", "paused", "running", "results"] as const;

// Every source on the board once, with how many cards came from it: the most first, "Not recorded" last.
export function sourceCounts(q: Queue): { name: string; count: number }[] {
  const seen = new Set<string>();
  const counts = new Map<string, number>();
  for (const k of LISTS) for (const c of q[k] as Card[]) {
    if (seen.has(c.id)) continue;
    seen.add(c.id);
    counts.set(sourceOf(c), (counts.get(sourceOf(c)) ?? 0) + 1);
  }
  return [...counts].map(([name, count]) => ({ name, count }))
    .sort((a, b) => Number(a.name === NO_SOURCE) - Number(b.name === NO_SOURCE) || b.count - a.count || a.name.localeCompare(b.name));
}

// The queue as the board shows it: pins changed here but not yet read back from the engine laid over, then only the chosen source and, if asked, only pinned cards.
export function narrow(q: Queue, o: { source?: string | null; pinnedOnly?: boolean; pins?: Record<string, string | null> } = {}): Queue {
  const pins = o.pins ?? {};
  const keep = (c: Card) => (!o.source || sourceOf(c) === o.source) && (!o.pinnedOnly || !!c.pinned_at);
  const pick = <T extends Card>(list: T[]): T[] => list.map((c) => (c.id in pins ? { ...c, pinned_at: pins[c.id] } : c)).filter(keep);
  return { ...q, waiting: pick(q.waiting), paused: pick(q.paused), running: pick(q.running), results: pick(q.results as Result[]) };
}

export function findCard(q: Queue | undefined, id: string | null): Placed | null {
  if (!q || !id) return null;
  for (const bucket of ["waiting", "paused", "running", "results"] as const) {
    const c = (q[bucket] as Card[]).find((x) => x.id === id);
    if (c) return place(c, bucket);
  }
  return null;
}

// "live", "silent 40 s" or "at rest": what a heartbeat age means.
export function beat(seconds: number | null | undefined, working: boolean): { text: string; live: boolean } {
  if (seconds == null || !working) return { text: "at rest", live: false };
  const s = Math.max(0, Math.round(seconds));
  return s < 15 ? { text: "live", live: true } : { text: `silent ${s < 120 ? `${s} s` : `${Math.floor(s / 60)} min`}`, live: false };
}

// New trace lines after the ones held, oldest first; a repeat id is dropped.
export function mergeEvents<T extends { id: number }>(held: T[], more: T[], limit = 600): T[] {
  const last = held.length ? held[held.length - 1].id : 0;
  const out = more.length ? [...held, ...more.filter((e) => e.id > last)] : held;
  return out.length > limit ? out.slice(out.length - limit) : out;
}

// How the engine begins the pause reason of a card that waits for the owner (cc/states.py). Match with startsWith; "preview" is the whole reason.
export const PAUSE = { preview: "preview", review: "review: ", look: "look: ", handoff: "needs a Claude session: " } as const;

// How the Turn panel lays out the engine's list of actions: plain buttons in one row, Stop last, and the rest as forms below. Nothing listed, nothing drawn; an op this UI does not know is dropped.
const BUTTON_OPS: ReadonlySet<ActionOp> = new Set(["go", "retry", "resume", "merged", "answer", "approve", "agent_version", "cursor_edits", "clear_hold", "scout"]);
export function controls(actions: Action[] | undefined): { buttons: Action[]; forms: Action[]; stop: Action | null } {
  const list = (actions ?? []).filter((a) => (ACTION_OPS as readonly string[]).includes(a.op));
  return { buttons: list.filter((a) => BUTTON_OPS.has(a.op)), forms: list.filter((a) => a.op !== "stop" && !BUTTON_OPS.has(a.op)), stop: list.find((a) => a.op === "stop") ?? null };
}
