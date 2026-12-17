import type { Placed } from "@/lib/queue";
import type { Card } from "@/lib/types";

export const headlineOf = (card: Card) => card.question ?? (card.sheet?.source ? card.title : card.result) ?? card.title;

// The line that says what the card needs, in the owner's words.
export function needLine(p: Placed): string | null {
  const c = p.card;
  switch (p.need) {
    case "review_evidence": return "Review the evidence and record an outcome.";
    case "acceptance": return "Verify the shipped feature.";
    case "release": return "Review release evidence.";
    case "outreach_review": return p.why || "Review in Scout.";
    case "yes": return "Needs your Yes.";
    case "answer": return "Needs your answer.";
    case "preview": return c.step === "agent.code" ? "Review the brief before coding starts." : "Review the prepared work.";
    case "handoff": return `Needs a Claude session${c.handoff_path ? `: ${c.handoff_path}` : ""}. Open the brief, do the work, then press I did it.`;
    case "review": return "The agent opened a draft PR. Needs your look. Merging is yours.";
    case "look": return "The agent stopped and needs your look.";
    case "retry": return "A step failed or stopped. Retry runs it again.";
    case "go": return "Waiting for your go.";
    case "limit": return "A money limit stops it. Raising a limit is yours to do.";
    default: return null;
  }
}

// The tab where the owner must act, if any.
export function turnTab(p: Placed): "plan" | "live" | null {
  if (p.phase === "you") return p.need === "yes" || p.need === "answer" ? "plan" : "live";
  if (p.phase === "blocked" || p.phase === "stalled") return "live";
  return null;
}
