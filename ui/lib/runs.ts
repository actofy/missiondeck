import { plural, usd } from "./format.ts";
import type { RunSettings, Template } from "./types";

// The lane a template belongs to in the list, by the start of its id.
export const LANES: { id: string; title: string; ids: RegExp }[] = [
  { id: "reels", title: "Reels and video", ids: /^(reels|youtube|studio|multiply)\b/ },
  { id: "site", title: "Site and search", ids: /^(seo|aeo|refresh|web)\b/ },
  { id: "product", title: "Product", ids: /^(product|pipeline)\b/ },
  { id: "store", title: "Store", ids: /^store/ },
  { id: "ads", title: "Ads", ids: /^(ads|pins)\b/ },
  { id: "questions", title: "Questions", ids: /^decision$/ },
  { id: "system", title: "System", ids: /./ },
];

// Lanes in order; inside each, the templates with the most cards made first.
export function groupTemplates(list: Template[]): { id: string; title: string; items: Template[] }[] {
  const out = LANES.map((l) => ({ id: l.id, title: l.title, items: [] as Template[] }));
  for (const t of list) out[LANES.findIndex((l) => l.ids.test(t.id))].items.push(t);
  for (const g of out) g.items.sort((a, b) => b.cards - a.cards || a.id.localeCompare(b.id));
  return out.filter((g) => g.items.length);
}

export const defaultPick = (list: Template[]): Template | undefined => [...list].sort((a, b) => b.cards - a.cards)[0];

export const nameOf = (id: string) => { const s = id.split(/[_.]/).join(" "); return s.charAt(0).toUpperCase() + s.slice(1); };
const money = usd;

// What a change to the settings means, in words. Empty when nothing changed.
export function changeWords(from: RunSettings, to: RunSettings, models: Record<string, string> = {}): string[] {
  const out: string[] = [];
  if (from.show_me_first !== to.show_me_first) out.push(to.show_me_first ? "You will see each card before it posts." : "Cards post without showing you first.");
  for (const s of to.ask_before) if (!from.ask_before.includes(s)) out.push(`It stops and asks before ${s}.`);
  for (const s of from.ask_before) if (!to.ask_before.includes(s)) out.push(`It no longer asks before ${s}.`);
  if (!!from.agent !== !!to.agent) out.push(to.agent ? "The agent writes the code and ends in a draft PR. Merging stays yours." : "The agent no longer writes the code.");
  if (from.retries !== to.retries) out.push(`A failed step is tried ${plural(to.retries, "time")}, was ${from.retries}.`);
  if (from.claude_max_usd !== to.claude_max_usd) out.push(`Claude costs at most ${money(to.claude_max_usd)} a card, was ${money(from.claude_max_usd)}.`);
  for (const r of new Set([...Object.keys(from.models), ...Object.keys(to.models)])) {
    const a = from.models[r] ?? models[r] ?? "its default";
    const b = to.models[r] ?? models[r] ?? "its default";
    if (a !== b) out.push(`The ${r} role uses ${b}, was ${a}.`);
  }
  return out;
}

// Only what differs from `from`, ready to send.
export function changed(from: RunSettings, to: RunSettings): Partial<RunSettings> {
  const out: Partial<RunSettings> = {};
  if (from.show_me_first !== to.show_me_first) out.show_me_first = to.show_me_first;
  if ([...from.ask_before].sort().join() !== [...to.ask_before].sort().join()) out.ask_before = to.ask_before;
  if (!!from.agent !== !!to.agent) out.agent = !!to.agent;
  if (from.retries !== to.retries) out.retries = to.retries;
  if (from.claude_max_usd !== to.claude_max_usd) out.claude_max_usd = to.claude_max_usd;
  if (JSON.stringify(Object.entries(from.models).sort()) !== JSON.stringify(Object.entries(to.models).sort())) out.models = to.models;
  return out;
}

// The quote in words.
export function quoteLines(q: { conditional_repair_usd?:number; claude_max_usd: number; buys_max_usd: number; total_max_usd: number; typical_usd: number | null }): string[] {
  const out = [`At most ${money(q.total_max_usd)}. It stops and asks before passing it.`];
  if (q.conditional_repair_usd) out.push(`Includes up to ${money(q.conditional_repair_usd)} for one scoped repair.`);
  if (q.buys_max_usd > 0) out.push(`Claude at most ${money(q.claude_max_usd)}, plus purchases at most ${money(q.buys_max_usd)}.`);
  if (q.typical_usd !== null) out.push(`Recent cards of this kind spent about ${money(q.typical_usd)}.`);
  return out;
}
