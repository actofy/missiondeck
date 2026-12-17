import { usd, when } from "@/lib/format";
import { costOf, modelsOf, stepEvents } from "@/lib/stepmap";
import type { Run, RunEvent } from "@/lib/types";
import type { MapNode } from "../StepMap";
import { KIND } from "./Trace";

export default function NodeBox({ run, nodes, i, events, zone }: { run: Run; nodes: MapNode[]; i: number; events: RunEvent[]; zone: string }) {
  const s = run.steps[i];
  const ev = stepEvents(events, s.type, s.job_id);
  const models = modelsOf(ev);
  return (
    <div className="nodebox">
      <div className="nb-h">
        <b>{nodes[i].name}</b>
        <span className="qtag">{nodes[i].kind}</span>
        <span className="muted">{models.length ? models.join(", ") : (nodes[i].kind === "Agent" || nodes[i].kind === "Model") ? "Model not recorded" : "No model required"}</span>
        <span className="num">{usd(costOf(ev))} so far</span>
        <span className="mono muted">{s.type}</span>
      </div>
      <p className="os">
        {s.attempts > 1 ? `Tried ${s.attempts} times. ` : ""}
        {s.started_at ? `Started ${when(s.started_at.includes("T") ? s.started_at : s.started_at.replace(" ", "T") + "Z", zone)}. ` : ""}
        {s.finished_at ? `Finished ${when(s.finished_at.includes("T") ? s.finished_at : s.finished_at.replace(" ", "T") + "Z", zone)}. ` : ""}
        {s.job_id && s.job_id === run.investigation?.job_id ? "No code changed. The recorded finding is available above." : (s.note ?? "")}
      </p>
      {ev.length ? (
        <ul className="nb-l">{ev.slice(-7).map((e) => <li key={e.id}><span className={`k k-${e.kind}`}>{(KIND[e.kind] ?? e.kind).toUpperCase()}</span> {e.text}</li>)}</ul>
      ) : (
        <p className="empty">No event has been written for this step{s.state === "todo" || s.state === "queued" ? ", it has not run yet" : ""}.</p>
      )}
    </div>
  );
}
