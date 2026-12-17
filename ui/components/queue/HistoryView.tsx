"use client";

import { cardHash, historyHash } from "@/lib/tabs";
import TaskBriefView from "./TaskBriefView";
import CollectedEvidence from "./CollectedEvidence";
import { useState } from "react";
import { useEngine } from "@/lib/engine";
import { useInspect } from "@/lib/inspect";
import { findCard } from "@/lib/queue";
import WorkflowStatus from "./WorkflowStatus";
import TrackingCheck from "./TrackingCheck";
import Verification from "./Verification";
import { CodingFinding, BillingFinding, ProviderReview, EarlierFindings } from "./WorkFindings";
import DecisionWork from "./DecisionWork";
import { useRun } from "./useRun";
import { ReadState, Receipt } from "../PromptScreen";

type Row = { id: string; title: string; lane: string; status: string; template: string | null; verdict: string | null; updated_at: string };
function Timeline({ id, app }: { id: string; app: string }) {
  const { run, events, failed } = useRun(id);
  const {data} = useEngine();
  const onBoard = findCard(data.queue,id);
  const sourceQuestion = run?.source_question || onBoard?.card.source_question;
  return <article className="inspect-pane" aria-label="Task history"><a href="#history">← All tasks</a>
    {!run ? <p role="status">{failed ? "No run available for this task in this workspace." : "Loading task…"}</p> : <>
      <span className="eyebrow">{run.lane} / {run.answer_only ? "answered" : run.phase}</span><h2>{run.brief?.title ?? run.title}</h2>
      {run.brief && <div className="qx"><TaskBriefView brief={run.brief} /></div>}
      <p>{run.phase_why}</p>
      {sourceQuestion && sourceQuestion !== run.title && <details><summary>Original question</summary><p>{sourceQuestion}</p></details>}
      <p className="meta-line">{run.template_key || "No template recorded"} · ${run.spent_usd.toFixed(4)} spent</p>
      <nav className="meta-line" aria-label="Related task views">
        {onBoard && <a href={cardHash(id)}>Open card on board</a>}
        {run.parent_id && <a href={historyHash(run.parent_id)}>View originating task</a>}
      </nav>
      <WorkflowStatus value={run.workflow} /><TrackingCheck check={run.billing_followup} /><Verification run={run} /><ProviderReview events={events} /><CodingFinding run={run} /><BillingFinding report={run.billing_report} /><EarlierFindings events={events} current={run.investigation} />
      {run.billing_recovery && <DecisionWork id={id} app={app} continuation />}
      {run.answer_only && <DecisionWork id={id} app={app} historical />}
      <h3>Steps</h3>{run.steps.length ? <ol className="activity-list">{run.steps.map((s,i) => <li key={i}><b>{s.label}</b> · {s.state}<small>{s.note || s.finished_at || s.run_after}</small></li>)}</ol> : <p className="inspect-note">No steps recorded.</p>}
      <CollectedEvidence events={events} />
      <h3>Event timeline</h3>{events.length ? <ol className="activity-list">{events.map((e) => <li key={e.id}><small>{e.at} · {e.kind}</small>{e.text}</li>)}</ol> : <p className="inspect-note">No events recorded.</p>}
      <h3>{run.phase === "done" ? "Outcome" : "Progress so far"}</h3>{run.outcome?.verdict || run.outcome?.summary || run.outcome?.numbers?.length ? <div className="quiet-box">
        {run.outcome.verdict && <b>{run.outcome.verdict}</b>}<p>{run.outcome.summary}</p>{run.outcome.numbers.map((n,i) => <p key={i}>{n}</p>)}
        {run.outcome.lesson && <p>{run.outcome.lesson}</p>}{run.outcome.next && <p>{run.outcome.next}</p>}</div> : <p className="inspect-note">No measured outcome recorded.</p>}
      <h3>Prompt receipts</h3>{run.prompt_uses?.length ? run.prompt_uses.map((u) => <Receipt key={u.id} use={u} app={app} />) : <p className="inspect-note">No named prompt receipt recorded for this task.</p>}
    </>}</article>;
}
export default function HistoryView({ selected }: { selected: string | null }) {
  const { data } = useEngine();
  const app = data.flow?.app || "";
  const [q,setQ] = useState("");
  const [offset,page] = useState(0);
  const r = useInspect<{ total: number; items: Row[] }>(app && !selected ? `/api/engine/history?app=${encodeURIComponent(app)}&q=${encodeURIComponent(q)}&offset=${offset}` : null);
  if (selected) return <div className="span-all"><Timeline key={selected} id={selected} app={app} /></div>;
  return <section className="span-all inspect-pane"><div className="inspect-head"><div><span className="eyebrow">Task archive</span><h2>All recorded tasks</h2></div><button className="btn" onClick={r.retry}>Refresh</button></div>
    <label className="inspect-label">Find by title, ID or status<input type="search" maxLength={160} value={q} onChange={(e) => { setQ(e.target.value); page(0); }} /></label>
    {!r.data ? <ReadState {...r} /> : <><p className="inspect-note">{r.data.total} matching tasks, including imported and closed work.</p>
      <div className="history-list">{r.data.items.map((m) => <a key={m.id} href={historyHash(m.id)}><span><b>{m.title}</b><small>{m.lane} · {m.template || "No template"} · {m.updated_at.slice(0,10)}</small></span><span className="signal">{m.status === "done" && m.lane === "decision" && (!m.template || m.template === "decision") ? "Answered" : m.verdict || m.status}</span></a>)}</div>
      <div className="meta-line"><button className="btn" disabled={offset === 0} onClick={() => page(offset-25)}>Previous</button><button className="btn" disabled={offset+25 >= r.data.total} onClick={() => page(offset+25)}>Next</button></div></>}
    </section>;
}
