import type { AiUsage } from "@/lib/types";
import { taskCost } from "@/lib/task-costs";
import { Section, SectionHead } from "../engine/parts";

const reasons: Record<string, string> = {
  max_tokens: "Token limit", max_turns: "Turn limit", max_steps: "Step limit", max_pauses: "Pause limit",
  max_usd: "Run budget", monthly_cap: "Monthly budget", time: "Time limit", stop: "Stopped manually",
  refusal: "Refused", empty_reply: "Empty reply", invalid_reply: "Invalid reply", error: "Error",
};
const cell = "px-3 py-2.5 align-top";
const percent = new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 1 });

export default function ClaudeRuns({ report }: { report: AiUsage }) {
  if (!report.reliability) return null;
  const { groups, review } = report.reliability;
  const runs = groups.reduce((sum, g) => sum + g.runs, 0);
  const completed = groups.reduce((sum, g) => sum + g.completed, 0);
  return <Section id="settings-claude-runs" className="span-all min-w-0">
    <SectionHead id="settings-claude-runs-h" tag={report.app + " · " + report.month + " UTC"} title="Claude reliability" />
    {!runs ? <p className="text-sm text-muted">New Claude runs in this workspace will appear here. Older receipts still count toward your budget.</p> : <>
      <details className="rounded-lg border border-line bg-panel">
        <summary className="cursor-pointer p-3 text-sm">
          <strong>{completed} of {runs} runs completed</strong>
          {runs > completed && <span className="ml-2">· {runs - completed} stopped or failed</span>}
          <span className="ml-2 text-muted">View results by task</span>
        </summary>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[660px] text-left text-sm tabular-nums">
            <caption className="sr-only">Claude runs by task, model and effort, most interruptions first</caption>
            <thead className="text-xs text-muted"><tr>{["Task and model", "Completed", "Stops and failures", "Cost per completion", "P50 / P95 / P99"].map(h =>
              <th scope="col" key={h} className={cell}>{h}</th>)}</tr></thead>
            <tbody>{groups.map((g, i) => <tr key={i} className="border-t border-line">
              <th scope="row" className={cell + " font-medium"}>{g.title}
                <small className="block font-normal text-muted">{g.model} · {g.role} · {g.effort} effort</small>
              </th>
              <td className={cell}>{g.completed} of {g.runs}</td>
              <td className={cell}>{g.completed === g.runs ? "None" : Object.entries(g.outcomes).map(([reason, count]) =>
                <div key={reason}>{reasons[reason] ?? reason} · {count} ({percent.format(count / g.runs)})</div>)}</td>
              <td className={cell}>{g.cost_per_completion === null ? "—" : taskCost(g.cost_per_completion)}
                <small className="block text-muted">{taskCost(g.usd)} total</small></td>
              <td className={cell}>{g.percentiles?.join(" / ") ?? "Unknown"}
                <small className="block text-muted">{g.kind === "cli" ? "Turns" : "Steps"} · {g.samples} measured</small></td>
            </tr>)}</tbody>
          </table>
        </div>
        <p className="p-3 text-xs text-muted">A completion means Claude returned an answer. The task may still need checks or approval. Cost per completion includes failed attempts. The percentiles show the median, 95th and 99th percentile of recorded steps or turns.</p>
      </details>
      {review.batches > 0 && <p className="text-sm">The planning critic changed the order in <strong>{review.reordered} of {review.batches}</strong> batches and held back <strong>{review.held} of {review.cards}</strong> proposals.</p>}
    </>}
  </Section>;
}
