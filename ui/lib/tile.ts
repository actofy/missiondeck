import type { Card } from "./types.ts";

// What a card's tile on the board says, worked out once so the tile only lays it out.
export type TileFacts = {
  from: string | null; // the tab or job the card came from: "Market", "Weekly scout"
  lane: string; // what kind of work: "reels", "store"
  template: string | null; // the template's name
  title: string;
  chips: { k: string; v: string }[]; // up to three short facts from where it came from
  note: string | null; // why it sits where it does, in the engine's words
  attention: boolean; // the note asks something of the owner
  steps: { done: number; total: number } | null;
  cost: string | null; // "$0.04 of $1"
  age: string | null; // "today", "3d ago"
};

// Facts the tile leaves out: dates, links and ids say nothing at a glance.
// Where a card came from, as the engine wrote it on the card's brief: "Market", "Weekly scout". Null when it was not recorded.
export const sourceArea = (card: Pick<Card, "brief">): string | null => card.brief?.source?.area?.trim() || null;

const QUIET = /(^|_)(date|url|id|ref|reference|decision|snapshot)($|_)/;
const MAX_CHIP = 34;

const words = (k: string) => k.replace(/[_-]+/g, " ").trim();
// A book slug "019-how-to-win-friends" reads "How to win friends".
const tidyValue = (v: string) => {
  const s = /^\d{2,4}-[a-z0-9-]+$/.test(v) ? words(v.replace(/^\d+-/, "")) : v.trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
};
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1).trimEnd()}…` : s);

export function factChips(facts: Record<string, string> | null | undefined, limit = 3): { k: string; v: string }[] {
  const out: { k: string; v: string }[] = [];
  for (const [k, raw] of Object.entries(facts ?? {})) {
    if (out.length >= limit) break;
    const v = typeof raw === "string" ? raw : raw == null ? "" : String(raw);
    if (!v || QUIET.test(k) || /^https?:\/\//.test(v) || v.length > 60) continue;
    out.push({ k: words(k), v: clip(tidyValue(v), MAX_CHIP) });
  }
  return out;
}

const money = (v: number) => (v > 0 && v < 0.01 ? "<$0.01" : v < 10 && v % 1 ? `$${v.toFixed(2)}` : `$${Math.round(v)}`);

export function ago(iso: string | null | undefined, now: number): string | null {
  if (!iso) return null;
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return null;
  const mins = Math.max(0, Math.floor((now - t) / 60_000));
  if (mins < 60) return mins < 2 ? "just now" : `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return days < 60 ? `${days}d ago` : `${Math.floor(days / 30)}mo ago`;
}

// "A question for you." on a question card repeats the column; the tile says nothing then.
const SAID_BY_COLUMN = /^(a question for you|needs your yes before it runs|finished)\.?$/i;

export function tileFacts(card: Card, now = Date.now()): TileFacts {
  const total = card.steps?.length ?? 0;
  const done = card.pipeline?.steps?.filter((s) => s.state === "done").length ?? 0;
  const max = card.quote?.total_max_usd ?? card.costs?.max_usd ?? 0;
  const spent = card.spent_usd ?? card.costs?.spent_usd ?? 0;
  const why = (card.phase_why ?? "").trim();
  return {
    from: sourceArea(card),
    lane: card.lane,
    template: card.template_name ?? card.template ?? null,
    title: card.brief?.title || card.title,
    chips: factChips(card.brief?.source?.facts),
    note: why && !SAID_BY_COLUMN.test(why) ? why : null,
    attention: card.need != null && card.need !== "yes" && card.need !== "answer",
    steps: total > 0 ? { done: Math.min(done, total), total } : null,
    cost: max > 0 || spent > 0 ? (max > 0 ? `${money(spent)} of ${money(max)}` : money(spent)) : null,
    age: ago(card.created_at, now),
  };
}
