"use client";

import { historyLink } from "@/lib/tabs";
import { useState } from "react";
import type { WorkflowStatus as Status } from "@/lib/types";
import { when } from "@/lib/format";
import { useZone } from "@/lib/engine";
import { stepShort } from "@/lib/words";

const titles:Record<string,string> = {
  paused:"Paused", invalid_policy:"Outcome checks need review", awaiting_approval:"Awaiting approval", executing:"Work in progress", closed:"Closed", scope_changed:"Approval needs review",
  awaiting_evidence:"Awaiting evidence", observing:"Observing", ready:"Checks passed", awaiting_release:"Release verification",
  awaiting_measurement:"Awaiting measurement", awaiting_outcome:"Awaiting a recorded outcome",
};
const label=(s:string) => titles[s] ?? s.replaceAll("_"," ");
export default function WorkflowStatus({value}:{value?:Status}) {
  return value ? <History key={value.app+value.mission_id} value={value} /> : null;
}
function History({value}:{value:Status}) {
  const [archive,setArchive]=useState<Pick<Status,"transitions"|"before">|null>(null);
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState(false);
  const before=archive ? archive.before : value.before;
  const transitions=[...new Map([...(archive?.transitions || []),...value.transitions].map(e=>[e.id,e])).values()].sort((a,b)=>a.id-b.id);
  async function earlier() {
    if (!before || loading) return;
    setLoading(true);
    setError(false);
    try {
      const url=`/api/engine/runs/${encodeURIComponent(value.mission_id)}/workflow?app=${encodeURIComponent(value.app)}&before=${before}`;
      const res=await fetch(url,{cache:"no-store"});
      if (!res.ok) throw new Error();
      const page=await res.json() as Pick<Status,"transitions"|"before">;
      setArchive(last=>({before:page.before,transitions:[...page.transitions,...(last?.transitions ?? []),...value.transitions]}));
    } catch { setError(true); }
    finally { setLoading(false); }
  }
  const zone = useZone();

  return <details className="work-finding"><summary>Workflow history · {label(value.state)}</summary>
    {value.checks.length>0 && <ul className="activity-list">{value.checks.map((c,i)=><li key={i}><b>{c.label}</b>
      <small>{c.passed ? "Passed" : "Awaiting proof"}{c.reference && ` · ${c.reference}`}</small>{c.detail && <small>{c.detail}</small>}</li>)}</ul>}
    {value.due_at && <p>Observation window ends {when(value.due_at,zone)}.</p>}
    {value.children.length>0 && <ul className="activity-list">{value.children.map(c=><li key={c.id}><a href={historyLink(c.id)}>{c.title}</a> · {label(c.status)}</li>)}</ul>}
    {value.inputs.length>0 && <details><summary>Results passed between steps</summary><ul className="activity-list">{value.inputs.map(r=><li key={r.consumer_id+r.producer_id}>{stepShort(r.producer)} → {stepShort(r.consumer)}
      {r.event_id && <small>Source event {r.event_id}</small>}</li>)}</ul></details>}
    {transitions.length>0 ? <ol className="activity-list">{transitions.map(e=><li key={e.id}>
      <b>{e.step ? stepShort(e.step) : e.entity==="card" ? "Card" : "Verification"}</b> · {e.prior ? label(e.prior)+" → " : ""}{label(e.state)}
      <small><time dateTime={e.at}>{when(e.at,zone)}</time></small></li>)}</ol> :
      <p>No transitions have been recorded since workflow history was enabled. Earlier activity remains in the event timeline.</p>}
    {before && <button type="button" className="btn" disabled={loading} onClick={()=>void earlier()}>{loading ? "Loading…" : "Show earlier transitions"}</button>}
    {error && <small role="alert">Earlier transitions could not be loaded. Try again.</small>}
  </details>;
}
