import type { Need, RunEvent, RunStep, RunStepState } from "./types";

// The step map: pure parts, so the layout and the edges can be tested without a browser.
export type NodeState = "todo" | "running" | "done" | "gate" | "waiting" | "skip" | "blocked" | "stopped";

export const NODE_WORDS: Record<NodeState, string> = {
  todo: "Not started",
  running: "Running",
  done: "Done",
  gate: "Needs you",
  waiting: "Waiting",
  skip: "Canceled",
  blocked: "Stalled",
  stopped: "Failed",
};

const BASE: Record<RunStepState, NodeState> = { todo: "todo", queued: "waiting", running: "running", stalled: "blocked", done: "done", failed: "stopped", paused: "waiting", canceled: "skip" };
const OWNER_NEEDS: Need[] = ["preview", "handoff", "retry", "go", "limit", "review", "look", "review_evidence", "release"];

// One state per step. The first step that cannot move until the owner acts is amber ("gate"); the others keep their own state.
export function nodeStates(steps: Pick<RunStep, "state">[], need: Need | null, phase: string | null): NodeState[] {
  const out = steps.map((s) => BASE[s.state] ?? "todo");
  if (phase === "you" && need && OWNER_NEEDS.includes(need)) {
    const i = steps.findIndex((s) => s.state === "paused" || s.state === "queued" || s.state === "stalled" || s.state === "failed");
    if (i >= 0) out[i] = "gate";
  }
  return out;
}

export type Pos = { col: number; row: number };
// The engine runs one step at a time, so each step is its own column, left to right. (Parallel steps would share a column.)
export const layout = (n: number): Pos[] => Array.from({ length: n }, (_, i) => ({ col: i, row: 0 }));

export const NODE_W = 112; // the narrowest a column gets
export const NODE_GAP = 30;
export const mapWidth = (cols: number) => cols * NODE_W + Math.max(0, cols - 1) * NODE_GAP;

export type Rect = { x: number; y: number; w: number; h: number };
// A curved edge from the right side of one node to the left side of the next.
export function edgePath(a: Rect, b: Rect): string {
  const x1 = a.x + a.w;
  const y1 = a.y + a.h / 2;
  const x2 = b.x;
  const y2 = b.y + b.h / 2;
  const k = (x2 - x1) / 2;
  const r = (n: number) => Math.round(n * 10) / 10;
  return `M${r(x1)} ${r(y1)}C${r(x1 + k)} ${r(y1)} ${r(x2 - k)} ${r(y2)} ${r(x2)} ${r(y2)}`;
}

// An edge moves when the step it leads to runs, is green once the step before it is done and the next has started.
export function edgeClass(from: NodeState, to: NodeState): "live" | "on" | "" {
  if (to === "running") return "live";
  if ((from === "done" || from === "skip") && to !== "todo") return "on";
  return "";
}

// The worker kind of a step, from what is known about it: a step that made model calls is a Model step.
export function workerKind(type: string, events: RunEvent[]): string {
  if (/handoff/.test(type)) return "Brief";
  if (type === "agent.code") return "Agent";
  if (events.some((e) => e.kind === "model")) return "Model";
  if (/check|verify|gate/.test(type)) return "Check";
  return "Code";
}

export const stepEvents = (events: RunEvent[], type: string, job?: string) => events.filter((e) => job ? e.job_id === job : e.step === type);

// The model a step used, from its own model events (the engine writes {role, model} with each call). The last one wins.
export function modelsOf(events: RunEvent[]): string[] {
  const seen: string[] = [];
  for (const e of events) {
    if (e.kind !== "model" && e.kind !== "agent") continue;
    const d = e.data as { model?: unknown } | null;
    const legacy = e.kind === "agent" && e.step === "agent.code" ? /^Starting Claude Code \(([^)]+)\)/.exec(e.text)?.[1] : undefined;
    const m = d && typeof d.model === "string" ? d.model : legacy;
    if (m && !seen.includes(m)) seen.push(m);
  }
  return seen;
}

export const costOf = (events: RunEvent[]) => Math.round(events.reduce((a, e) => a + (e.cost_usd || 0), 0) * 10000) / 10000;
