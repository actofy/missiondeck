export const pct = (v: number) => `${(v * 100).toFixed(1)}%`;

// Dollars rounded to the cent: $5, $4.50. A whole amount drops its zeros.
export const usd = (v: number) => {
  const c = Math.round(v * 100) / 100;
  return `$${Number.isInteger(c) ? c : c.toFixed(2)}`;
};
// Always two decimals: $5.00. For limits and allowances, where "$5" would look unfinished.
export const usd2 = (v: number) => `$${v.toFixed(2)}`;
// For amounts that can be fractions of a cent (one model call): $0.0042; a cent or more reads as usd2.
export const usdFine = (v: number) => (v !== 0 && Math.abs(v) < 0.01 ? `$${Number(v.toFixed(4))}` : usd2(v));
// 1 reel, 3 reels, 1 box, 2 boxes (give the plural form when "s" is not enough).
export const plural = (n: number, word: string, pluralWord = `${word}s`) => `${n} ${n === 1 ? word : pluralWord}`;
// One decimal, no trailing zero: 8.04 -> "8", 8.46 -> "8.5".
export const round1 = (n: number) => String(Number(n.toFixed(1)));

export const spentUsd = (v: number) => v > 0 && v < 0.01 ? "<$0.01" : usd(v);

export const num = (v: number) => new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(v);

// "Sat Dec 5, 9:00 AM ET": the post's own clock, not the browser's.
export function when(iso: string, timeZone: string): string {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", { timeZone, weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "shortGeneric" })
      .formatToParts(new Date(iso))
      .map((p) => [p.type, p.value]),
  );
  return `${parts.weekday} ${parts.month} ${parts.day}, ${parts.hour}:${parts.minute} ${parts.dayPeriod} ${parts.timeZoneName}`;
}

// "Oct 21" from a plain YYYY-MM-DD day or a full timestamp (its first ten characters are the day).
export function day(ymd: string): string {
  return new Intl.DateTimeFormat("en-US", { timeZone: "UTC", month: "short", day: "numeric" }).format(new Date(`${ymd.slice(0, 10)}T00:00:00Z`));
}

// "2026-12-07 09:30" from a timestamp, as the engine wrote it (no zone conversion).
export const stamp = (iso: string) => iso.slice(0, 16).replace("T", " ");

// A metric that is a share (a ratio, fraction or rate) reads as a percentage; any other number as at most two decimals.
export const isShare = (m: string | null) => !!m && /ratio|fraction|rate/.test(m);
export const figure = (m: string | null, v: number) => (isShare(m) ? pct(v) : String(Number(v.toFixed(2))));

export const tidy = (title: string) => title.replace(" | ", ": ");

export const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

export function list(items: string[]): string {
  return items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

// 2400000 -> "2.4M", 75000 -> "75K"
export const compact = (v: number) => new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(v);

// 0.44 -> "44%"
export const pctWhole = (v: number) => `${Math.round(v * 100)}%`;

// 12.4 -> "12.4×", 3 -> "3×", 120 -> "120×"
export const times = (v: number) => `${v >= 100 ? Math.round(v) : Number(v.toFixed(1))}×`;

// Only web links are opened or loaded; anything else a source sends is dropped.
export const safeUrl = (u: string | null | undefined): string | undefined => (typeof u === "string" && /^https?:\/\//i.test(u) ? u : undefined);

// A picture to show: a web link, or the engine's own poster path, which is read through this app's read-only proxy.
export function imgUrl(u: string | null | undefined): string | undefined {
  const web = safeUrl(u);
  if (web) return web;
  const m = typeof u === "string" ? /^\/api\/(?:v1|engine)\/poster\/(\d{3})$/.exec(u) : null;
  return m ? `/api/engine/poster/${m[1]}` : undefined;
}

// Times in the viewer's own zone: "9:00 AM EST", "Sat, Dec 5", and the day as a sortable key.
export const clock = (iso: string, timeZone: string) => new Intl.DateTimeFormat("en-US", { timeZone, hour: "numeric", minute: "2-digit", timeZoneName: "short" }).format(new Date(iso));
export const dayHeading = (iso: string, timeZone: string) => new Intl.DateTimeFormat("en-US", { timeZone, weekday: "long", month: "short", day: "numeric" }).format(new Date(iso));
export const dayKey = (iso: string, timeZone: string) => new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(iso));
