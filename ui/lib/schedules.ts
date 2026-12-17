import type { Every, ScheduleJob, Schedules } from "./types";

export const DAY_NAMES: Record<string, string> = { mon: "Monday", tue: "Tuesday", wed: "Wednesday", thu: "Thursday", fri: "Friday", sat: "Saturday", sun: "Sunday" };
export const GROUPS: Record<string, string> = { decisions: "Decisions", reels: "Reels", search: "Search", numbers: "Numbers", outreach: "Outreach" };
export const KIND_NAMES: Record<string, string> = { hours: "Every few hours", daily: "Every day", weekly: "Every week", monthly: "Every month" };

export const hourText = (h: number) => `${h % 12 === 0 ? 12 : h % 12}:00 ${h < 12 ? "AM" : "PM"}`;
const ord = (n: number) => `${n}${n % 100 >= 11 && n % 100 <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th"}`;

// "every 6 hours", "daily at 6:00 AM", "Mondays at 7:00 AM", "the 1st of each month at 7:00 AM"
export function everyText(e: Every | null | undefined): string {
  if (!e) return "Not set";
  const h = typeof e.hour === "number" ? hourText(e.hour) : "";
  if (e.kind === "hours" && typeof e.hours === "number") return e.hours === 1 ? "every hour" : `every ${e.hours} hours`;
  if (e.kind === "daily") return `daily at ${h}`;
  if (e.kind === "weekly") return `${DAY_NAMES[e.day ?? ""] ?? "one day"}s at ${h}`;
  if (e.kind === "monthly" && typeof e.day_of_month === "number") return `the ${ord(e.day_of_month)} of each month at ${h}`;
  return "Not set";
}

// The frequency as the engine wants it, from the editor's fields; null while a field is out of bounds.
export type Draft = { kind: string; hours: string; hour: string; day: string; dom: string };
export const toDraft = (e: Every): Draft => ({ kind: e.kind, hours: String(e.hours ?? 6), hour: String(e.hour ?? 6), day: e.day ?? "mon", dom: String(e.day_of_month ?? 1) });
const whole = (s: string, lo: number, hi: number) => (/^\d{1,3}$/.test(s) && Number(s) >= lo && Number(s) <= hi ? Number(s) : null);
export function toEvery(d: Draft): Every | null {
  const hour = whole(d.hour, 0, 23);
  if (d.kind === "hours") { const hours = whole(d.hours, 1, 168); return hours === null ? null : { kind: "hours", hours }; }
  if (d.kind === "daily") return hour === null ? null : { kind: "daily", hour };
  if (d.kind === "weekly") return hour === null || !DAY_NAMES[d.day] ? null : { kind: "weekly", day: d.day, hour };
  if (d.kind === "monthly") { const dom = whole(d.dom, 1, 28); return hour === null || dom === null ? null : { kind: "monthly", day_of_month: dom, hour }; }
  return null;
}
const same = (a: Every | null, b: Every | null) => JSON.stringify(a) === JSON.stringify(b);
export const sameEvery = same;
export const differsFromDefault = (j: ScheduleJob) => !!j.default && (j.default.enabled !== j.enabled || !same(normEvery(j.default.every), normEvery(j.every)));
// Compare on the fields each kind uses, in one key order.
export function normEvery(e: Every): Every | null {
  return toEvery(toDraft(e));
}

const arr = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
export const EMPTY_SCHEDULES: Schedules = { app: "", timer: null, timezone: null, month: { spent_usd: null, cap_usd: null, scheduled_usd: null }, jobs: [], changes: [] };

export function normalizeSchedules(raw: Partial<Schedules> | undefined | null): Schedules {
  const m: Partial<Schedules> = raw && typeof raw === "object" ? raw : {};
  return {
    ...EMPTY_SCHEDULES,
    ...m,
    app: typeof m.app === "string" ? m.app : "",
    timer: m.timer && typeof m.timer === "object" ? m.timer : null,
    month: { ...EMPTY_SCHEDULES.month, ...(m.month && typeof m.month === "object" ? m.month : {}) },
    jobs: arr<ScheduleJob>(m.jobs)
      .filter((j) => j && typeof j.id === "string" && j.every && typeof j.every === "object")
      .map((j) => ({ ...j, calls: arr(j.calls), choices: arr<string>(j.choices).length ? arr<string>(j.choices) : [j.every.kind] })),
    changes: arr(m.changes),
  };
}
