"use client";

import { TRACK_EVENT, cardLink } from "@/lib/tabs";
import { useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { cachePermission } from "@/lib/billing";
import { usd2 } from "@/lib/format";
import { act } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { useInspect } from "@/lib/inspect";
import type { BillingScope } from "@/lib/types";
import { SourcePlan } from "./WorkFindings";
import { stepShort } from "@/lib/words";
import { openFragment } from "@/lib/hash";

type WorkPlan = {
  result: string; why: string; template: string; template_version: number | null; cites: string[]; checks: string[];
  steps: { type: string; publishes?: boolean; input?:BillingScope }[]; buys: { what: string; max_usd: number }[]; publishes: { channel: string; count: number }[];
  run?: { agent?: boolean; claude_max_usd: number; show_me_first?: boolean; ask_before?: string[] };
  engineering?: { repo_label?: string; repo?: string; repo_path?: string; repo_key?: string };
};
type Preview = { includes_repair?:boolean; repair_option?:{repo:string;model:string;max_usd:number}|null; source_id: string; source_signature: string; template_id: string; plan_signature: string; plan: WorkPlan | null;
  preflight?: {ok:boolean; items: {name:string; ok:boolean; fix:string}[]}; options: { id: string; label: string }[]; tracking_id?: string | null; existing_id?: string | null; historical: boolean };

function QueueLink({fragment, children}:{fragment:string; children:React.ReactNode}) {
  const path = usePathname();
  return path === "/queue" ? <a href={`#${fragment}`}>{children}</a> : <Link href={`/queue#${fragment}`}>{children}</Link>;
}

export default function DecisionWork({ id, app, historical = false, continuation = false, onDone }: { id: string; app: string; historical?: boolean; continuation?: boolean; onDone?: (s: string) => void }) {
  const { refresh } = useEngine();
  const router = useRouter();
  const [template, pick] = useState("");
  const [includeRepair, setRepair] = useState(true);
  const [submitting, submit] = useState(false);
  const [problem, report] = useState("");
  const url = app ? `/api/engine/decision-work/${encodeURIComponent(id)}?app=${encodeURIComponent(app)}${includeRepair ? "&include_repair=true" : ""}${template ? "&template="+encodeURIComponent(template) : ""}` : null;
  const read = useInspect<Preview>(url);
  const data = read.data, plan = data?.plan;
  const scope = plan?.steps.find(s => s.type === "billing.evidence")?.input;
  const track = (target: string) => {
    window.dispatchEvent(new CustomEvent(TRACK_EVENT, { detail: { id: target } }));
    if (window.location.pathname === "/queue") openFragment(target);
    else router.push(cardLink(target));
  };
  const approve = async () => {
    if (!data || submitting) return;
    submit(true); report("");
    const result = await act("decision_work", id, { app, template_id: data.template_id, source_signature: data.source_signature, plan_signature: data.plan_signature, include_repair: !!data.includes_repair });
    if (!result.ok) {
      report(result.message);
      if (result.status === 409) read.retry();
    } else {
      const target = String(result.data.tracking_id);
      onDone?.(plan ? (result.data.reason ? "Work approved. "+String(result.data.reason) : "Work approved. Follow the worker in Live.") : "Answer saved. No work was requested.");
      await refresh();
      if (plan) track(target);
      else if (window.location.pathname === "/queue") openFragment(`history/${target}`);
    }
    submit(false);
  };
  const existing = data?.tracking_id || data?.existing_id;
  return <section className="decision-work" aria-label="Execution plan">
    <h3>{continuation ? "Continue the billing investigation" : historical ? "Follow-up work" : "Execution plan"}</h3>
    {continuation && <p>The app coding run made no change. Continue with a billing workflow that checks RevenueCat, Supabase and PostHog.</p>}
    {historical && <p>This decision recorded a Yes. No worker ran on the original card.</p>}
    {existing ? <QueueLink fragment={encodeURIComponent(existing)}>Open linked task →</QueueLink> : !data ? <p role="status">{read.error || "Reading the plan…"} {read.error && <button className="btn" onClick={read.retry}>Retry</button>}</p> : <>
      {data.options.length === 1 ? <span className="eyebrow">{data.options[0].label}</span> : <label className="inspect-label">Workflow template<select value={data.template_id} disabled={submitting} onChange={e => { report(""); pick(e.target.value); }}>{data.options.map(o => <option key={o.id} value={o.id}>{o.label}</option>)}</select></label>}
      {plan ? <>
        <p><b>{plan.result}</b></p>
        {data.repair_option && <label className="repair-pick"><input type="checkbox" checked={!!data.includes_repair}
          disabled={submitting} onChange={e=>{report(""); setRepair(e.target.checked);}} /> Include a scoped repair and verify purchase delivery</label>}
        {data.includes_repair && data.repair_option && <p className="inspect-note">Up to {usd2((plan.steps.find(s=>s.type==="billing.assess")?.input?.max_usd ?? 0)+data.repair_option.max_usd)} total, including
          {" "}{usd2(data.repair_option.max_usd)} for one repair in <b>{data.repair_option.repo}</b> using {data.repair_option.model}.
          {" "}{cachePermission(scope)} You review any draft pull request. Closure requires a subsequent production purchase and evidence for any release.</p>}
        {plan.template === "billing.reconcile" && !data.includes_repair && <p className="inspect-note"><b>Investigation only.</b>{" "}
          {data.repair_option ? "Any code repair will need separate approval." : <>A scoped coding repair is unavailable. Check the repository binding and the agent, model and budget in <QueueLink fragment="t-pipeline.fix">the repair template</QueueLink>.</>}</p>}

        {plan.engineering?.repo && <p className="inspect-note">Repository <b>{plan.engineering.repo_label || plan.engineering.repo}</b></p>}
        <SourcePlan scope={scope} />
        <ol className="work-steps">{plan.steps.map((s,i)=><li key={i}>{stepShort(s.type)}</li>)}</ol>
        <p className="inspect-note">{plan.steps.some(s=>s.type==="agent.code") ? "A coding agent can edit an isolated checkout, run checks and open a draft pull request. Release requires evidence." :
          "The worker follows these steps and pauses when it needs evidence or an operator."}
          {plan.template !== "billing.reconcile" && plan.run?.claude_max_usd != null && ` Model limit ${usd2(plan.run.claude_max_usd)}.`}
          {plan.template === "billing.reconcile" && !data.includes_repair && ` Investigation limit ${usd2(plan.steps.find(s=>s.type==="billing.assess")?.input?.max_usd ?? 0)}.`}</p>
        <details><summary>Scope and approval details</summary><p>{plan.why}</p>
          <ul className="work-steps">{plan.checks.map((s,i)=><li key={i}>{s}</li>)}{plan.cites.map((s,i)=><li key={`c${i}`}>{s}</li>)}</ul>
          <p>{plan.template} · v{plan.template_version ?? 0}</p>
          <details><summary>Full approved plan</summary><pre className="prompt-body">{JSON.stringify(plan,null,2)}</pre></details>
        </details>
      </> : <p className="inspect-note">Saves your answer without starting an execution task.</p>}
      {data.preflight && !data.preflight.ok && <div role="status"><b>Blocked before start</b>
        {data.preflight.items.filter(i=>!i.ok).map(i=><p key={i.name}>{i.name} · {i.fix}</p>)}
        <button type="button" className="text-link" onClick={read.retry}>Check again</button></div>}
      <button type="button" className="btn bg-accent !text-bg" disabled={submitting || data.preflight?.ok === false} onClick={() => void approve()}>{submitting ? "Saving…" : plan ? (data.includes_repair ? "Approve investigation and scoped repair" : plan.template === "billing.reconcile" ? "Approve investigation only" : historical ? "Approve and start follow-up" : "Yes, start this workflow") : "Record answer only"}</button>
    </>}
    {problem && <p role="alert">{problem}</p>}
  </section>;
}
