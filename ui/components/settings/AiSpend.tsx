"use client";

import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { usd, spentUsd } from "@/lib/format";
import type { ProviderPricing, ProviderSpend, RateRow } from "@/lib/types";
import TaskCosts from "./TaskCosts";
import ClaudeRuns from "./ClaudeRuns";
import { receipts } from "@/lib/task-costs";
import { Section, SectionHead } from "../engine/parts";

const rate = (n: number) => "$" + n.toLocaleString("en-US", { maximumFractionDigits: 6 });

function RateTable({ title, rows, middle }: { title: string; rows: [string, RateRow][]; middle: string }) {
  if (!rows.length) return null;
  return <div className="min-w-0 overflow-x-auto">
    <table className="w-full text-left text-xs">
      <caption className="pb-1 text-left font-semibold">{title} · USD per million tokens</caption>
      <thead><tr>{["Model", "Input", middle, "Output"].map(h => <th key={h} className="p-1" scope="col">{h}</th>)}</tr></thead>
      <tbody>{rows.map(([model, rates]) => <tr key={model} className="border-t border-line">
        <th className="p-1 font-normal" scope="row">{model}</th>
        {rates.map((n, col) => <td key={col} className="p-1 tabular-nums">{rate(n)}</td>)}
      </tr>)}</tbody>
    </table>
  </div>;
}

function Provider({ id, spec, spend, count, inspect }: { count?: number; inspect: (id: string) => void; id: string; spec: ProviderPricing; spend: ProviderSpend }) {
  const [amount, edit] = useState<string | null>(null);
  const { busy, note, run } = useAction();
  const message = note?.text ?? "";
  const cap = spend.cap_usd ?? 0;
  const rows = Object.entries(spec.text);
  for (const [model, tier] of Object.entries(spec.long_context)) rows.push([`${model} (over ${tier.above.toLocaleString("en-US")} input tokens)`, tier.rates]);
  const save = async () => {
    if (busy || amount == null || !amount.trim()) return;
    if (await run("budget", "provider_budget", id, { cap_usd: Number(amount) }, () => "Monthly budget saved.")) edit(null);
  };
  return <article className="grid min-w-0 content-start gap-3 rounded-xl border border-card-line bg-panel p-4" aria-label={spec.name + " budget"}>
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h3 className="text-lg font-semibold">{spec.name}</h3>
      <small className="text-muted">{spec.key_saved ? "API key saved" : "No API key saved"}</small>
    </div>
    <p className="m-0"><b className="figure text-xl">{spentUsd(spend.month_usd)}</b> <span className="text-sm text-muted">spent of {usd(cap)} this month</span></p>
    <a href="#settings-task-costs" onClick={() => inspect(id)} className="w-fit text-sm underline underline-offset-4">View {spec.name} task costs{count !== undefined && ` · ${receipts(count)}`}</a>
    <progress className="h-1.5 w-full accent-current" value={Math.min(spend.month_usd, cap)} max={cap || 1} aria-label={spec.name + " monthly budget used"} />
    <p className="text-xs text-muted">{cap === 0 ? "Paid calls are off." : spend.month_usd >= cap ? "Budget reached. New paid calls are blocked." : `${usd(cap - spend.month_usd)} remaining.`}</p>
    {amount === null ? <button className="btn justify-self-start" type="button" onClick={() => { edit(String(cap)); }}>Edit {spec.name} budget</button> :
      <form className="flex flex-wrap items-end gap-2" onSubmit={e => { e.preventDefault(); void save(); }}>
        <label className="grid gap-1 text-xs">{spec.name} monthly budget (USD)
          <input type="number" className="max-w-40 rounded border border-line bg-bg px-2 py-1 text-base" step=".01" min="0" required value={amount} disabled={!!busy} onChange={e => edit(e.target.value)} autoFocus />
        </label>
        <button className="btn" disabled={!!busy} type="submit">{busy ? "Saving…" : "Save budget"}</button>
        <button className="btn" disabled={!!busy} type="button" onClick={() => { edit(null); }}>Cancel</button>
      </form>}
    {message && <p role="status" className="text-sm">{message}</p>}
    <details className="border-t border-line pt-2"><summary className="cursor-pointer">Model and tool rates</summary>
      <div className="mt-3 grid gap-3">
        <p className="text-xs text-muted">Configured standard rates used for estimates. Credits, taxes and account-specific pricing can change your invoice.</p>
        <RateTable title="Text" rows={rows} middle="Cached input" />
        <RateTable title="Images (text and image inputs)" rows={Object.entries(spec.image)} middle="Image input" />
        {spec.cache_write_factor != null && <p className="text-xs">Five-minute cache writes cost {spec.cache_write_factor}× the input rate.</p>}
        <p className="text-xs">Web search costs {rate(spec.search_usd)} per call plus tokens.</p>
        <a className="text-sm underline" href={spec.source} target="_blank" rel="noreferrer">{spec.name} pricing documentation</a>
      </div>
    </details>
  </article>;
}

export default function AiSpend() {
  const {data} = useEngine();
  const [selection, select] = useState({provider:"all", version:0});
  const rates = data.settings?.provider_pricing;
  const spend = data.status?.spend_by_provider;
  return <><Section id="settings-spend" className="span-all">
    <SectionHead id="settings-spend-h" tag="API usage" title="AI providers and budgets" />
    <p className="reading text-sm text-muted">These estimates cover calls recorded by Command Center across all workspaces in the UTC calendar month. Each provider has a separate budget. Set it to $0 to stop new paid calls. Existing task limits still apply.</p>
    {rates && spend ? <div className="grid items-start gap-3 sm:grid-cols-2">
      {Object.entries(rates).map(([id,spec]) => spend[id] && <Provider key={id} id={id} spec={spec} spend={spend[id]} count={data["ai-usage"]?.totals[id]?.receipts} inspect={provider => select(s => ({provider, version:s.version + 1}))} />)}
    </div> : <p className="text-muted">Provider budgets are unavailable until the engine reports them.</p>}
  </Section>
    {data["ai-usage"]?.reliability && <ClaudeRuns report={data["ai-usage"]} />}
    <TaskCosts key={selection.version} initialProvider={selection.provider} /></>;
}
