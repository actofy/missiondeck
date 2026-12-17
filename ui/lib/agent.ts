import { safeUrl, spentUsd, usd } from "./format.ts";
import type { ProviderSpend, RunEvent } from "./types";

export type Made = { pr_url: string; branch: string | null; files: string[]; count: number; cost_usd: number | null };

// What the coding agent made: the newest `done` event that names a PR. Null until there is one. Nothing is guessed.
export function madeOf(events: RunEvent[]): Made | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.kind !== "done" || typeof e.data !== "object" || e.data === null) continue;
    const d = e.data as { pr_url?: unknown; branch?: unknown; files?: unknown; cost_usd?: unknown };
    const url = typeof d.pr_url === "string" ? safeUrl(d.pr_url) : undefined;
    if (!url) continue;
    const files = Array.isArray(d.files) ? d.files.filter((f): f is string => typeof f === "string") : [];
    const count = Array.isArray(d.files) ? files.length : typeof d.files === "number" && d.files >= 0 ? d.files : 0; // the engine may send the list or only how many
    return { pr_url: url, branch: typeof d.branch === "string" && d.branch ? d.branch : null, files, count, cost_usd: typeof d.cost_usd === "number" && Number.isFinite(d.cost_usd) ? d.cost_usd : null };
  }
  return null;
}

const money = usd;

// One provider's estimated usage and separate monthly limit.
export function providerLine(name: string, p: ProviderSpend): string {
  const usage = `${name} ${spentUsd(p.month_usd)}`;
  return p.cap_usd == null ? usage : `${usage} / ${money(p.cap_usd)}`;
}
