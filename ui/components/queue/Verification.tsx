import { useState, type FormEvent } from "react";
import { useAction } from "@/lib/act-client";
import { safeUrl } from "@/lib/format";
import type { Run } from "@/lib/types";

const labels:Record<string,string> = {awaiting_collector:"Waiting for the released collector check",collector_regressed:"Collector regression detected",awaiting_release:"Waiting for release evidence",awaiting_acceptance:"Production check needed",failed:"Production check failed",
  observing:"Observing the released change",awaiting_metrics:"Waiting for post-release data",ready:"Ready for the scheduled review",verified:"Production check passed",historical:"Closed before production checks were recorded"};
export default function Verification({run,editable=false,onDone}: {run:Run;editable?:boolean;onDone?:(s:string)=>void}) {
  const [outcome,choose]=useState(""), [summary,describe]=useState(""), [reference,link]=useState("");
  const {busy,note,run:send}=useAction({onDone});
  const error = note && !note.ok ? note.text : "";
  const v=run.verification;
  if (!v || (!v.release && v.state!=="historical" && !v.receipt_error)) return null;
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!v?.release || !run.app || !outcome || busy) return;
    await send("check","acceptance",run.mission_id,{app:run.app,version:v.release.version,passed:outcome==="pass",summary,reference},()=>"Production check recorded.");
  }
  const evidence = safeUrl(v.acceptance?.reference), pr = safeUrl(v.release?.pr_url);
  return <section className="work-finding inspect-pane"><span className="eyebrow">Release verification</span><h3>{labels[v.state] || v.state}</h3>
    <p>{v.criterion}</p>{v.release && <p>{v.release.version} · {v.release.shipped_at.slice(0,10)} {pr && <>· <a href={pr} rel="noreferrer" target="_blank">Reviewed change</a></>}</p>}
    {v.release?.checks && <p>Build checks · {v.release.checks}</p>}
    {v.acceptance && <p><b>{v.acceptance.passed ? "Passed" : "Failed"}</b> · {v.acceptance.summary} · {v.acceptance.source === "local_ci" ? "CI" : "Owner"} · {v.acceptance.checked_at.slice(0,10)} {evidence && <a href={evidence} rel="noreferrer" target="_blank">View evidence</a>}</p>}
    {v.due_at && <p>Earliest closure · <time dateTime={v.due_at}>{v.due_at.replace("T"," ").replace("Z"," UTC")}</time>{v.metric && ` · Measure ${v.metric}`}</p>}
    {v.receipt_error && <p role="alert">{v.receipt_error}</p>}
    {editable && v.release && <form className="evidence-form" onSubmit={submit}>
      <label className="inspect-label">Production check<select required value={outcome} onChange={e=>choose(e.target.value)}><option value="">Choose result</option><option value="pass">Passed</option><option value="fail">Failed</option></select></label>
      <label className="inspect-label">What happened in this release?<textarea required minLength={12} maxLength={1500} value={summary} onChange={e=>describe(e.target.value)} /></label>
      <label className="inspect-label">Production test or artifact link<input type="url" required maxLength={500} value={reference} onChange={e=>link(e.target.value)} /></label>
      {error && <p role="alert">{error}</p>}<button type="submit" className="qbtn primary" disabled={!!busy}>{busy?"Saving…":"Record production check"}</button>
    </form>}</section>;
}
