import type { AiUsage, ScheduleJob, UsageAmount } from "./types";

export const providerName = (p: string) => ({ anthropic: "Anthropic (Claude)", openai: "OpenAI (GPT)", local: "Local" })[p] ?? p;
export const modelProvider = (model: string) => model.startsWith("openai:") ? "openai" : model.startsWith("claude") ? "anthropic" : model.startsWith("local:") ? "local" : "Unknown";
export const modelName = (model: string) => model === "openai:auto" ? "Selected at run time" : model.replace(/^(openai|local):/, "");
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: 4 });
export const taskCost = (n: number) => n > 0 && n < 0.0001 ? "<$0.0001" : money.format(n);
export const receipts = (n: number) => n.toLocaleString("en-US") + (n === 1 ? " receipt" : " receipts");

export function openaiSummary(total: UsageAmount) {
  if (!total.receipts) return "No OpenAI receipts this month";
  if (!total.usd) return "OpenAI receipts total $0.00 this month";
  if (total.usd < 0.01) return "OpenAI usage is below one cent this month";
  return "OpenAI usage this month";
}

type Call = { role: string; model: string; note?: string | null };
export type Assignment = { key: string; title: string; mission: string | null; state: string; calls: Call[]; cost: string };

export function assignedTasks(report: AiUsage, jobs: ScheduleJob[], provider: string): Assignment[] {
  const rows: Assignment[] = report.queue.map(q => {
    const spend = report.tasks.filter(t => t.mission_id === q.mission_id && (provider === "all" || t.provider === provider));
    return { key: q.mission_id, title: q.title, mission: q.mission_id, state: "Queue · " + q.status, calls: q.calls,
      cost: spend.length ? taskCost(spend.reduce((n, t) => n + t.usd, 0)) + " recorded this month" : "No receipts this month" };
  });
  for (const j of jobs) {
    const calls: Call[] = [...j.calls];
    if (j.id === "search.run" && report.chatgpt_search) calls.push({ role: "optional panel", model: "openai:auto" });
    if (!calls.length) continue;
    rows.push({key: j.id, title: j.title, mission: null, state: j.enabled ? "Schedule on" : "Schedule off", calls,
      cost: j.est_note || "No estimate available" });
  }
  if (report.chatgpt_search === false) rows.push({key:"chatgpt-search-off", title:"ChatGPT Search panel", mission:null, state:"Switched off",
    calls:[{role:"optional panel", model:"openai:auto"}], cost:"Runs only when enabled"});
  return rows.map(r => ({...r, calls:r.calls.filter(c => provider === "all" || modelProvider(c.model) === provider)})).filter(r => r.calls.length);
}
