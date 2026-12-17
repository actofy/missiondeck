"use client";

import { useState, type FormEvent } from "react";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";

export default function EvidenceForm({ id, release, webReview, onDone }: { id: string; release?: boolean; webReview?: boolean; onDone: (message: string) => void }) {
  const { data } = useEngine();
  const { busy, note, run } = useAction({ onDone });
  // The engine fills in what it already knows (the pull request, its merge commit, the checks the agent ran); he only confirms.
  const known = release ? [...(data.queue?.paused ?? []), ...(data.queue?.running ?? [])].find((c) => c.id === id)?.release_prefill : null;
  const [summary, setSummary] = useState(known?.checks ?? ""), [ref, setRef] = useState(known?.pr_url ?? ""), [version, setVersion] = useState(known?.version ?? "");
  const app = data.flow?.app;
  const save = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault(); if (!app || busy) return;
    await run("evidence", release ? "release_evidence" : "review_evidence", id, release ? { app, version, pr_url: ref, checks: summary } : { app, summary, reference: ref },
      (d) => release ? "Release evidence recorded. Follow the measurement in Live." : d.status === "done" ? "Outcome recorded. The task is closed." : "Evidence recorded. The worker will verify the review.");
  };
  return <form className="evidence-form" onSubmit={save}>
    <p>{release ? "Record the deployed version. The worker can reuse a pull request and passing checks already recorded for this task." : webReview ? "Describe the implemented change and passing checks, then link its pull request." : "Record the finding and where the reviewer can verify it."}</p>
    {release && <label className="inspect-label">Release version or deployment ID<input required maxLength={160} value={version} onChange={e=>setVersion(e.target.value)}/></label>}
    <label className="inspect-label">{release ? "Passing checks or test run" : webReview ? "Completed change and passing checks" : "Review finding"}<textarea required={!release} maxLength={1500} value={summary} onChange={e=>setSummary(e.target.value)} placeholder={release ? "Required unless the agent already recorded passing checks" : undefined} /></label>
    <label className="inspect-label">{release ? "Reviewed pull request URL" : webReview ? "Pull request URL" : "Evidence reference"}<input type={release || webReview ? "url" : "text"} required={!release} maxLength={500} value={ref} onChange={e=>setRef(e.target.value)} /></label>
    {note && !note.ok && <p role="alert">{note.text}</p>}
    <button type="submit" className="qbtn primary" disabled={!app || !!busy}>{busy ? "Saving…" : release ? "Record release" : "Submit evidence"}</button>
  </form>;
}
