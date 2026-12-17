import { cardLink } from "@/lib/tabs";
import { useState } from "react";
import { useZone } from "@/lib/engine";
import { usd2, when } from "@/lib/format";
import type { Run, RunEvent, BillingScope } from "@/lib/types";

export function SourcePlan({scope}: {scope?: BillingScope | null}) {
  if (!scope) return null;
  return <details className="work-finding"><summary>Sources and evidence at approval</summary>
    {scope.previous_evidence?.summary && <p><b>Last checked {scope.previous_evidence.checked_at?.slice(0,10)}</b> · {scope.previous_evidence.summary}</p>}
    <dl className="kv">{Object.entries(scope.sources ?? {}).map(([name,description])=><div key={name}><dt>{name}</dt><dd>{description}</dd></div>)}</dl>
    {!scope.previous_evidence && scope.missing_proof && <p>{scope.missing_proof}</p>}
    {scope.permissions && <p className="inspect-note">{scope.permissions}</p>}</details>;
}
export function latestProviderReview(events:RunEvent[]) {
  const e = events.findLast(e => (e.data as {review_kind?:string} | null)?.review_kind === "billing_provider_review");
  if (!e) return null;
  const review = (e.data as {review?: {summary?:string; checked_at?:string;limitations?:string[];next?:string[];
    classification_complete?:boolean;tracking_complete?:boolean;posthog?:{local_collection?:{matches?:boolean}}}}).review;
  return review ? {...review,at:e.at} : null;
}
export function ProviderReview({events}: {events:RunEvent[]}) {
  const review = latestProviderReview(events);
  const zone = useZone();
  if (!review?.summary) return null;
  return <section className="work-finding inspect-pane"><span className="eyebrow">Historical provider review · <time dateTime={review.at}>{when(review.at,zone)}</time></span>
    <h3>Provider findings</h3><p>{review.summary}</p><details><summary>Limits and follow-up</summary>
      <ul>{[...(review.limitations ?? []), ...(review.next ?? [])].map((s,i)=><li key={i}>{s}</li>)}</ul></details></section>;
}
export function EarlierFindings({events,current}: {events:RunEvent[];current?: Run["investigation"]}) {
  const previous = events.flatMap(e => {
    if (e.kind !== "agent" || !e.data || typeof e.data !== "object" || !("investigation" in e.data)) return [];
    const f = e.data.investigation;
    if (!f || typeof f !== "object" || !("body" in f) || typeof f.body !== "string") return [];
    if (current && "recorded_at" in f && f.recorded_at === current.recorded_at && "job_id" in f && f.job_id === current.job_id) return [];
    return [{id:e.id,at:e.at,body:f.body,truncated:"truncated" in f && f.truncated===true}];
  });
  if (!previous.length) return null;
  return <section className="work-finding"><h3>Earlier coding findings</h3>{previous.map(f=>
    <details key={f.id}><summary>No code change · {f.at}</summary><pre className="prompt-body">{f.body}</pre>{f.truncated && <p>Only part of this report was retained.</p>}</details>)}</section>;
}
export function CodingFinding({run}: {run: Run}) {
  const [copied, setCopied] = useState("");
  const r = run.investigation, handoff = run.cursor_handoff;
  if (!r) return null;
  const stats = [r.model, r.tool_uses != null && `${r.tool_uses} tool uses`, r.cost_usd != null && usd2(r.cost_usd),
    r.checks === "failed" ? "Checks failed" : "Checks did not run"].filter(Boolean).join(" · ");
  return <div className="work-finding"><span className="eyebrow">Coding result</span><h3>No code changed</h3>
    <p>{stats}</p>{r.body && <details><summary>Read the recorded finding</summary><pre className="prompt-body">{r.body}</pre>
      {r.truncated && <p className="inspect-note">{r.historical_excerpt ? "Only the first 200 characters were saved by the earlier worker." : "This report exceeded the worker’s storage limit."}</p>}</details>}
    {handoff && <details><summary>Work on this brief in Cursor</summary>
      <p>Open this folder in Cursor and give the agent the saved brief. This is a manual handoff. Keep the Command Center coding job paused while editing.</p>
      {run.billing_recovery && <p className="inspect-note">This saved brief points to the Flutter app. The provider review identified a Command Center collector issue.</p>}
      <dl className="kv"><dt>Workspace</dt><dd>{handoff.workspace}</dd><dt>Brief</dt><dd>{handoff.brief_path}</dd></dl>
      <pre className="prompt-body">{handoff.instructions}</pre><button className="qbtn" type="button" onClick={async () => {
        try { await navigator.clipboard.writeText(handoff.instructions); setCopied("Instructions copied."); } catch { setCopied("Select and copy the instructions above."); }
      }}>Copy Cursor instructions</button> <span role="status">{copied}</span>
    </details>}</div>;
}
export function BillingFinding({report}: {report:Run["billing_report"]}) {
  if (!report) return null;
  const review = typeof report.review === "object" && report.review !== null ? report.review as { interpretation?:unknown; recommended_check?:unknown } : null;
  return <section className="work-finding"><span className="eyebrow">Billing investigation</span><h3>Evidence assessment</h3>
    {typeof report.summary === "string" && <p>{report.summary}</p>}
    {typeof review?.interpretation === "string" && <p><b>Model assessment</b> · {review.interpretation}</p>}
    {typeof review?.recommended_check === "string" && <p><b>Suggested check</b> · {review.recommended_check}</p>}
    {typeof report.next === "string" && <p>{report.next}</p>}
    {typeof report.repair_task_id === "string" && /^m_[a-f0-9]{10}$/.test(report.repair_task_id) && <a href={cardLink(report.repair_task_id)}>Open linked repair →</a>}
    <details><summary>Full assessment and limitations</summary><pre className="prompt-body">{JSON.stringify(report,null,2)}</pre></details>
  </section>;
}
