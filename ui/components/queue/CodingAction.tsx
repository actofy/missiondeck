"use client";

import { useState } from "react";
import type { CodingStep } from "@/lib/types";

type Send = (op: "coding_finding" | "retry_finding", payload: object, ok: (d: Record<string, unknown>) => string) => Promise<boolean>;

// A coding step that stopped with no change (a handler's report, or a manual handoff). Evidence retries the same approved step; nothing here widens the approval.
export default function CodingAction({ step, app, send, busy }: { step: CodingStep; app: string; send: Send; busy: boolean }) {
  const [note, setNote] = useState("");
  const finding = step.mode === "finding";
  const submit = () => send(finding ? "retry_finding" : "coding_finding",
    { app, job_id: step.job_id, recorded_at: step.recorded_at, [finding ? "evidence" : "report"]: note },
    (d) => finding ? (d.status === "paused" ? "The updated brief is ready for the coding session." : "The coding step was queued with your evidence.") : "Finding saved. The task is paused.");
  return <div className="grid gap-2">
    {step.mode === "finding"
      ? <details><summary>Read the coding report</summary>
          <p>{step.category.replaceAll("_", " ")} · Checks {step.checks?.replaceAll("_", " ") || "unreported"}</p>
          <pre className="whitespace-pre-wrap break-words">{step.body}{step.truncated && " … (excerpt)"}</pre></details>
      : step.retry_context && <pre className="whitespace-pre-wrap break-words">{step.retry_context}</pre>}
    <details open={finding || undefined}>
      <summary>{finding ? "New evidence for the approved task" : "Report why no code changed"}</summary>
      <form className="grid gap-2" onSubmit={async (event) => { event.preventDefault(); if (await submit()) setNote(""); }}>
        <label>{finding ? "What changed since the last attempt? A change in scope needs a new approval." : "Paste the reason and supporting evidence from the session."}
          <textarea className="w-full" value={note} onChange={(event) => setNote(event.target.value)} maxLength={finding ? 1000 : 2000} required /></label>
        <button className="qbtn" disabled={busy || !note.trim()}>{finding ? "Retry with new evidence" : "Record no code change"}</button>
      </form>
    </details>
  </div>;
}
