import { cap, day, figure, isShare, round1, usd } from "./format.ts";
import { billingApproval } from "./billing";
import type { Card } from "./types";

// One place for how lanes and channels are written on every screen.
const NAMES: Record<string, string> = { youtube: "YouTube", tiktok: "TikTok", instagram: "Instagram", facebook: "Facebook", pinterest: "Pinterest", seo: "SEO", web: "Web", reels: "Reels", product: "Product" };
export const label = (s: string) => NAMES[s.toLowerCase()] ?? cap(s.replace(/[_.]/g, " "));

export const isDecision = (c: Card) => c.steps.length === 0 && !!c.question;

// "reels.watch_ratio" -> "watch ratio"
export const metricName = (m: string) => (m.split(".").pop() ?? m).replace(/_/g, " ");

export function publishText(c: Card): string {
  if (!c.publishes.length) return "Nothing is published.";
  return c.publishes.map((p) => `${p.count} on ${label(p.channel)}${c.days > 1 ? " a day" : ""}`).join(", ");
}

export const runsText = (c: Card) => (c.days === 1 ? "Once" : `Every day for ${c.days} days`);

export function spendText(c: Card): string {
  return c.costs.buys.length ? `At most ${usd(c.costs.max_usd)} on purchases` : "Nothing is bought";
}

// The pass line, stop line and outside target in words, with the gap to the target.
export function lineFacts(c: Card): string[] {
  const { metric, baseline, pass, stop, min_sample, decide_on } = c.lines;
  const out: string[] = [];
  if (!metric) return out;
  out.push(`Judged on ${metricName(metric)}${decide_on ? `, decided on ${day(decide_on)}` : ""}${min_sample ? `, needs at least ${min_sample} samples` : ""}.`);
  if (baseline !== null) out.push(`Where it stands now: ${figure(metric, baseline)}.`);
  if (pass !== null) out.push(`Pass line: ${figure(metric, pass)}. It wins at or above this.`);
  if (stop !== null) out.push(`Stop line: ${figure(metric, stop)}. It stops early below this.`);
  if (c.target !== null) {
    const gap = pass !== null ? c.target - pass : null;
    const gapText = gap === null ? "" : isShare(metric) ? `, ${Math.abs(gap * 100).toFixed(1)} points ${gap >= 0 ? "above" : "below"} the pass line` : `, ${Math.abs(Number(gap.toFixed(2)))} ${gap >= 0 ? "above" : "below"} the pass line`;
    out.push(`Outside target: ${figure(metric, c.target)}${gapText}. It is shown beside the result and never passes or stops a test.`);
  }
  return out;
}

export const stepText = (s: Card["steps"][number]) => `${label(s.type)}${s.publishes ? " (publishes)" : ""}`;

export function summaryLine(c: Card): string {
  if (isDecision(c)) return "A question. Nothing is published or bought.";
  return [`Publishes: ${publishText(c).replace(/\.$/, "")}`, spendText(c), runsText(c)].join(" · ");
}

// What a Yes on this card covers, in plain words, for the confirmation.
export function yesCovers(c: Card): string[] {
  const billing = billingApproval(c);
  if (billing) return billing;
  if (isDecision(c)) return ["This answers the question. Nothing is published and nothing is bought."];
  return [
    c.publishes.length ? `It will publish: ${publishText(c).replace(/\.$/, "")}.` : "It will not publish anything.",
    c.costs.buys.length ? `It may spend at most ${usd(c.costs.max_usd)} on purchases (${c.costs.buys.map((b) => `${b.provider}: ${b.what}`).join("; ")}).` : "It will not buy anything.",
    `It runs ${runsText(c).toLowerCase()}, and starts right away.`,
    c.show_me_first ? "You will see the finished reels before anything is posted." : "It does not wait for a second look before publishing, apart from the checks listed on the card.",
    `Its stopping rule: ${c.kill_rule}`,
  ];
}

// A step's short name for the strip: the last part of its type, in words ("reels.make_video" -> "Make video").
const workLabels: Record<string,string> = {
  "agent.code":"Investigate and implement", "decision.collect":"Collect task context", "product.handoff":"Prepare engineering brief",
  "billing.evidence":"Check payment and account records", "billing.assess":"Assess evidence with the model",
};
export const stepShort = (type: string) => workLabels[type] ?? label(type.split(".").pop() ?? type);

// A reel format in plain words (the engine sends its internal name).
const FORMATS: Record<string, string> = {
  text_hook: "The opening line over the film",
  glimpse: "A short glimpse of the film",
  promo: "A promo cut of the film",
  list: "A list of three moments",
  clip: "A plain clip of the film",
  motion: "Moving text with a voice",
};
export const formatText = (f: string) => FORMATS[f] ?? label(f);

const score = round1;

// What to add to a "made a card" note when the answer carries the critic's score.
export function criticNote(d: Record<string, unknown>): string {
  const c = d.critic as { score?: unknown; pass_mark?: unknown } | null | undefined;
  if (!c || typeof c.score !== "number") return "";
  const p = typeof c.pass_mark === "number" ? c.pass_mark : null;
  return ` The critic scored it ${score(c.score)} of 10${p !== null && c.score < p ? ` (cards it proposes itself need ${score(p)}). Its reasons are on the card` : ""}.`;
}
export const scoreText = score;
