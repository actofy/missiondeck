// A whole template tested step by step (cc/flows.py, POST /api/flows/test): what the test panel, the canvas and the built-in step map show
// while it runs. Pure: the tests run it without a page.
import type { NodeState } from "./stepmap.ts";
import type { FlowTest, PaidCall, TestRow, TestRowState } from "./types.ts";

export const CAP_WORDS: Record<string, string> = { text: "Script", vision: "Picture judge", image: "Pictures", speech: "Voice" };

// How a row runs, in words: the brief, the source decode and the booking are stand-ins in every test; the steps between are code, stand-ins
// for $0, or live.
export const RUNS_WORDS: Record<TestRow["runs"], string> = { mock: "stand-in", code: "code", live: "live", "stand-in": "stand-in · $0", "part live": "partly live" };

export type LiveChoice = { cap: string; label: string; who: string; usd: number; paid: boolean };

// What a live test may call, from the engine's check of the flow: per capability, who answers and the most it may cost in one reel. Claude
// is not a buy: it stays inside the monthly Claude limit.
export function liveChoices(calls: PaidCall[]): LiveChoice[] {
  const by = new Map<string, LiveChoice>();
  for (const c of calls) {
    const x = by.get(c.capability) ?? { cap: c.capability, label: CAP_WORDS[c.capability] ?? c.capability, who: "", usd: 0, paid: false };
    const who = `${c.provider} ${c.model}`;
    if (!x.who.split(", ").includes(who)) x.who = x.who ? `${x.who}, ${who}` : who;
    x.usd += c.calls * c.each_usd;
    x.paid ||= !!c.source;
    by.set(c.capability, x);
  }
  const order = Object.keys(CAP_WORDS);
  return [...by.values()].map((x) => ({ ...x, usd: Math.round(x.usd * 10000) / 10000 })).sort((a, b) => order.indexOf(a.cap) - order.indexOf(b.cap));
}

// The amount to accept for the chosen capabilities: their worst cost, rounded up to the cent.
export function acceptFor(choices: LiveChoice[], chosen: string[]): number {
  const usd = choices.filter((c) => chosen.includes(c.cap)).reduce((a, c) => a + c.usd, 0);
  return Math.ceil(Math.round(usd * 10000) / 100) / 100;
}

export function seconds(ms: number | undefined): string {
  if (ms == null) return "";
  const s = ms / 1000;
  return s < 60 ? `${s < 10 ? s.toFixed(1) : Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;
}

// One row's progress in a few words: "3 of 5", "done in 2.1 s", "failed".
export function rowWords(r: TestRow): string {
  if (r.state === "running") return r.items ? `running · ${r.items.done} of ${r.items.of}` : "running…";
  if (r.state === "done") return r.ms != null ? `done in ${seconds(r.ms)}` : "done";
  return { waiting: "waiting", error: "failed", stopped: "stopped", skipped: "not run" }[r.state];
}

// The test in one line, for the top of its panel.
export function testSummary(t: FlowTest): string {
  const steps = t.rows.filter((r) => r.key.startsWith("step-"));
  if (t.state === "running") {
    const now = steps.find((r) => r.state === "running");
    const done = steps.filter((r) => r.state === "done").length;
    return now ? `Step ${now.n} of ${steps.length}: ${now.label}${now.items ? ` (${now.items.done} of ${now.items.of} done)` : ""}` : `${done} of ${steps.length} steps done`;
  }
  const spent = t.mode === "live" ? ` Spent $${t.spent_usd.toFixed(2)}.` : " Nothing was spent.";
  if (t.state === "stopped") {
    const bad = steps.find((r) => r.state === "error" || r.state === "stopped");
    return `Stopped${bad ? ` at ${bad.label}` : ""}: ${t.error ?? "it did not finish"}.${spent}`.replace("..", ".");
  }
  const took = t.finished_at && t.started_at ? Date.parse(t.finished_at) - Date.parse(t.started_at) : NaN;
  const verdict = t.checked ? (t.checked.passed ? "the reel passed every check" : `the check held the reel: ${t.checked.reasons.join("; ")}`) : `it made ${t.rows.at(-1)?.makes ?? "its result"}`;
  return `Done${Number.isFinite(took) ? ` in ${seconds(took)}` : ""}: ${verdict}.${spent}`;
}

export type NodeRun = { state: TestRowState; text: string };

// Each step's state for the canvas, by its place in the flow (null for a step the test has no row for).
export function nodeRuns(t: FlowTest | null, steps: number): (NodeRun | null)[] {
  const by = new Map((t?.rows ?? []).filter((r) => r.n != null).map((r) => [r.n as number, r]));
  return Array.from({ length: steps }, (_, i) => {
    const r = by.get(i + 1);
    return r ? { state: r.state, text: rowWords(r) } : null;
  });
}

const MAP: Record<TestRowState, NodeState> = { waiting: "todo", running: "running", done: "done", error: "stopped", stopped: "stopped", skipped: "skip" };
// The built-in template's step map during a test: its unit steps in order, then booking; measuring and the result are not part of a test.
export function mapStates(t: FlowTest | null, types: string[]): (NodeState | "neutral")[] {
  if (!t) return types.map(() => "neutral");
  const steps = t.rows.filter((r) => r.n != null);
  const book = t.rows.find((r) => r.key === "book");
  let u = 0;
  return types.map((type) => {
    if (type.startsWith("unit.")) { const r = steps[u++]; return r ? MAP[r.state] : "neutral"; }
    if (type === "reels.book" && book) return MAP[book.state];
    return t.state === "running" ? "todo" : "skip";
  });
}

export type ScriptView = { hook: string; scenes: { on_screen: string; narration: string; image_prompt: string }[]; posts: { channel: string; caption: string; title?: string }[] };
// The writer's script, when a step's result is one: the hook, each scene's words, narration and picture, and a caption per channel.
export function scriptOf(out: unknown): ScriptView | null {
  if (typeof out !== "object" || out === null) return null;
  const o = out as Record<string, unknown>;
  if (typeof o.hook_text !== "string" || !Array.isArray(o.scenes)) return null;
  const str = (v: unknown) => (typeof v === "string" ? v : "");
  const scenes = o.scenes.filter((s): s is Record<string, unknown> => typeof s === "object" && s !== null)
    .map((s) => ({ on_screen: str(s.on_screen), narration: str(s.narration), image_prompt: str(s.image_prompt) }));
  const posts = (Array.isArray(o.posts) ? o.posts : []).filter((p): p is Record<string, unknown> => typeof p === "object" && p !== null)
    .map((p) => ({ channel: str(p.channel), caption: str(p.caption), ...(str(p.title) ? { title: str(p.title) } : {}) }));
  return { hook: o.hook_text, scenes, posts };
}

export const mediaKind = (path: string): "picture" | "sound" | "video" | null =>
  /\.(png|jpe?g)$/i.test(path) ? "picture" : /\.mp3$/i.test(path) ? "sound" : /\.mp4$/i.test(path) ? "video" : null;

export const tryUrl = (engineUrl: string, app: string, id: string, path: string) =>
  `${engineUrl}/media/try/${encodeURIComponent(app)}/${encodeURIComponent(id)}/${path.split("/").map(encodeURIComponent).join("/")}`;
