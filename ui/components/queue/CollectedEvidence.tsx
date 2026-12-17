import type { RunEvent } from "@/lib/types";

type Reading = { source: string; metric: string; day: string; value: number; dim?: string };
function isReading(v: unknown): v is Reading {
  if (!v || typeof v !== "object") return false;
  return "source" in v && typeof v.source === "string" && "metric" in v && typeof v.metric === "string" &&
    "day" in v && typeof v.day === "string" && "value" in v && typeof v.value === "number";
}
export default function CollectedEvidence({ events }: { events: RunEvent[] }) {
  const event = events.findLast(e => e.step === "decision.collect" && e.kind === "note" && e.data && typeof e.data === "object" && "observations" in e.data);
  if (!event || !event.data || typeof event.data !== "object" || !("observations" in event.data)) return null;
  const readings = Array.isArray(event.data.observations) ? event.data.observations.filter(isReading) : [];
  const citations = "citations" in event.data && Array.isArray(event.data.citations) ? event.data.citations.filter((c):c is string => typeof c === "string") : [];
  return <details className="inspect-pane"><summary>Collected evidence · {readings.length} observations</summary>
    {citations.length > 0 && <p className="inspect-note">Requested sources · {citations.join(", ")}</p>}
    {readings.length ? <ul className="activity-list">{readings.map((r,i)=><li key={i}><b>{r.metric.replaceAll("_"," ")} · {r.value}</b><small>{r.source}{r.dim ? " / "+r.dim : ""} · {r.day}</small></li>)}</ul>
      : <p className="inspect-note">The worker found no matching dated observations in this workspace.</p>}
  </details>;
}
