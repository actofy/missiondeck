import { nameOf } from "./runs.ts";
import type { FlowStep, Template } from "./types";

// Where the Queue screen is, from its address. Templates has three places:
//   #templates                 the overview: your templates, your blocks, the built-in flows
//   #t-<key>                   a built-in template's page (its flow, run settings, versions, connections, cards)
//   #t-recipe:<id>             one of your templates, open in the editor
//   #build, #build/<block>     the editor with the template in progress (and a block open beside it)
// #blocks and #blocks/<id>, the old Blocks tab, open the editor the same way. #history[/<id>], #m_<id>, or anything else is the cards.
export type Edit = { open: string | null; block: string | null }; // open: the saved template to load; null keeps the one in progress
export type Route = { view: "cards" | "templates" | "history"; tpl: string | null; card: string | null; edit?: Edit };

export const OWN = "recipe:"; // a template you built goes by recipe:<id> in its family, as the engine names it (cc/pipelines.py key_of)
export const OWN_RUNNER = "reels.recipe"; // the built-in template every template you build runs on (cc/recipes.py CUSTOM): its run settings are theirs

export function parseHash(raw: string): Route {
  let h = raw.replace(/^#/, "");
  try { h = decodeURIComponent(h); } catch { /* keep the raw text */ }
  if (h === "history" || h.startsWith("history/")) return { view: "history", tpl: null, card: h.slice(8) || null };
  if (h === "templates") return { view: "templates", tpl: null, card: null };
  for (const at of ["build", "blocks"]) {
    if (h === at || h.startsWith(`${at}/`)) return { view: "templates", tpl: null, card: null, edit: { open: null, block: h.slice(at.length + 1) || null } };
  }
  if (h.startsWith(`t-${OWN}`) && h.length > 2 + OWN.length) return { view: "templates", tpl: null, card: null, edit: { open: h.slice(2 + OWN.length), block: null } };
  if (h.startsWith("t-") && h.length > 2) return { view: "templates", tpl: h.slice(2), card: null };
  if (h.startsWith("m_")) return { view: "cards", tpl: null, card: h };
  return { view: "cards", tpl: null, card: null };
}

export const tplHash = (key: string) => `#t-${encodeURIComponent(key)}`;
export const ownHash = (id: string) => `#t-${OWN}${encodeURIComponent(id)}`; // one of your templates, in the editor
export const buildHash = (block?: string | null) => (block ? `#build/${encodeURIComponent(block)}` : "#build"); // the template in progress

// The key a template or a card goes by. Older engines send only `template` (same text).
export const keyOf = (t: Pick<Template, "id" | "key">) => t.key || t.id;
export const nameFor = (t: Pick<Template, "id" | "key" | "name">) => t.name || nameOf(keyOf(t));

type Chip = { key: string | null; text: string; title: string };
// The chip on a card: "reels.daily · v1", "reels.daily (matched)", or "no template".
export function chipOf(c: { template?: string | null; template_key?: string | null; template_version?: number | null; template_inferred?: boolean }): Chip {
  const key = c.template_key || c.template || null;
  if (!key) return { key: null, text: "no template", title: "This card is not tied to a template." };
  if (c.template_inferred) return { key, text: `${key} (matched)`, title: key === "decision"
    ? "This card was matched to Decision from its lane or saved question." : `This card was matched to ${key} from its steps.` };
  return { key, text: c.template_version ? `${key} · v${c.template_version}` : key, title: `Runs on template ${key}${c.template_version ? `, version ${c.template_version}` : ""}. Open it.` };
}

export type FlowRow = { n: number; type: string; step: string; what: string; code: string | null; when: string; role: string; model: string; connections: string[]; stops: string };

// The flow in run order, as table rows. Falls back to the step list when the engine has not sent `flow`.
export function flowRows(t: Template, short: (type: string) => string = nameOf): FlowRow[] {
  const flow: FlowStep[] = t.flow ?? t.steps.map((s, i) => ({ order: i + 1, type: s }));
  const names = new Map(t.connections.map((c) => [c.id, c.name]));
  const defaults = new Map(t.roles.map((r) => [r.role, r.default]));
  return [...flow].sort((a, b) => a.order - b.order).map((f, i) => {
    const roles = (f.roles ?? []).map((r) => (typeof r === "string" ? { role: r, model: undefined } : r));
    const role = roles.map((r) => r.role).join(", ");
    const model = roles.map((r) => t.settings.models[r.role] ?? r.model ?? defaults.get(r.role) ?? "").filter(Boolean).join(", ");
    const c = f.code;
    return {
      n: f.order || i + 1,
      type: f.type,
      step: f.label || short(f.type),
      what: f.what ?? "",
      code: c ? `${c.file}${c.line ? `:${c.line}` : ""}${c.function ? ` ${c.function}()` : ""}` : null,
      when: f.when ?? "",
      role,
      model,
      connections: (f.connections ?? []).map((x) => (typeof x === "string" ? names.get(x) ?? x : x.name ?? x.id ?? "")).filter(Boolean),
      stops: typeof f.stops_for_you === "string" ? f.stops_for_you : f.stops_for_you === true ? "Stops for you" : "",
    };
  });
}
