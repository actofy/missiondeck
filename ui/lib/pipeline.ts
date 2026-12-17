// Reel templates built from units: the checks the builder shows while the owner builds, the settings form, and a card's step states.
// Pure, so the tests run it. The engine checks everything again (cc/flows.py `plan`); this only says it sooner, in the same words.
import type { BlockInfo, BlockVersion, FlowIn, FlowStepIn, IoStep, ModelPick, PartInfo, ReelBrief, SettingSchema, StepRun, UnitInfo } from "./types.ts";

export type Problem = { at: number | null; text: string }; // at: the step's place in the flow, null for the flow as a whole

export type Field = {
  key: string;
  label: string;
  kind: "int" | "number" | "bool" | "choice" | "text";
  min?: number;
  max?: number;
  options?: string[];
  long?: boolean; // a text that needs a box, not a line
  pattern?: string;
  dflt: unknown;
};

export const ITEM: Record<string, string> = { scenes: "scene", visuals: "visual", voices: "voice", clips: "clip" }; // a list and the item it holds
export const LIST: Record<string, string> = Object.fromEntries(Object.entries(ITEM).map(([l, i]) => [i, l]));
export const MAX_STEPS = 16;

// One form field per param, from the unit's JSON schema.
export function fieldsOf(u: Pick<UnitInfo, "params" | "defaults">): Field[] {
  return Object.entries(u.params).map(([key, s]) => {
    const base = { key, label: s.description || s.title || key.replace(/_/g, " "), dflt: u.defaults[key] ?? s.default };
    if (s.enum) return { ...base, kind: "choice", options: s.enum.map(String) };
    if (s.type === "integer") return { ...base, kind: "int", min: s.minimum, max: s.maximum };
    if (s.type === "number") return { ...base, kind: "number", min: s.minimum, max: s.maximum };
    if (s.type === "boolean") return { ...base, kind: "bool" };
    return { ...base, kind: "text", long: (s.maxLength ?? 0) > 80, pattern: s.pattern, min: s.minLength, max: s.maxLength };
  });
}

function settingProblem(v: unknown, s: SettingSchema, f: Field): string | null {
  if (f.kind === "bool") return typeof v === "boolean" ? null : "must be on or off";
  if (f.kind === "choice") return f.options?.includes(String(v)) ? null : `must be one of ${f.options?.join(", ")}`;
  if (f.kind === "int" || f.kind === "number") {
    if (typeof v !== "number" || !Number.isFinite(v) || (f.kind === "int" && !Number.isInteger(v))) return f.kind === "int" ? "must be a whole number" : "must be a number";
    if (s.minimum !== undefined && v < s.minimum) return `must be at least ${s.minimum}`;
    if (s.maximum !== undefined && v > s.maximum) return `must be at most ${s.maximum}`;
    return null;
  }
  if (typeof v !== "string") return "must be text";
  if (s.minLength !== undefined && v.length < s.minLength) return `must be at least ${s.minLength} characters`;
  if (s.maxLength !== undefined && v.length > s.maxLength) return `must be at most ${s.maxLength} characters`;
  if (s.pattern && !new RegExp(s.pattern).test(v)) return "is not in the right form";
  return null;
}

// What is wrong with one step's params, in plain words ("Scenes in the reel must be at most 8").
export function settingProblems(settings: Record<string, unknown>, u: Pick<UnitInfo, "params" | "defaults">): string[] {
  const fields = new Map(fieldsOf(u).map((f) => [f.key, f]));
  const out: string[] = [];
  for (const [k, v] of Object.entries(settings)) {
    const f = fields.get(k);
    if (!f) { out.push(`${k} is not a setting of this unit`); continue; }
    const p = settingProblem(v, u.params[k], f);
    if (p) out.push(`${f.label} ${p}`);
  }
  return out;
}

export const BLOCK = "block:";
export const PART = "part:";
export type BlockAt = BlockVersion & { id: string; unit: string; newest: number; archived: boolean };

// One version of a block: the one asked for, else its newest. Null when there is no such block or version.
export function blockAt(blocks: BlockInfo[], id: string, version?: number | null): BlockAt | null {
  const b = blocks.find((x) => x.id === id);
  if (!b) return null;
  const v = version === undefined || version === null || version === b.version ? b : b.history.find((h) => h.version === version);
  return v ? { version: v.version, name: v.name, note: v.note, tags: v.tags, params: v.params, model: v.model, candidates: v.candidates, judge: v.judge,
    created_at: v.created_at, id: b.id, unit: b.unit, newest: b.version, archived: b.archived } : null;
}

// What a step runs with, as the engine's plan() works it out: a block step is its unit with the block's settings and the step's own over them
// (a step that asks for one candidate leaves the block's judge out). `changed` lists what the step changed from its block.
export type Resolved = { unit: string; params: Record<string, unknown>; model: ModelPick | null; candidates: number; judge: ModelPick | null; block: BlockAt | null; changed: string[] };
export function resolveStep(step: FlowStepIn, blocks: BlockInfo[] = []): Resolved | string {
  const own = step.params ?? {};
  if (!step.unit.startsWith(BLOCK)) {
    if (step.version !== undefined && step.version !== null) return "only a block step is pinned to a version.";
    return { unit: step.unit, params: own, model: step.model ?? null, candidates: step.candidates ?? 1, judge: step.judge ?? null, block: null, changed: [] };
  }
  const id = step.unit.slice(BLOCK.length);
  const b = blockAt(blocks, id, step.version);
  if (!b) return `there is no block '${id}'${step.version ? ` version ${step.version}` : ""} in this workspace.`;
  const candidates = step.candidates ?? b.candidates;
  const changed = [...Object.keys(own).sort(), ...(["model", "candidates", "judge"] as const).filter((k) => step[k] !== undefined && step[k] !== null)];
  return { unit: b.unit, params: { ...b.params, ...own }, model: step.model ?? b.model, candidates, judge: step.judge ?? (candidates > 1 ? b.judge : null), block: b, changed };
}

// What one step reads, makes and adds to the reel's data: a unit's own contract, or a part's (its inputs and its last step's result).
type Shape = { label: string; reads: string[]; makes: string; per: "item" | "reel"; judge: string | null; capability: string | null; part: boolean };
function shapeOf(step: FlowStepIn, units: Map<string, UnitInfo>, parts: Map<string, PartInfo>, r: Resolved | null): Shape | string {
  if (step.unit.startsWith("part:")) {
    const p = parts.get(step.unit.slice(5));
    if (!p || p.archived) return `there is no part '${step.unit.slice(5)}' in this workspace.`;
    if (!p.ok || !p.makes) return `the part ${p.name} no longer checks: ${p.problem ?? "open it and fix it"}.`;
    return { label: p.name, reads: p.inputs ?? [], makes: p.makes, per: p.makes in LIST ? "item" : "reel", judge: null, capability: null, part: true };
  }
  const u = units.get(r?.unit ?? step.unit);
  if (!u) return `there is no unit '${r?.unit ?? step.unit}'.`;
  return { label: step.name?.trim() || r?.block?.name || u.label, reads: [...u.reads], makes: u.makes, per: u.per, judge: u.judge, capability: u.capability, part: false };
}

// The same checks as the engine's plan(): every read is made earlier (or is the item being repeated over), each thing is made once, params fit,
// a judge only with candidates, a reel flow ends in a checked video, a part holds no part. Returns each step's result type too, for the canvas.
// `needs` lists what each step asked for, by the name it goes by in the flow (a list when the step repeats), so the studio can wire the steps.
export type FlowChecked = { problems: Problem[]; outs: (string | null)[]; repeats: (string | null)[]; inputs: string[]; needs: string[][] };
export function checkFlow(flow: FlowIn, units: UnitInfo[], parts: PartInfo[] = [], blocks: BlockInfo[] = []): FlowChecked {
  const kind = flow.kind ?? "reel";
  const byUnit = new Map(units.map((u) => [u.name, u]));
  const byPart = new Map(parts.map((p) => [p.id, p]));
  const problems: Problem[] = [];
  const outs: (string | null)[] = [];
  const repeats: (string | null)[] = [];
  const have = new Set(kind === "reel" ? ["brief"] : []);
  const made = new Map<string, number>();
  const inputs: string[] = [];
  const needs: string[][] = [];
  if (flow.steps.length === 0) return { problems: [{ at: null, text: "A template needs at least one step." }], outs, repeats, inputs, needs };
  if (flow.steps.length > MAX_STEPS) problems.push({ at: null, text: `A template has at most ${MAX_STEPS} steps.` });
  flow.steps.forEach((st, i) => {
    const where = `Step ${i + 1}`;
    outs.push(null);
    repeats.push(null);
    needs.push([]);
    const r = st.unit.startsWith(PART) ? null : resolveStep(st, blocks);
    if (typeof r === "string") return void problems.push({ at: i, text: `${where}: ${r}` });
    const sh = shapeOf(st, byUnit, byPart, r);
    if (typeof sh === "string") return void problems.push({ at: i, text: `${where}: ${sh}` });
    if (sh.part && kind === "part") return void problems.push({ at: i, text: `${where}: a part cannot hold another part. Add its steps instead.` });
    const u = r ? byUnit.get(r.unit) : undefined;
    if (u && r) for (const p of settingProblems(r.params, u)) problems.push({ at: i, text: `${where} (${sh.label}): ${p}.` });
    if (u && r && !u.capability && r.model) problems.push({ at: i, text: `${where} (${sh.label}): this unit is code and calls no model.` });
    const n = r?.candidates ?? st.candidates ?? 1;
    if (n > 1 && !sh.judge) problems.push({ at: i, text: `${where} (${sh.label}): only a unit with a judge can make several candidates.` });
    if (n <= 1 && (r?.judge ?? st.judge)) problems.push({ at: i, text: `${where} (${sh.label}): a judge needs 2 to 4 candidates to pick from.` });
    const need = (t: string) => {
      if (!needs[i].includes(t)) needs[i].push(t);
      if (have.has(t)) return true;
      if (kind === "part" && !made.has(t)) { inputs.push(t); have.add(t); return true; }
      const makers = [...new Set(units.filter((x) => x.makes === t || LIST[x.makes] === t).map((x) => x.label))].sort();
      problems.push({ at: i, text: `${where}: ${sh.label} needs ${t}, which no step before it makes.${makers.length ? ` Put ${makers.join(" or ")} before it.` : ""}` });
      return false;
    };
    let fe = st.for_each ?? null;
    if (sh.per === "reel" && fe) return void problems.push({ at: i, text: `${where}: ${sh.label} makes one ${sh.makes} for the whole reel, so it cannot repeat for each item.` });
    if (sh.per === "item" && !fe && kind === "reel") {
      fe = sh.reads.map((r) => LIST[r]).find(Boolean) ?? null;
      if (!fe) return void problems.push({ at: i, text: `${where}: ${sh.label} works on one item; say which list it repeats over.` });
    }
    let result = sh.makes;
    if (fe) {
      if (!(fe in ITEM)) return void problems.push({ at: i, text: `${where}: ${fe} is not a list.` });
      need(fe);
      for (const r of sh.reads) if (r !== ITEM[fe]) need(LIST[r] ?? r);
      result = LIST[sh.makes] ?? sh.makes;
    } else {
      for (const r of sh.reads) need(r);
    }
    repeats[i] = fe;
    if (made.has(result)) return void problems.push({ at: i, text: `${where}: ${result} is already made by step ${made.get(result)}. A flow makes each thing once: remove one.` });
    made.set(result, i + 1);
    have.add(result);
    outs[i] = result;
  });
  if (kind === "reel") {
    if (!made.has("video")) problems.push({ at: null, text: "The flow never makes a video: add Join the reel (stitch) after the scene clips." });
    else if (!made.has("checked")) problems.push({ at: null, text: "Nothing is checked: add Check before booking after the video." });
  } else if (flow.book) problems.push({ at: null, text: "A part does not book posts; the reel flow that uses it does." });
  const at = flow.steps.findIndex((x) => { const r = x.unit.startsWith(PART) ? null : resolveStep(x, blocks); return typeof r === "object" && r?.unit === "stitch"; });
  const sr = at >= 0 ? resolveStep(flow.steps[at], blocks) : null;
  const sp = sr && typeof sr === "object" ? { ...(byUnit.get("stitch")?.defaults ?? {}), ...sr.params } : null;
  if (sp && typeof sp.min_s === "number" && typeof sp.max_s === "number" && sp.min_s >= sp.max_s)
    problems.push({ at, text: "Join the reel: the shortest reel must be shorter than the longest." });
  return { problems, outs, repeats, inputs, needs };
}

// A step's params with every default the owner did not change left out, so a saved template carries only what was chosen.
export function changedParams(params: Record<string, unknown>, u: Pick<UnitInfo, "defaults">): Record<string, unknown> {
  return Object.fromEntries(Object.entries(params).filter(([k, v]) => u.defaults[k] !== v));
}

// What gets sent: params only where they differ from what the step starts from (the unit's defaults, or its block's settings over them), and
// only the choices that were made. A block step keeps the version it is pinned to.
export function bodyOf(flow: FlowIn, byUnit: Map<string, UnitInfo>, blocks: BlockInfo[] = []): FlowIn {
  return { ...flow, name: flow.name.trim(), steps: flow.steps.map((s) => {
    const name = s.name?.trim() ? { name: s.name.trim() } : {};
    const fe = s.for_each ? { for_each: s.for_each } : {};
    if (s.unit.startsWith(BLOCK)) {
      const b = blockAt(blocks, s.unit.slice(BLOCK.length), s.version);
      const base = { ...(b ? byUnit.get(b.unit)?.defaults : {}), ...(b?.params ?? {}) };
      const n = s.candidates ?? b?.candidates ?? 1;
      const out: FlowStepIn = { unit: s.unit, ...(s.version ? { version: s.version } : {}), ...name, params: changedParams(s.params ?? {}, { defaults: base }), ...fe };
      if (s.model?.provider) out.model = s.model;
      if (s.candidates !== undefined && s.candidates !== b?.candidates) out.candidates = s.candidates;
      if (n > 1 && (s.judge?.model || s.judge?.provider)) out.judge = s.judge;
      return out;
    }
    const u = byUnit.get(s.unit);
    const out: FlowStepIn = { unit: s.unit, ...name, params: u ? changedParams(s.params ?? {}, u) : {}, ...fe };
    if (s.model?.provider) out.model = s.model;
    if ((s.candidates ?? 1) > 1) { out.candidates = s.candidates; if (s.judge?.model || s.judge?.provider) out.judge = s.judge; }
    return out;
  }) };
}

// Only what the owner changed, so the engine's brief keeps every field the form did not touch.
export function briefChanges(before: ReelBrief, after: ReelBrief): Partial<ReelBrief> {
  const out: Partial<ReelBrief> = {};
  for (const k of Object.keys(after) as (keyof ReelBrief)[]) {
    const a = before[k];
    const b = after[k];
    const same = Array.isArray(a) && Array.isArray(b) ? a.length === b.length && a.every((x, i) => x === b[i]) : a === b;
    if (!same) (out as Record<string, unknown>)[k] = b;
  }
  return out;
}

export type StepState = "done" | "running" | "failed" | "paused" | "queued" | "waiting" | "canceled";

// A step's state on a card: its newest run's, or waiting when it has not run.
export function stepState(s: IoStep): StepState {
  const last: StepRun | undefined = s.runs[s.runs.length - 1];
  if (!last) return "waiting";
  if (last.status === "done") return "done";
  if (last.status === "running") return "running";
  if (last.status === "failed") return "failed";
  if (last.status === "paused") return "paused";
  if (last.status === "canceled") return "canceled";
  return last.error ? "failed" : "queued";
}

// What a step costs, by who answers it: code is free, Claude stays inside the card's Claude limit, a paid source inside the card's quote for it.
export function costWords(capability: string | null | undefined, source: string | null | undefined): string {
  if (!capability) return "No cost";
  if (!source) return "Inside the card's Claude limit";
  return `Inside the card's ${source === "openai" ? "OpenAI" : source === "cartesia" ? "Cartesia" : source} quote`;
}

export const DATA_WORDS: Record<string, string> = {
  brief: "Brief", source: "Source shape", script: "Script", scenes: "Scenes", visuals: "Pictures or film", voices: "Narration", clips: "Scene clips",
  video: "Video", checked: "Checked", posted: "Posted", scene: "Scene", visual: "Picture or film", voice: "Narration", clip: "Scene clip",
};

// A value from a job's input or output, as text to read: short strings as they are, everything else as indented JSON.
export function show(v: unknown): string {
  if (v === null || v === undefined) return "Nothing.";
  if (typeof v === "string") return v;
  try {
    return JSON.stringify(v, null, 2);
  } catch {
    return String(v);
  }
}

// The total spend of a step's runs by provider.
export function stepSpend(s: IoStep): number {
  return s.runs.reduce((t, r) => t + Object.values(r.spend).reduce((a, b) => a + b, 0), 0);
}

// ---- the block library ---------------------------------------------------------------------------------------------------------------------

// Tags as typed ("warm, Golden light, warm") into what the engine keeps: lower case, each once, at most 6.
export function tagsOf(text: string): string[] {
  return [...new Set(text.split(",").map((t) => t.trim().toLowerCase()).filter(Boolean))].slice(0, 6);
}

const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);

// What one version of a block changed from the one before it, in the words the editor uses ("Picture quality", "the model", "tags").
export function versionChanges(before: BlockVersion | undefined, after: BlockVersion, u?: Pick<UnitInfo, "params" | "defaults">): string[] {
  if (!before) return ["first version"];
  const label = (k: string) => (u ? fieldsOf(u).find((f) => f.key === k)?.label : undefined) ?? k.replace(/_/g, " ");
  const keys = [...new Set([...Object.keys(before.params), ...Object.keys(after.params)])].sort();
  const out = [
    ...(before.name !== after.name ? [`renamed from ${before.name}`] : []),
    ...(before.note !== after.note ? ["the note"] : []),
    ...(!same(before.tags, after.tags) ? ["tags"] : []),
    ...keys.filter((k) => !same(before.params[k], after.params[k])).map(label),
    ...(!same(before.model, after.model) ? ["the model"] : []),
    ...(before.candidates !== after.candidates ? [`candidates ${before.candidates} → ${after.candidates}`] : []),
    ...(!same(before.judge, after.judge) ? ["the judge"] : []),
  ];
  return out.length ? out : ["no change"];
}

// What a block form sends: the unit, its words, and only the settings that differ from the unit's defaults.
export type BlockForm = { name: string; note: string; tags: string; params: Record<string, unknown>; model: ModelPick | null; candidates: number; judge: ModelPick | null };
export function blockBody(unit: Pick<UnitInfo, "name" | "defaults">, f: BlockForm) {
  return { unit: unit.name, name: f.name.trim(), note: f.note.trim(), tags: tagsOf(f.tags), params: changedParams(f.params, unit),
    ...(f.model?.provider ? { model: f.model } : {}), candidates: f.candidates, ...(f.candidates > 1 && f.judge?.provider ? { judge: f.judge } : {}) };
}
export function formOf(unit: Pick<UnitInfo, "defaults">, v?: BlockVersion | null): BlockForm {
  return v ? { name: v.name, note: v.note, tags: v.tags.join(", "), params: { ...unit.defaults, ...v.params }, model: v.model, candidates: v.candidates, judge: v.judge }
    : { name: "", note: "", tags: "", params: { ...unit.defaults }, model: null, candidates: 1, judge: null };
}
