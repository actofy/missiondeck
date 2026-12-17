"use client";

import { cardLink } from "@/lib/tabs";
import { useState } from "react";
import Link from "next/link";
import { useEngine } from "@/lib/engine";
import type { AiUsage } from "@/lib/types";
import { assignedTasks, modelName, modelProvider, openaiSummary, providerName, receipts, taskCost } from "@/lib/task-costs";
import { Section, SectionHead } from "../engine/parts";

const cell = "px-3 py-2.5 align-top";
const button = "rounded-md border border-line px-3 py-1.5 text-sm aria-pressed:border-ink aria-pressed:bg-ink aria-pressed:text-bg";
const PAGE = 8;
const scopes = {workspace:"Workspace activity", unassigned:"No workspace recorded", other:"Combined total"};

function TaskName({id, title}: {id: string | null; title: string}) {
  return id ? <Link className="font-medium underline decoration-dotted underline-offset-4" href={cardLink(id)}>{title}</Link> : <span className="font-medium">{title}</span>;
}

function RoutingNote({r}: {r: AiUsage}) {
  const openai = r.totals.openai;
  if (!openai) return null;
  const roles = Object.entries(r.default_models);
  const gpt = roles.filter(([,m]) => modelProvider(m) === "openai").map(([role]) => role);
  return <aside className="rounded-lg border border-line bg-bg p-3 text-sm" aria-label="OpenAI usage explanation">
    <h3 className="font-semibold">{openaiSummary(openai)}</h3>
    <p className="mt-1">{receipts(openai.receipts)} across all workspaces · {taskCost(openai.usd)} recorded. A saved key alone incurs no charge.</p>
    <p className="mt-1 text-muted">{roles.length > 0 && roles.every(([,m]) => modelProvider(m) === "anthropic") ? `All ${roles.length} default roles use Claude.` :
      gpt.length ? `GPT is configured for ${gpt.join(", ")}.` : "No default role is assigned to GPT."}{" "}
      {r.chatgpt_search === null ? "This workspace has no Search panel." : <>The optional <a className="underline" href="#settings-search-engines">ChatGPT Search panel</a> is {r.chatgpt_search ? "switched on" : "switched off"}.</>}
    </p>
  </aside>;
}

export default function TaskCosts({initialProvider}: {initialProvider: string}) {
  const {data, failed, retry} = useEngine();
  const report = data["ai-usage"];
  const [view, setView] = useState<"recorded" | "assigned">("recorded");
  const [provider, setProvider] = useState(initialProvider);
  const [limit, setLimit] = useState(PAGE);
  const actual = report?.tasks.filter(t => provider === "all" || t.provider === provider) ?? [];
  const assigned = report ? assignedTasks(report, data.schedules?.jobs ?? [], provider) : [];
  const count = view === "recorded" ? actual.length : assigned.length;
  const period = report && new Intl.DateTimeFormat("en-US",{month:"long", year:"numeric", timeZone:"UTC"}).format(new Date(report.month+"-01T00:00:00Z"));
  return <Section id="settings-task-costs" className="span-all min-w-0 scroll-mt-20">
    <SectionHead id="settings-task-costs-h" tag="Task usage" title="AI costs by task" />
    {!report ? <p role="status">{failed ? <>Task usage is unavailable. <button type="button" className="underline" onClick={retry}>Retry</button></> : "Reading task usage…"}</p> : <>
      <p className="text-sm text-muted">{period} (UTC) · Showing task names for <b>{report.app}</b>. Totals include all workspaces and cover only usage recorded by Command Center.</p>
      <RoutingNote r={report} />
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-wrap gap-1" role="group" aria-label="Task cost view">
          {(["recorded","assigned"] as const).map(v => <button type="button" key={v} className={button} aria-pressed={v === view} onClick={() => {setView(v); setLimit(PAGE);}}>{v === "recorded" ? "Recorded costs" : "Model assignments"}</button>)}
        </div>
        <label className="flex items-center gap-2 text-sm">Provider
          <select aria-label="Filter by provider" className="rounded-md border border-line bg-bg px-2 py-1.5" value={provider} onChange={e => {setProvider(e.target.value); setLimit(PAGE);}}>
            <option value="all">All providers</option>{Object.keys(report.totals).map(p => <option key={p} value={p}>{providerName(p)}</option>)}
          </select>
        </label>
      </div>
      {view === "recorded" ? <>
        <p className="text-sm"><strong>{taskCost(actual.reduce((n,t) => n+t.usd, 0))}</strong> across {receipts(actual.reduce((n,t) => n+t.receipts, 0))}. A receipt can cover a full agent session.</p>
        {actual.length > 0 ? <div className="min-w-0 overflow-x-auto">
          <table className="w-full min-w-[540px] text-left text-sm">
            <caption className="sr-only">Recorded AI costs by task and provider, highest cost first</caption>
            <thead className="text-xs text-muted"><tr>{["Task or activity","Recorded cost","Provider and model","Receipts"].map(h => <th scope="col" className={cell} key={h}>{h}</th>)}</tr></thead>
            <tbody>{actual.slice(0,limit).map((t,i) => <tr key={`${t.provider}/${t.mission_id ?? t.scope}/${t.title}/${i}`} className="border-t border-line">
              <td className={cell}><TaskName id={t.mission_id} title={t.title}/><small className="block text-muted">{t.mission_id ? "Queue task" : scopes[t.scope]}</small></td>
              <td className={cell + " font-semibold tabular-nums whitespace-nowrap"}>{taskCost(t.usd)}</td>
              <td className={cell}>{providerName(t.provider)}{t.scope !== "other" && t.models.map((m,j) => <small key={j} className="block text-muted">{m.model ? modelName(m.model) : "Model not recorded"}{t.models.length > 1 ? " · " + taskCost(m.usd) : ""}</small>)}</td>
              <td className={cell + " tabular-nums"}>{t.receipts.toLocaleString("en-US")}</td>
            </tr>)}</tbody>
          </table>
        </div> : <p className="rounded-lg border border-line p-4 text-sm">No receipts recorded for {provider === "all" ? "these providers" : providerName(provider)} in {period}.</p>}
      </> : <>
        <p className="text-sm text-muted">Queue cards show their saved model assignments and recorded cost this month. Schedules show their model roles and an estimate for the whole run when available. A configured task can have no receipts.</p>
        {!data.schedules && <p className="text-sm text-muted" role="status">{failed ? "Schedule assignments are unavailable." : "Reading scheduled tasks…"}</p>}
        {assigned.length > 0 ? <div className="min-w-0 overflow-x-auto"><table className="w-full min-w-[540px] text-left text-sm">
          <caption className="sr-only">Current model assignments for {report.app}</caption>
          <thead className="text-xs text-muted"><tr>{["Task","Assigned models","Cost information"].map(h => <th scope="col" className={cell} key={h}>{h}</th>)}</tr></thead>
          <tbody>{assigned.slice(0,limit).map(t => <tr key={t.key} className="border-t border-line"><td className={cell}><TaskName id={t.mission} title={t.title}/><small className="block text-muted">{t.state}</small></td>
            <td className={cell}>{t.calls.map(c => <div key={c.role+c.model} className="mb-1">{providerName(modelProvider(c.model))} <small className="text-muted">· {c.role}</small><small className="block text-muted">{modelName(c.model)}{c.note && ` · ${c.note}`}</small></div>)}</td>
            <td className={cell}>{t.cost}</td></tr>)}</tbody>
        </table></div> : data.schedules && <p className="text-sm">No matching AI task assignments for this workspace.</p>}
      </>}
      {count > PAGE && <div className="flex flex-wrap items-center gap-3 text-sm">
        <span className="text-muted">Showing {Math.min(limit,count)} of {count}</span>
        <button className="btn" type="button" onClick={() => setLimit(limit >= count ? PAGE : limit + PAGE)}>{limit >= count ? "Show fewer" : "Show more tasks"}</button>
      </div>}
    </>}
  </Section>;
}
