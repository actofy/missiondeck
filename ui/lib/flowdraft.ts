// The flow being built in the studio, as one value. Every change is an action, so a change can be undone, the draft can be kept across a reload,
// and the tests can run it. Each step has a key that stays with it while it is moved, so the canvas can keep where its node was dragged to.
import { bodyOf } from "./pipeline.ts";
import type { BlockInfo, FlowIn, FlowStepIn, Recipe, UnitInfo } from "./types.ts";

export type Kind = "reel" | "part";
export type Draft = {
  flow: FlowIn;
  keys: string[]; // one per step, in step order
  next: number; // the number the next key takes
  editing: string | null; // the saved template or part this is a new version of
  rev: number; // goes up with every change to the flow, so a check or rehearsal of an older flow is not shown for this one
};
export type Preset = { note: string; kind: Kind; book: boolean; steps: string[] };
export type DraftAction =
  | { type: "blank"; kind: Kind }
  | { type: "preset"; preset: Preset }
  | { type: "open"; recipe: Recipe }
  | { type: "meta"; patch: Partial<Pick<FlowIn, "name" | "note" | "kind" | "book">> }
  | { type: "add"; unit: string; version?: number }
  | { type: "step"; key: string; step: FlowStepIn }
  | { type: "move"; key: string; by: number }
  | { type: "remove"; key: string }
  | { type: "saved"; id: string };

const keysFor = (n: number, from: number) => Array.from({ length: n }, (_, i) => `s${from + i}`);
const load = (d: Draft, flow: FlowIn, editing: string | null): Draft =>
  ({ flow, keys: keysFor(flow.steps.length, d.next), next: d.next + flow.steps.length, editing, rev: d.rev + 1 });

export const blankDraft = (kind: Kind = "reel"): Draft => ({ flow: { name: "", note: "", kind, book: false, steps: [] }, keys: [], next: 1, editing: null, rev: 0 });
export const nextKey = (d: Draft) => `s${d.next}`; // the key an added step will get
export const recipeFlow = (r: Recipe): FlowIn =>
  ({ name: r.name, note: r.note ?? "", kind: r.kind, book: r.book, steps: r.steps.map((s) => ({ ...s, params: { ...(s.params ?? {}) } })) });

export function draftReducer(d: Draft, a: DraftAction): Draft {
  const steps = d.flow.steps;
  const at = "key" in a ? d.keys.indexOf(a.key) : -1;
  switch (a.type) {
    case "blank": return load(d, blankDraft(a.kind).flow, null);
    case "preset": return load(d, { name: "", note: a.preset.note, kind: a.preset.kind, book: a.preset.book, steps: a.preset.steps.map((unit) => ({ unit, params: {} })) }, null);
    case "open": return load(d, recipeFlow(a.recipe), a.recipe.id);
    case "meta": {
      const flow = { ...d.flow, ...a.patch };
      if (flow.kind === "part") flow.book = false; // a part books nothing
      return { ...d, flow, rev: d.rev + 1 };
    }
    case "add": {
      const step: FlowStepIn = { unit: a.unit, ...(a.version ? { version: a.version } : {}), params: {} };
      return { ...d, flow: { ...d.flow, steps: [...steps, step] }, keys: [...d.keys, nextKey(d)], next: d.next + 1, rev: d.rev + 1 };
    }
    case "step":
      return at < 0 ? d : { ...d, flow: { ...d.flow, steps: steps.map((s, i) => (i === at ? a.step : s)) }, rev: d.rev + 1 };
    case "move": {
      const to = at + a.by;
      if (at < 0 || to < 0 || to >= steps.length) return d;
      const swap = <T>(xs: T[]) => { const out = [...xs]; [out[at], out[to]] = [out[to], out[at]]; return out; };
      return { ...d, flow: { ...d.flow, steps: swap(steps) }, keys: swap(d.keys), rev: d.rev + 1 };
    }
    case "remove":
      return at < 0 ? d : { ...d, flow: { ...d.flow, steps: steps.filter((_, i) => i !== at) }, keys: d.keys.filter((_, i) => i !== at), rev: d.rev + 1 };
    case "saved": return { ...d, editing: a.id };
  }
}

// The draft with the steps it went through, so a change can be taken back. Typing in one field is one step back, not one per letter.
export type History = { past: Draft[]; now: Draft; tag: string | null };
export type HistoryAction = DraftAction | { type: "undo" };
const PAST = 40;
const tagOf = (a: DraftAction) => (a.type === "meta" ? `meta:${Object.keys(a.patch).sort().join(",")}` : a.type === "step" ? `step:${a.key}` : null);

export const startHistory = (now: Draft = blankDraft()): History => ({ past: [], now, tag: null });
export function historyReducer(h: History, a: HistoryAction): History {
  if (a.type === "undo") {
    const back = h.past[h.past.length - 1];
    return back ? { past: h.past.slice(0, -1), now: { ...back, next: h.now.next, rev: h.now.rev + 1 }, tag: null } : h;
  }
  const now = draftReducer(h.now, a);
  if (now === h.now) return h;
  if (a.type === "saved") return { ...h, now };
  const tag = tagOf(a);
  return tag && tag === h.tag ? { ...h, now } : { past: [...h.past, h.now].slice(-PAST), now, tag };
}

// The draft as it is kept between visits, and read back: only its flow and what it is a version of. Anything that is not a flow reads as nothing.
export const keepDraft = (d: Draft): string => JSON.stringify({ flow: d.flow, editing: d.editing });
export function readDraft(raw: string | null): Draft | null {
  try {
    const x = JSON.parse(raw ?? "null") as { flow?: Partial<FlowIn>; editing?: unknown } | null;
    const f = x?.flow;
    if (!f || typeof f.name !== "string" || !Array.isArray(f.steps) || f.steps.length > 32) return null;
    if (!f.steps.every((s) => s && typeof s === "object" && typeof s.unit === "string")) return null;
    const flow: FlowIn = { name: f.name, note: typeof f.note === "string" ? f.note : "", kind: f.kind === "part" ? "part" : "reel", book: f.book === true,
      steps: f.steps.map((s) => ({ ...s, params: s.params && typeof s.params === "object" ? { ...s.params } : {} })) };
    return load(blankDraft(), flow, typeof x?.editing === "string" ? x.editing : null);
  } catch {
    return null;
  }
}

// Where the draft stands, for the Templates overview and the editor's header: nothing in it yet, a template that was never saved, one of the
// saved ones as it was saved, or one of them changed since. Compared as they would be sent, so a default typed back in is not a change.
export type DraftState = { state: "empty" | "new" | "saved" | "edited"; saved?: Recipe };
export function draftState(d: Draft, recipes: Recipe[], units: UnitInfo[], blocks: BlockInfo[] = []): DraftState {
  const saved = d.editing ? recipes.find((r) => r.id === d.editing) : undefined;
  if (!saved) return { state: d.flow.steps.length || d.flow.name.trim() ? "new" : "empty" };
  const byUnit = new Map(units.map((u) => [u.name, u]));
  const same = JSON.stringify(bodyOf(d.flow, byUnit, blocks)) === JSON.stringify(bodyOf(recipeFlow(saved), byUnit, blocks));
  return { state: same ? "saved" : "edited", saved };
}
