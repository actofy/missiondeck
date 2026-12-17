import type { Card, Queue } from "./types";

// Only use explicit success metrics. Paused work gets attention before proposing a new experiment.
const measures: Record<string, { name: string; unit: string }> = {
  install_to_trial: { name: "Install to trial", unit: "%" }, trial_to_paid: { name: "Trial to paid", unit: "%" },
  mrr: { name: "Monthly recurring revenue", unit: " USD" }, payers: { name: "Paying subscribers", unit: "" },
};
export function growthWork(queue: Queue | undefined): { card: Card; name: string; unit: string }[] {
  if (!queue) return [];
  return [...queue.paused,...queue.running,...queue.waiting].flatMap((card) => {
    const measure = measures[card.lines.metric || ""];
    return !card.later && measure ? [{ card, ...measure }] : [];
  });
}
