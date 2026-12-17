"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";
import { useAction, type Op } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { safeUrl, usd } from "@/lib/format";
import { columnFor, controls, PAUSE, type Placed } from "@/lib/queue";
import type { Action, ActionOp, Card, Result, Run } from "@/lib/types";
import { label } from "@/lib/words";
import ConfirmDialog from "../ConfirmDialog";
import { TweakForm } from "../Decide";
import { ExtLink } from "../engine/parts";
import EvidenceForm from "./EvidenceForm";
import { CodingFinding } from "./WorkFindings";
import Verification from "./Verification";
import DecisionWork from "./DecisionWork";
import { IcBad, IcOk } from "./bits";
import RaiseLimit from "./RaiseLimit";
import CodingAction from "./CodingAction";

type Ask = "post" | "stop" | null;
type Send = (op: Op, payload: object, done: (d: Record<string, unknown>) => string) => Promise<boolean>;
// What every control on the panel shares: the card, one way to send an action, the dialogs and where to go next.
type Ctl = { placed: Placed; run: Run; busy: boolean; send: Send; ask: (a: Ask) => void; goPlan: () => void; onDone: (t: string) => void; app: string | undefined };

function useCtl(placed: Placed, run: Run, goPlan: () => void, onDone: (t: string) => void) {
  const { card } = placed;
  const { busy, note, run: act } = useAction({ onDone });
  const [asking, ask] = useState<Ask>(null);
  const flowApp = useEngine().data.flow?.app;
  const send: Send = (op, payload, done) => act(op, op, card.id, payload, done);
  const posts = card.publishes.map((p) => `${p.count} on ${label(p.channel)}`).join(", ") || "nothing";
  const coding = card.step === "agent.code";
  const dialogs = (
    <>
      {asking === "post" && (
        <ConfirmDialog title={coding ? "Start the coding agent?" : "Post them now?"} confirmLabel={coding ? "Start agent" : "Yes, post them"} busy={!!busy} onConfirm={async () => { await send("resume", {}, (d) => `Resumed. It is now ${String(d.status)}.`); ask(null); }} onCancel={() => ask(null)}>
          <p>{coding ? "The agent will use the approved brief and budget to make changes in an isolated checkout, run checks and prepare a draft pull request." : `This publishes ${posts}.`}</p>
        </ConfirmDialog>
      )}
      {asking === "stop" && (
        <ConfirmDialog title="Stop this card?" confirmLabel="Yes, stop it" busy={!!busy} onConfirm={async () => { await send("stop", { reason: "stopped by the owner" }, () => "Stopped."); ask(null); }} onCancel={() => ask(null)}>
          <p>It ends here and does not run again. A new card would need its own Yes.</p>
        </ConfirmDialog>
      )}
    </>
  );
  const t: Ctl = { placed, run, busy: !!busy, send, ask, goPlan, onDone, app: card.app ?? run.app ?? flowApp };
  return { t, error: note && !note.ok ? note.text : null, dialogs };
}

export const actionOf = (card: Card, op: ActionOp) => card.actions?.find((a) => a.op === op);

// The Stop button in the run bar: shown while the card runs, when the engine lists Stop for it.
export function RunCtl({ placed, run, onDone }: { placed: Placed; run: Run; onDone: (t: string) => void }) {
  const { t, dialogs } = useCtl(placed, run, () => {}, onDone);
  const stop = actionOf(placed.card, "stop");
  if (placed.phase !== "running" || !stop) return null;
  return (
    <>
      <button type="button" className="qbtn" disabled={t.busy} onClick={() => t.ask("stop")}>{stop.label}</button>
      {dialogs}
    </>
  );
}

type Props = { a: Action; t: Ctl };

// One button with its hint underneath.
function Btn({ a, t, onClick }: Props & { onClick: () => void }) {
  return (
    <div className="act">
      <button type="button" className={`qbtn${a.primary ? " primary" : ""}`} disabled={t.busy} onClick={onClick}>{a.label}</button>
      {a.hint && <p className="muted hint">{a.hint}</p>}
    </div>
  );
}
// A form behind its button's label.
function Block({ a, open, children }: { a: Action; open?: boolean; children: ReactNode }) {
  return (
    <details open={open ?? a.primary ?? undefined} className="blk">
      <summary>{a.label}</summary>
      {a.hint && <p className="muted hint">{a.hint}</p>}
      {children}
    </details>
  );
}

// go, retry, resume and "I merged it" all ask the engine to run the card on; a preview hold asks first.
const Resume = ({ a, t }: Props) => (
  <Btn a={a} t={t} onClick={() => (a.op === "go" && t.placed.need === "preview" ? t.ask("post") : void t.send("resume", {}, (d) => `Resumed. It is now ${String(d.status)}.`))} />
);

// The agent version is a new waiting card: open it, so its quote and its yes are in front of the owner.
function AgentVersion({ a, t }: Props) {
  const make = async () => {
    let next: string | null = null;
    const ok = await t.send("agent_card", {}, (d) => { next = typeof d.mission_id === "string" ? d.mission_id : null; return "Made an agent version. It waits for your yes, with its quote."; });
    if (ok && next) window.location.hash = next;
  };
  return <Btn a={a} t={t} onClick={() => void make()} />;
}

const CursorEdits = ({ a, t }: Props) => (
  <Btn a={a} t={t} onClick={() => void t.send("cursor_edits", { app: t.app }, () => "Submitted for checks. Follow the worker in Live.")} />
);

// The step to clear is the card's paused one, unless the engine names it.
function ClearHold({ a, t }: Props) {
  const job = a.job_id ?? t.run.steps.find((s) => s.state === "paused")?.job_id;
  return job ? <Btn a={a} t={t} onClick={() => void t.send("clear_hold", { app: t.app, job_id: job }, () => "Cleared. The step runs again.")} /> : null;
}

// New evidence for a stopped coding step: on the recorded finding, or on the card's own coding report.
function RetryEvidence({ a, t }: Props) {
  const [evidence, setEvidence] = useState("");
  const f = t.run.investigation;
  const coding = t.placed.card.coding;
  if (f && !t.run.billing_recovery) {
    return (
      <Block a={a}>
        <form className="grid gap-2" onSubmit={async (e) => {
          e.preventDefault();
          if (await t.send("retry_finding", { app: t.app, job_id: f.job_id, recorded_at: f.recorded_at, evidence }, () => "Queued with the new evidence under the original approval.")) setEvidence("");
        }}>
          <label>What new evidence can the agent use within this brief?
            <textarea required maxLength={1000} value={evidence} onChange={(e) => setEvidence(e.target.value)} /></label>
          <button className="qbtn" disabled={t.busy || !evidence.trim()}>Retry with new evidence</button>
        </form>
      </Block>
    );
  }
  if (!f && coding && t.app) return <Block a={a}><CodingAction key={coding.job_id + coding.recorded_at} step={coding} app={t.app} send={t.send} busy={t.busy} /></Block>;
  return null;
}

// A pull request made outside this card. The owner looks at its changes first and accepts them for this card.
function AdoptPr({ a, t }: Props) {
  const [url, setUrl] = useState("");
  const [accepted, setAccepted] = useState(false);
  return (
    <Block a={a}>
      <form className="grid gap-2" onSubmit={async (e) => {
        e.preventDefault();
        if (await t.send("adopt_pr", { app: t.app, pr_url: url, accept_scope: true }, () => "Pull request recorded for this card.")) { setUrl(""); setAccepted(false); }
      }}>
        <label>Pull request link
          <input type="url" required maxLength={500} placeholder="https://github.com/owner/repo/pull/12" value={url} onChange={(e) => setUrl(e.target.value)} /></label>
        <label className="chk"><input type="checkbox" required checked={accepted} onChange={(e) => setAccepted(e.target.checked)} />
          I&apos;ve looked at this PR&apos;s changes and accept them for this card</label>
        <button className="qbtn" disabled={t.busy || !url.trim() || !accepted}>Use this pull request</button>
      </form>
    </Block>
  );
}

// Close the card as done, not needed, or a copy of another card of this app.
function Close({ a, t }: Props) {
  const q = useEngine().data.queue;
  const others = [...(q?.waiting ?? []), ...(q?.running ?? []), ...(q?.paused ?? []), ...(q?.results ?? [])].filter((c) => c.id !== t.placed.card.id);
  const [dup, setDup] = useState<string | null>(null); // null: the picker is closed
  const [note, setNote] = useState("");
  const close = (kind: string, text: string, extra: object = {}) => t.send("close", { app: t.app, kind, ...(note.trim() ? { note } : {}), ...extra }, () => text);
  return (
    <Block a={a}>
      <label>A few words (optional)<input maxLength={300} value={note} onChange={(e) => setNote(e.target.value)} /></label>
      <div className="row">
        <button type="button" className="qbtn" disabled={t.busy} onClick={() => void close("satisfied", "Closed: it was already done.")}>It&apos;s already done</button>
        <button type="button" className="qbtn" disabled={t.busy} onClick={() => void close("not_needed", "Closed: it was not needed.")}>Not needed</button>
        <button type="button" className="qbtn" aria-expanded={dup !== null} disabled={t.busy} onClick={() => setDup(dup === null ? "" : null)}>Duplicate of…</button>
      </div>
      {dup !== null && (
        <div className="row">
          <label>Which card<select value={dup} onChange={(e) => setDup(e.target.value)}>
            <option value="">Choose a card</option>
            {others.map((c) => <option key={c.id} value={c.id}>{c.title} ({c.id})</option>)}
          </select></label>
          <button type="button" className="qbtn" disabled={t.busy || !dup} onClick={() => void close("duplicate", "Closed as a duplicate.", { duplicate_of: dup })}>Close as a duplicate</button>
        </div>
      )}
    </Block>
  );
}

const Replan = ({ a, t }: Props) => (
  <Block a={a}>
    <TweakForm card={t.placed.card} busy={t.busy} onSend={(p) => void t.send("tweak", p, () => "A new card was made with your changes. It needs its own Yes; the old one is declined.")} />
  </Block>
);

const Record = ({ a, t }: Props) => (
  <Block a={a} open={a.primary ?? ["release", "review_evidence"].includes(t.placed.need ?? "")}>
    <EvidenceForm id={t.placed.card.id} release={a.op === "record_release"} webReview={a.op === "record_delivery" && t.placed.card.step === "web.result"} onDone={t.onDone} />
  </Block>
);

const Scout = ({ t }: Props) => <Link className="qbtn" href={t.placed.card.step === "outreach.call" ? "/scout#calls" : "/scout#emails"}>Open in Scout →</Link>;

const OpenPlan = ({ a, t }: Props) => <Btn a={a} t={t} onClick={t.goPlan} />;

// One small component per op the engine can list. An op that is not here has no control.
const CONTROLS: Record<Exclude<ActionOp, "stop">, (p: Props) => ReactNode> = {
  go: Resume, retry: Resume, resume: Resume, merged: Resume,
  answer: OpenPlan, approve: OpenPlan, scout: Scout,
  agent_version: AgentVersion, cursor_edits: CursorEdits, clear_hold: ClearHold,
  retry_evidence: RetryEvidence, adopt_pr: AdoptPr, replan: Replan, close: Close,
  raise_limit: ({ a, t }) => <Block a={a} open><RaiseLimit placed={t.placed} busy={t.busy} send={t.send} /></Block>,
  record_delivery: Record, record_release: Record,
};

// The box, the controls the engine listed (and only those), the error and the dialogs. Stop comes last, when listed.
function Frame({ placed, run, goPlan, onDone, idle, children }: { placed: Placed; run: Run; goPlan: () => void; onDone: (t: string) => void; idle?: boolean; children?: ReactNode }) {
  const { t, error, dialogs } = useCtl(placed, run, goPlan, onDone);
  const { buttons, forms, stop } = controls(placed.card.actions);
  const draw = (a: Action) => { const C = CONTROLS[a.op as keyof typeof CONTROLS]; return C && <C key={a.op} a={a} t={t} />; };
  return (
    <div className={`turn${idle ? " idle" : ""}`}>
      {children}
      {(buttons.length > 0 || stop) && (
        <div className="row">
          {buttons.map(draw)}
          {stop && <button type="button" className="qbtn ghost" disabled={t.busy} onClick={() => t.ask("stop")}>{stop.label}</button>}
        </div>
      )}
      {forms.map(draw)}
      {error && <p className="err" role="alert">{error}</p>}
      {dialogs}
    </div>
  );
}

// What the engine's reason means in one line. The buttons come from the engine's list, never from this.
const LEAD: Record<string, (p: Placed) => string> = {
  preview: (p) => (p.card.step === "agent.code" ? "The brief is ready. Review it before the coding agent starts." : `Review the prepared work before publishing (${p.card.publishes.map((x) => `${x.count} on ${label(x.channel)}`).join(", ") || "nothing"}).`),
  handoff: () => "Implementation is waiting on this brief. Use an agent version or complete the handoff and record the result.",
  retry: () => "A step failed or stopped. Finished steps keep their output.",
  go: () => "It waits for your go.",
  review: (p) => p.why ?? "A draft PR is waiting for your review.",
  look: (p) => `The agent stopped and needs your look.${p.why ? ` ${p.why.replace(PAUSE.look, "")}` : ""}`,
  limit: (p) => p.why ?? "A money limit stops it.",
  yes: () => "The card is made. Choose and approve it on the Plan tab.",
  answer: () => "This is a question. Answer it on the Plan tab.",
};

// The banner on top of the run: whose turn it is, and the buttons for it.
export default function Turn({ placed, onDone, goPlan, run, reconciled }: { reconciled?: boolean; run: Run; placed: Placed; onDone: (t: string) => void; goPlan: () => void }) {
  const { card, need, phase, bucket } = placed;
  const stopOn = useEngine().data.status?.stop;
  const frame = { placed, run, goPlan, onDone };

  if (bucket === "results" || phase === "done") {
    if (columnFor(placed) === "answered") return <p className="turn idle">The answer was saved. This record contains no execution steps.</p>;
    if (columnFor(placed) === "closed") return <p className="turn idle">{placed.why || "Closed without a completed run."}</p>;
    const r = card as Result;
    return (
      <div className="turn ok">
        <p><b>{label(r.verdict ?? "finished")}.</b> {r.numbers?.length ? `${r.numbers.map((n, i) => (i === 0 ? n.charAt(0).toUpperCase() + n.slice(1) : n)).join("; ")}. ` : ""}Cost {usd(r.cost_usd ?? 0)}.</p>
        {r.lesson && <p><b style={{ color: "var(--ink)" }}>Lesson:</b> {r.lesson}</p>}
        {r.next_step && <p className="muted">Next the app will propose: {r.next_step}</p>}
      </div>
    );
  }
  if (stopOn) return <div className="turn idle"><p><b>The stop switch is on.</b> Nothing runs until you switch it off.</p></div>;

  if (phase === "you") {
    if (need === "acceptance") return <Frame {...frame}><Verification run={run} editable onDone={onDone} /></Frame>;
    const f = run.investigation;
    const pr = need === "review" ? safeUrl(card.pr_url) : undefined;
    return (
      <Frame {...frame}>
        {f && need === "look" ? <>
          <h3>{f.category === "scope_conflict" ? "The brief conflicts with repository policy" : f.category === "already_satisfied" ? "The requested behavior is already present" : "Why the coding run stopped"}</h3>
          <p>{f.reason || f.body.split("\n").find((line) => line.trim()) || placed.why}</p>
          <CodingFinding run={run} />
          {run.billing_recovery && run.app && (reconciled ? <details><summary>Recheck billing with the agent</summary><p>The latest provider review verified the payer classification and local tracking totals. A new run refreshes those readings within the quoted budget.</p>
            <DecisionWork id={card.id} app={run.app} continuation onDone={onDone} /></details> : <DecisionWork id={card.id} app={run.app} continuation onDone={onDone} />)}
        </> : <>
          {card.coding?.mode === "finding" && !f && <><h3>Why the coding step stopped</h3><p>{card.coding.reason}</p></>}
          {card.coding?.mode === "handoff" && !f && card.coding.retry_context && <pre className="whitespace-pre-wrap break-words">{card.coding.retry_context}</pre>}
          <p><b>Your turn.</b> {LEAD[need ?? ""]?.(placed) ?? placed.why ?? ""}</p>
          {need === "review" && <p className="muted">{pr ? "The app never merges. Merging is yours." : "The engine has not sent the PR link yet. The app never merges: merging is yours."}</p>}
          {pr && <p><ExtLink href={pr}>Open the draft PR</ExtLink></p>}
          {need === "handoff" && card.handoff_path && <pre className="code" aria-label="The brief's path">{card.handoff_path}</pre>}
          {need === "preview" && card.step !== "agent.code" && <button type="button" className="qbtn" onClick={() => {
            const el = document.getElementById(`reel-preview-${card.id}`);
            if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
            else goPlan();
          }}>Open the preview</button>}
        </>}
      </Frame>
    );
  }
  if (phase === "blocked") {
    const items = card.preflight?.items ?? [];
    const bad = items.some((i) => !i.ok);
    return (
      <Frame {...frame}>
        <p><b>Blocked.</b> {bad ? "The following checks need attention." : placed.why ?? card.pause_reason ?? "It is blocked."}</p>
        {bad && (
          <ul className="pre">
            {items.map((i) => <li key={i.name}>{i.ok ? <IcOk /> : <IcBad />}<span><span className="sr">{i.ok ? "Ready: " : "Missing: "}</span>{i.name}{!i.ok && i.fix ? <span className="muted">. {i.fix}</span> : null}</span></li>)}
          </ul>
        )}
      </Frame>
    );
  }
  if (phase === "stalled") return <Frame {...frame}><p><b>Stalled.</b> It stopped answering. The worker tries it again by itself.</p></Frame>;
  if (phase === "ready") return <Frame {...frame} idle><p><b>Queued.</b> {placed.why ?? "It waits for a free slot."}</p></Frame>;
  if (phase === "results") return <Frame {...frame} idle><p><b>{run.billing_report ? "Following up." : "Measuring."}</b> {placed.why ?? "Waiting for the next scheduled measurement."}</p></Frame>;
  return null;
}
