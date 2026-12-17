"use client";

import { useEffect, useMemo, useState } from "react";
import { useZone } from "@/lib/engine";
import { usd } from "@/lib/format";
import { beat, type Placed } from "@/lib/queue";
import { historyHash } from "@/lib/tabs";
import { modelsOf, nodeStates, stepEvents, workerKind } from "@/lib/stepmap";
import { stepShort } from "@/lib/words";
import { Receipt } from "../PromptScreen";
import { useReducedMotion } from "../market/bits";
import CollectedEvidence from "./CollectedEvidence";
import { Ecg, TemplateChip } from "./bits";
import StepMap, { type MapNode } from "./StepMap";
import Turn, { RunCtl } from "./Turn";
import TrackingCheck from "./TrackingCheck";
import Verification from "./Verification";
import { BillingFinding, ProviderReview, latestProviderReview } from "./WorkFindings";
import WorkflowStatus from "./WorkflowStatus";
import CardFlow, { REEL_TEMPLATES } from "./pipeline/CardFlow";
import Made from "./run/Made";
import NodeBox from "./run/NodeBox";
import Reads from "./run/Reads";
import Trace, { ms } from "./run/Trace";
import { useRun, useSecond } from "./useRun";

const clock = (s: number) => { s = Math.max(0, Math.round(s)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

// The Now line types itself out, unless the owner asks for less motion. Screen readers get the whole line at once.
function Typed({ text }: { text: string }) {
  const [n, setN] = useState(text.length);
  const reduce = useReducedMotion();
  useEffect(() => {
    let i = 0;
    const first = setTimeout(() => setN(reduce ? text.length : 0), 0);
    if (reduce) return () => clearTimeout(first);
    const t = setInterval(() => {
      i = Math.min(text.length, i + 4);
      setN(i);
      if (i >= text.length) clearInterval(t);
    }, 16);
    return () => { clearTimeout(first); clearInterval(t); };
  }, [text, reduce]);
  return (
    <p className="now">
      <span className="sr">{text}</span>
      <span aria-hidden="true">{text.slice(0, n)}{n < text.length && <span className="cursor" />}</span>
    </p>
  );
}

export default function RunLive({ placed, onDone, goPlan }: { placed: Placed; onDone: (t: string) => void; goPlan: () => void }) {
  const { card } = placed;
  const zone = useZone();
  const { run, events, failed, at } = useRun(card.id);
  const phase = run?.phase ?? placed.phase;
  const working = phase === "running" || phase === "stalled";
  const now = useSecond(working);
  const [sel, setSel] = useState<number | null>(null);
  const nodes: MapNode[] = useMemo(() => {
    if (!run) return [];
    const st = nodeStates(run.steps, run.need, run.phase);
    return run.steps.map((s, i) => {
      const ev = stepEvents(events, s.type, s.job_id);
      return { id: String(i), kind: workerKind(s.type, ev), name: stepShort(s.type), state: st[i], model: modelsOf(ev).join(", "), out: s.job_id && s.job_id === run.investigation?.job_id ? "No code changed" : (s.note ?? "") };
    });
  }, [run, events]);

  if (!run && failed) return <div className="live"><p role="status" className="turn">The run record is not available yet. The engine may not have this part yet, or it is not answering.</p></div>;
  if (!run) return <div className="live"><p role="status" className="empty">Reading the run…</p></div>;

  const hb = run.heartbeat_s != null ? run.heartbeat_s + Math.max(0, (now - at) / 1000) : null;
  const b = beat(hb, working);
  const newest = events.length ? events[events.length - 1] : null;
  const nowText = newest ? newest.text : card.now?.text ?? run.phase_why ?? "Nothing yet.";
  const spent = run.spent_usd ?? card.spent_usd ?? 0;
  const max = card.quote?.total_max_usd ?? run.max_usd ?? card.costs.max_usd ?? 0;
  const pctSpent = max > 0 ? Math.min(100, (spent / max) * 100) : 0;
  const first = events.length ? ms(events[0].at) : NaN;
  const last = events.length ? ms(events[events.length - 1].at) : NaN;
  const secs = Number.isNaN(first) ? null : ((working ? now : last) - first) / 1000;
  const provider = latestProviderReview(events);
  const reconciled = !!(provider?.classification_complete && provider.tracking_complete && provider.posthog?.local_collection?.matches);
  const step = sel !== null && sel < run.steps.length ? sel : null;
  const bad = working && !b.live;

  return (
    <div className="live">
      {run.parent_id && <a href={historyHash(run.parent_id)}>View originating task and evidence →</a>}
      <ProviderReview events={events} />
      <WorkflowStatus value={run.workflow} /><TrackingCheck check={run.billing_followup} />
      <BillingFinding report={run.billing_report} />
      <Turn placed={placed} onDone={onDone} goPlan={goPlan} run={run} reconciled={reconciled} />
      {run.need !== "acceptance" && <Verification run={run} />}
      <p className="os" style={{ margin: 0 }}>{(run.template_key || card.template_key || card.template) ? <>Runs on <TemplateChip card={{ ...card, ...(run.template_key ? { template_key: run.template_key } : {}), template_version: run.template_version ?? card.template_version }} />: the flow below is this template&apos;s.</> : "No template is recorded for this card, so the steps below are only its own."}</p>
      <div className="runbar">
        <div className="runbar">
          <span className="stat">
            <span className="lab">Heartbeat</span>
            <span className="row" role="status"><Ecg live={working && b.live} bad={bad} /><b>{b.live ? "live" : b.text}</b></span>
          </span>
          <span className="stat"><span className="lab">Run time</span><b>{secs === null ? "not started" : clock(secs)}</b></span>
          <span className="meter">
            <span className="lab">Cost against the quote</span>
            <span className="bar"><i style={{ width: `${pctSpent.toFixed(1)}%` }} /></span>
            <span className="mr num"><span>{usd(spent)} spent</span><span>{max > 0 ? `stops and asks at ${usd(max)}` : "no spend allowed"}</span></span>
          </span>
        </div>
        <div className="ctl"><RunCtl placed={placed} run={run} onDone={onDone} /></div>
      </div>

      {REEL_TEMPLATES.has(card.template ?? "") ? <CardFlow id={card.id} /> : <StepMap nodes={nodes} selected={step === null ? null : String(step)} onSelect={(id) => setSel(sel === Number(id) ? null : Number(id))} />}
      {step !== null && !REEL_TEMPLATES.has(card.template ?? "") && (
        <div style={{ display: "grid", gap: 8 }}>
          <NodeBox run={run} nodes={nodes} i={step} events={events} zone={zone} />
          <div className="row"><button type="button" className="qbtn ghost" onClick={() => setSel(null)}>Close this step</button></div>
        </div>
      )}

      <CollectedEvidence events={events} />
      <details className="inspect-pane"><summary>Prompt receipts · {run.prompt_uses?.length ?? 0}</summary>
        {run.prompt_uses?.length && run.app ? run.prompt_uses.map((u) => <Receipt key={u.id} use={u} app={run.app!} />) :
          <p className="inspect-note">{events.some(e => e.kind === "agent" && e.step === "agent.code") ? "The coding agent used the saved engineering brief. This run has no separate named prompt receipt." : "No named prompt receipt has been recorded for this task."}</p>}
      </details>
      <div className="panes">
        <section className="pane" aria-label="What it is doing">
          <h3 className="lab">Now</h3>
          <Typed text={nowText} />
          {run.phase_why && newest && <p className="os">{run.phase_why}</p>}
          <h3 className="lab">Trace <span>every event, newest last</span></h3>
          <Trace events={events} zone={zone} />
        </section>
        <section className="pane" aria-label="What it reads and its connections"><Reads card={card} using={working && b.live} /></section>
        <section className="pane" aria-label="What is being made"><Made card={card} placed={placed} events={events} /></section>
      </div>
    </div>
  );
}
