// A flow as a graph, the way the studio draws it: every step is a node, wired to the step that makes what it reads. The wires are worked out,
// never drawn by hand: a step reads types and each type is made once, so there is only one way to wire a flow. Pure, so the tests run it.
import { blockAt, BLOCK, checkFlow, LIST, PART, resolveStep, type BlockAt, type FlowChecked, type Resolved } from "./pipeline.ts";
import type { BlockInfo, FlowIn, FlowStepIn, PartInfo, UnitInfo } from "./types.ts";

export const START = "start";
export const END = "end";
// One wire: `data` is what travels on it. A wire from the start carries what the flow is given (the brief, a part's inputs); the wire to the end
// carries what leaves it (a checked reel, or what a part hands back). An optional wire is a read the step makes only when the data is there.
export type Wire = { from: number | typeof START; to: number | typeof END; data: string[]; optional: boolean };
export type FlowGraph = {
  check: FlowChecked;
  wires: Wire[];
  layers: number[]; // each step's column: 1 is the first after the start
  rows: number[]; // its place among the steps of its column, from 0
  sizes: number[]; // how many steps each column holds (column 0 is the start)
  given: string[][]; // what each step takes from the start
  end: { from: number; data: string } | null; // the step whose result leaves the flow
};

export function flowGraph(flow: FlowIn, units: UnitInfo[], parts: PartInfo[] = [], blocks: BlockInfo[] = []): FlowGraph {
  const check = checkFlow(flow, units, parts, blocks);
  const kind = flow.kind ?? "reel";
  const byUnit = new Map(units.map((u) => [u.name, u]));
  const start = new Set(kind === "reel" ? ["brief"] : check.inputs);
  const maker = new Map<string, number>();
  const wires: Wire[] = [];
  const layers: number[] = [];
  const given: string[][] = [];
  flow.steps.forEach((st, i) => {
    const r = st.unit.startsWith(PART) ? null : resolveStep(st, blocks);
    const u = r && typeof r === "object" ? byUnit.get(r.unit) : undefined;
    const needs = check.needs[i] ?? [];
    const fe = check.repeats[i];
    const maybe = (u?.uses ?? []).map((x) => (fe ? LIST[x] ?? x : x)).filter((x) => maker.has(x) && !needs.includes(x));
    let layer = 0;
    for (const [data, optional] of [...needs.map((d) => [d, false] as const), ...maybe.map((d) => [d, true] as const)]) {
      const from = maker.get(data);
      if (from === undefined) continue;
      wires.push({ from, to: i, data: [data], optional });
      layer = Math.max(layer, layers[from] + 1);
    }
    const fromStart = needs.filter((d) => start.has(d) && !maker.has(d));
    const unmet = needs.some((d) => !start.has(d) && !maker.has(d)); // it reads what no step before it makes: a problem the checks name
    given.push(fromStart);
    if (!layer && fromStart.length && !unmet) {
      wires.push({ from: START, to: i, data: fromStart, optional: false });
      layer = 1;
    }
    const after = (layers[i - 1] ?? 0) + 1; // a step that is not fully fed sits after the step before it, where it was added
    layers.push(unmet ? Math.max(layer, after) : layer || after);
    const out = check.outs[i];
    if (out) maker.set(out, i);
  });
  const sizes: number[] = [1];
  const rows = layers.map((l) => {
    sizes[l] = (sizes[l] ?? 0) + 1;
    return sizes[l] - 1;
  });
  for (let l = 0; l < sizes.length; l++) sizes[l] ??= 0;
  const last = check.outs.findLastIndex((o) => o !== null);
  const done = kind === "reel" ? maker.get("checked") : last >= 0 ? last : undefined;
  const end = done === undefined ? null : { from: done, data: check.outs[done] as string };
  if (end) wires.push({ from: end.from, to: END, data: [end.data], optional: false });
  return { check, wires, layers, rows, sizes, given, end };
}

// ---- where the nodes sit, and how the wires run -----------------------------------------------------------------------------------------

// The columns run left to right and wrap into bands, like lines of text, so a long flow stays readable in the space it has. A column's steps
// are stacked around its band's middle line. Positions are a node's left edge and its middle.
export const COL = 292; // from one column's left edge to the next
export const ROW = 136; // the room one stacked step takes
export const NODE = 236; // a step node's width
const LANE = 16; // between two wires in one channel
const PAD = 16; // between a band and the first wire under it
const GAP = 30; // between two bands with no wire between them
const MARGIN = 44; // between the first column and the first wire that runs down the left side
const INSET = 14; // how far before its target a routed wire comes down; the next one into the same step comes down a little earlier
export type XY = { x: number; y: number };
// How a wire runs when it is not a plain curve between neighbours: out of its step, down the gap beside it into the channel under its band
// (`y`), along it, and up or down the gap before its target. A wire to a band further down first runs out to the left side (`x`), down it, and
// back along the channel above its target (`y2`). `inset` is how far before its target it leaves the channel, so two wires into one step do
// not share a line. Null is the plain curve.
export type Route = { y: number; x: number | null; y2: number | null; inset: number } | null;
export type Placed = { start: XY; steps: XY[]; end: XY | null; routes: Route[]; width: number; height: number };
type Shape = Pick<FlowGraph, "layers" | "rows" | "sizes" | "end" | "wires">;

export function place(g: Shape, per = 99): Placed {
  const wrap = Math.max(per, 2);
  const layerOf = (n: number | typeof START | typeof END) => (n === START ? 0 : n === END ? g.sizes.length : g.layers[n]);
  const bandOf = (l: number) => Math.floor(l / wrap);
  const columns = g.sizes.length + (g.end ? 1 : 0);
  const bands = bandOf(columns - 1) + 1;
  const tall: number[] = Array(bands).fill(1);
  g.sizes.forEach((n, l) => { tall[bandOf(l)] = Math.max(tall[bandOf(l)], n); });
  // every wire that is not a curve between neighbours takes a lane of its own in each channel it runs along, and on the left side
  const lanes: number[] = Array(bands).fill(0);
  const into = new Map<number | typeof END, number>();
  let sides = 0;
  const plan = g.wires.map((w) => {
    const [a, z] = [layerOf(w.from), layerOf(w.to)];
    const [k, b] = [bandOf(a), bandOf(z)];
    if (k === b && z - a === 1) return null;
    const nth = into.get(w.to) ?? 0;
    into.set(w.to, nth + 1);
    return { k, b, nth, lane: lanes[k]++, ...(b > k + 1 ? { side: sides++, lane2: lanes[b - 1]++ } : {}) };
  });
  const middle: number[] = [];
  const channel: number[] = []; // the first lane under each band
  let y = 0;
  for (let b = 0; b < bands; b++) {
    const h = tall[b] * ROW;
    middle.push(y + h / 2);
    channel.push(y + h + PAD);
    y += h + (lanes[b] ? PAD * 2 + (lanes[b] - 1) * LANE : b === bands - 1 ? 0 : GAP);
  }
  const at = (l: number, row: number, n: number): XY => ({ x: (l % wrap) * COL, y: middle[bandOf(l)] + (row - (n - 1) / 2) * ROW });
  const routes: Route[] = plan.map((p) => p && {
    y: channel[p.k] + p.lane * LANE, inset: INSET + Math.min(p.nth, 3) * 9,
    x: p.side === undefined ? null : -MARGIN - p.side * LANE, y2: p.lane2 === undefined ? null : channel[p.b - 1] + p.lane2 * LANE,
  });
  return {
    start: at(0, 0, 1), steps: g.layers.map((l, i) => at(l, g.rows[i], g.sizes[l])), end: g.end ? at(g.sizes.length, 0, 1) : null, routes,
    width: (Math.min(columns, wrap) - 1) * COL + NODE + (sides ? MARGIN + (sides - 1) * LANE : 0), height: y,
  };
}

// How many columns a band should hold so the flow is as large as it can be in this much room: the choice that needs the least zooming out.
// A band more has to be clearly better, since fewer bands read more easily, and a last band of one lone column counts against a choice.
export function bestPer(g: Shape, width: number, height: number): number {
  const columns = g.sizes.length + (g.end ? 1 : 0);
  let best = { per: columns, score: 0 };
  for (let per = Math.max(columns, 3); per >= 3; per--) {
    const p = place(g, per);
    const zoom = Math.min(1, width / p.width, height / Math.max(p.height, ROW));
    const score = columns > per && columns % per === 1 ? zoom * 0.7 : zoom;
    if (score > best.score + 0.04) best = { per, score };
  }
  return best.per;
}

// What one step is, for its node and its inspector: its unit (through its block, when it is a block step), its part, and what it runs with.
export type StepFacts = {
  title: string;
  unit: UnitInfo | null;
  part: PartInfo | null;
  block: BlockAt | null;
  resolved: Resolved | null;
  error: string | null; // why it cannot be resolved: no such block, a version on a unit step
  doer: string; // who does the work: "openai · gpt-image-2", "code", "part"
  kind: string; // what kind of work, for its icon: a capability, "code", "part" or "unknown"
  group: string | null;
  changed: number; // how many settings differ from what it starts from (its unit's defaults, or its block's settings)
};
export function stepFacts(step: FlowStepIn, units: Map<string, UnitInfo>, parts: PartInfo[] = [], blocks: BlockInfo[] = []): StepFacts {
  if (step.unit.startsWith(PART)) {
    const part = parts.find((p) => `${PART}${p.id}` === step.unit) ?? null;
    return { title: step.name?.trim() || part?.name || step.unit, unit: null, part, block: null, resolved: null, error: part ? null : "There is no such part in this workspace.",
      doer: part ? `part · ${part.steps.length} step${part.steps.length === 1 ? "" : "s"}` : "part", kind: part ? "part" : "unknown", group: null, changed: 0 };
  }
  const r = resolveStep(step, blocks);
  const resolved = typeof r === "object" ? r : null;
  const fallback = step.unit.startsWith(BLOCK) ? blockAt(blocks, step.unit.slice(BLOCK.length)) : null; // the block, when only its version is gone
  const unit = units.get(resolved?.unit ?? fallback?.unit ?? step.unit) ?? null;
  const block = resolved?.block ?? null;
  const pick = resolved?.model ?? null;
  const provider = pick?.provider ?? unit?.choices[0]?.provider ?? "";
  const model = (pick?.model ?? unit?.choices.find((c) => c.provider === provider)?.models[0] ?? "").replace(/^[a-z]+:/, "");
  const own = unit ? Object.entries(step.params ?? {}).filter(([k, v]) => unit.defaults[k] !== v).length : 0;
  return {
    title: step.name?.trim() || block?.name || unit?.label || step.unit, unit, part: null, block, resolved, error: typeof r === "string" ? r : unit ? null : `There is no unit '${step.unit}'.`,
    doer: unit ? (unit.capability ? [provider, model].filter(Boolean).join(" · ") : "code") : "unknown", kind: unit ? unit.capability ?? "code" : "unknown", group: unit?.group ?? null,
    changed: block ? resolved?.changed.length ?? 0 : own,
  };
}
