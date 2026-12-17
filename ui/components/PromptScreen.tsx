"use client";

import { historyLink, templateLink } from "@/lib/tabs";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { useEngine } from "@/lib/engine";
import { useInspect } from "@/lib/inspect";
import type { PromptUse } from "@/lib/types";

type Item = { name: string; title: string; area: string; templates: string[]; schedules: string[] };
type Preview = { name: string; body: string; source: string; version: number | null; version_url?: string; trace_url?: string };
type Catalog = { app: string; console: string | null; items: Item[] };
export function ReadState({ error, retry }: { error?: string; retry: () => void }) {
  return <p className="inspect-note" role="status">{error || "Reading from the engine…"} {error && <button className="text-link" onClick={retry}>Try again</button>}</p>;
}
function Body({ row }: { row: Preview }) {
  return <><p className="meta-line"><span className="signal">{row.source}</span>{row.version_url
    ? <a href={row.version_url} target="_blank" rel="noreferrer">Open v{row.version} in Langfuse ↗</a>
    : row.version !== null && <span>v{row.version}</span>}
    {row.trace_url && <a href={row.trace_url} target="_blank" rel="noreferrer">Open trace ↗</a>}</p><code className="prompt-path">{row.name}</code><pre className="prompt-body">{row.body}</pre></>;
}
function PreviewPanel({ item, scope }: { item: Item; scope: string }) {
  const r = useInspect<Preview>(`/api/engine/prompts/preview?app=${scope}&name=${encodeURIComponent(item.name)}`);
  return <article className="inspect-pane"><span className="eyebrow">Current instructions</span><h2>{item.title}</h2>
    {item.templates.length > 0 && <p className="meta-line">Related templates {item.templates.map((t) => <Link key={t} href={templateLink(t)}>{t}</Link>)}</p>}
    {r.data ? <Body row={r.data} /> : <ReadState {...r} />}</article>;
}
export function Receipt({ use, app }: { use: PromptUse; app: string }) {
  const [open, setOpen] = useState(false);
  const r = useInspect<Preview>(open ? `/api/engine/prompts/uses/${use.id}?app=${encodeURIComponent(app)}` : null);
  return <div className="receipt"><button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
    <span><b>{use.name.split("/").pop()}</b><small>{use.at.replace("T", " ").replace("Z", " UTC")} · {use.model}</small></span>
    <span>{open ? "Close" : "Inspect"}</span></button>{open && <div className="receipt-inner">
      <p className="meta-line">{use.role} · ${use.cost_usd.toFixed(4)} · {use.trace_id ? `Trace ${use.trace_id}` : "No Langfuse trace recorded"}</p>
      {use.mission_id && <Link href={historyLink(use.mission_id)}>Open task history</Link>}
      {r.data ? <Body row={r.data} /> : <ReadState {...r} />}</div>}</div>;
}
function Usage({ app }: { app: string }) {
  const [pages, setPages] = useState<number[]>([]);
  const before = pages.at(-1);
  const r = useInspect<PromptUse[]>(`/api/engine/prompts/uses?app=${encodeURIComponent(app)}${before ? `&before=${before}` : ""}`);
  return <section className="inspect-pane"><div className="inspect-head"><div><span className="eyebrow">Execution record</span><h2>Completed model calls</h2></div><button className="btn" onClick={r.retry}>Refresh</button></div>
    <p className="inspect-note">Inspect the system instructions saved when a named model call completed. Customer inputs and model replies are excluded. Earlier calls have no snapshot.</p>
    {!r.data ? <ReadState {...r} /> : r.data.length === 0 ? <p className="quiet-box">No prompt receipts recorded for this app yet.</p> : r.data.slice(0,25).map((u) => <Receipt key={u.id} use={u} app={app} />)}
    <div className="meta-line">{pages.length > 0 && <button className="btn" onClick={() => setPages(pages.slice(0,-1))}>Newer</button>}
      {r.data && r.data.length > 25 && <button className="btn" onClick={() => setPages([...pages,r.data![24].id])}>Older</button>}</div></section>;
}
export default function PromptScreen() {
  const params = useSearchParams();
  return <PromptWorkspace key={params.toString()} />;
}
function PromptWorkspace() {
  const { data } = useEngine();
  const app = data.flow?.app;
  const params = useSearchParams();
  const template = params.get("template"), job = params.get("schedule"), initialArea = params.get("area") || "";
  const [area, setArea] = useState(initialArea);
  const [search, setSearch] = useState("");
  const [selected, pick] = useState(params.get("name") || "");
  const scope = encodeURIComponent(app || "");
  const r = useInspect<Catalog>(app ? `/api/engine/prompts?app=${scope}` : null);
  const items = (r.data?.items ?? []).filter((p) => (!template || p.templates.includes(template)) && (!job || p.schedules.includes(job)));
  const results = items.filter((p) => (!area || p.area === area) && `${p.name} ${p.title}`.toLowerCase().includes(search.trim().toLowerCase()));
  const current = results.find((p) => p.name === selected) || results[0];
  return <div className="ops-page span-all"><header className="ops-hero"><span className="eyebrow">Model operations / {app}</span><h1>Prompt library</h1>
    <p>Read the instructions behind a workflow. Compare the current source with the record of a completed call.</p>
    {r.data?.console && /^https?:\/\//.test(r.data.console) && <a className="hero-link" href={r.data.console} target="_blank" rel="noreferrer">Open Langfuse ↗</a>}</header>
    {!r.data ? <ReadState {...r} /> : <div className="library-grid"><section className="inspect-pane"><span className="eyebrow">Library / {results.length}</span>
      <h2>{template || job || "Browse workflows"}</h2>{(template || job || initialArea) && <Link href="/prompts">View full library</Link>}
      <label className="inspect-label">Find a prompt<input type="search" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name or purpose" /></label>
      <label className="inspect-label">Area<select value={area} onChange={(e) => setArea(e.target.value)}><option value="">All areas</option>{[...new Set(items.map((p) => p.area))].map((a) => <option key={a}>{a}</option>)}</select></label>
      <nav aria-label="Prompt list" className="prompt-list">{results.map((p) => <button key={p.name} aria-current={p.name === current?.name ? "true" : undefined} onClick={() => pick(p.name)}><small>{p.area}</small>{p.title}</button>)}</nav>
    </section>{current ? <PreviewPanel item={current} scope={scope} /> : <p className="quiet-box">No named prompt matches this selection. Code-only steps do not have a prompt.</p>}</div>}
    {app && <Usage app={app} />}</div>;
}
