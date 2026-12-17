"use client";

import { historyHash } from "@/lib/tabs";
import Link from "next/link";

import { useMemo, useState } from "react";
import { BUILT_IN_FLOWS } from "@/lib/act";
import { useAction } from "@/lib/act-client";
import { useEngine, useZone } from "@/lib/engine";
import { mapStates } from "@/lib/flowtest";
import { plural, when } from "@/lib/format";
import { changeWords, changed, groupTemplates } from "@/lib/runs";
import { workerKind } from "@/lib/stepmap";
import { phasePill } from "@/lib/queue";
import { flowRows, keyOf, nameFor, OWN_RUNNER, tplHash, type Route } from "@/lib/tplview";
import { stepShort } from "@/lib/words";
import type { RunSettings, Template, UnitCatalog } from "@/lib/types";
import TestPanel, { useFlowTest } from "./pipeline/TestRun";
import { useRead } from "./pipeline/useRead";
import RunControls from "./RunControls";
import StepMap, { type MapNode } from "./StepMap";
import TemplatesHome from "./TemplatesHome";
import TemplateEditor from "./studio/TemplateEditor";
import { useDraft } from "./studio/useDraft";
import "./templates.css";

// A template's one-word status, with a shape: locked, no steps, a connection missing, or ready.
function status(t: Template): { cls: string; text: string } {
  if (t.locked) return { cls: "gate", text: "■ Shows you first" };
  if (t.steps.length === 0) return { cls: "", text: "○ No steps" };
  if (t.connections.some((c) => c.state === "missing" && !c.any_of)) return { cls: "gate", text: "! Needs setup" };
  return { cls: "ok", text: "✓ Ready" };
}

// Templates in the Queue: everything a card can run, in one place. The overview lists your templates, your blocks and the built-in flows; one of
// yours opens in the editor, a built-in one on its own page. The engine's catalog (units, blocks, your templates) is read once here, and the
// template in progress lives here too, so the overview and the editor share both.
export default function TemplatesView({ route }: { route: Route }) {
  const { app } = useEngine();
  if (!app) return <p role="status" className="empty span-all">Reading the workspace…</p>;
  return <Area key={app} app={app} route={route} />;
}

function Area({ app, route }: { app: string; route: Route }) {
  const { data } = useEngine();
  const read = useRead<UnitCatalog>(`/api/engine/units?app=${encodeURIComponent(app)}`);
  const cat = read.data && read.data.app === app ? read.data : null;
  const [h, dispatch] = useDraft(app);
  const list = data.templates;

  if (route.edit) {
    if (read.error) return <p className="pl-note bad span-all" role="status">The library could not be read: {read.error}</p>;
    if (!cat) return <p className="empty span-all" role="status">Reading the library…</p>;
    return <TemplateEditor key={route.edit.block ?? ""} app={app} cat={cat} reload={read.reload} h={h} dispatch={dispatch} open={route.edit.open} selected={route.edit.block} />;
  }
  if (route.tpl) return <BuiltIn list={list} selected={route.tpl} />;
  return <TemplatesHome list={list} cat={cat} catError={read.error} h={h} dispatch={dispatch} />;
}

// A built-in template's own page, under a path back to the overview; the picker moves between built-in templates without going back.
function BuiltIn({ list, selected }: { list: Template[] | undefined; selected: string }) {
  const groups = useMemo(() => groupTemplates((list ?? []).filter((t) => t.id !== OWN_RUNNER)), [list]);
  const runner = list?.find((t) => t.id === OWN_RUNNER);
  const current = (list ?? []).find((t) => keyOf(t) === selected);
  return (
    <section id="templates" aria-label="Template" className="qx span-all tp" style={{ scrollMarginTop: "6rem" }}>
      <nav className="tp-crumbs" aria-label="Where you are">
        <a href="#templates">‹ Templates</a>
        <span aria-hidden="true">/</span>
        {list && (
          <select aria-label="Template" value={current ? keyOf(current) : ""} onChange={(e) => window.location.assign(tplHash(e.target.value))}>
            {!current && <option value="">Choose a template</option>}
            {runner && <option value={keyOf(runner)}>Run settings for your templates</option>}
            {groups.map((g) => <optgroup key={g.id} label={g.title}>{g.items.map((t) => <option value={keyOf(t)} key={t.id}>{nameFor(t)}</option>)}</optgroup>)}
          </select>
        )}
      </nav>
      {!list ? <p role="status" className="empty">The engine has not sent its templates yet.</p>
        : current ? (
          <>
            {current.id === OWN_RUNNER && (
              <p className="tp-hint">Every template you build runs on this one, so these run settings apply to all of them. Their steps are in <a href="#templates">your templates</a>.</p>
            )}
            <Detail key={current.id} t={current} />
          </>
        ) : <p role="status" className="turn">No template has the key {selected}. <a href="#templates">See them all.</a></p>}
    </section>
  );
}

function Detail({ t }: { t: Template }) {
  const zone = useZone();
  const { app } = useEngine();
  const testable = !!app && BUILT_IN_FLOWS.includes(t.id); // a built-in template made of units: it can be tested step by step here
  const ft = useFlowTest(app);
  const [v, setV] = useState<RunSettings>(t.settings);
  const [note, setNote] = useState("");
  const { busy, note: msg, run } = useAction();
  const [hl, setHl] = useState<string | null>(null);
  const defaults = Object.fromEntries(t.roles.map((r) => [r.role, r.default]));
  const words = changeWords(t.settings, v, defaults);
  const diff = changed(t.settings, v);
  const dirty = Object.keys(diff).length > 0;
  const rows = useMemo(() => flowRows(t, stepShort), [t]);
  const states = mapStates(testable ? ft.test : null, rows.map((r) => r.type));
  const nodes: MapNode[] = rows.map((r, i) => ({ id: String(i), kind: workerKind(r.type, []), name: r.step, state: states[i], model: r.model, out: v.ask_before.includes(r.type) ? "asks you first" : r.stops }));
  const st = status(t);
  const key = keyOf(t);
  const save = async () => {
    if (await run("save", "template_save", t.id, { settings: diff, ...(note.trim() ? { note: note.trim() } : {}) }, (d) => `Saved as v${Number(d.version ?? t.version + 1)}. New cards use it; cards already made keep theirs.`)) setNote("");
  };
  const pick = (id: string) => {
    setHl(hl === id ? null : id);
    if (hl !== id) document.getElementById(`flow-row-${key}-${id}`)?.scrollIntoView({ block: "nearest" });
  };
  return (
    <section aria-label={`${key} template`} className="tpl-ed">
      <div className="ed-body">
        <div className="ed-head">
          <h2><span className="mono">{key}</span>{t.name && <span>{t.name}</span>}<span className="qpill">v{t.version}</span><span className={`qpill ${st.cls}`}>{st.text}</span></h2>
          <p className="os">Template settings are shared by workspaces that use this flow. Card counts are for the selected app.</p>
          {t.prompts?.length ? <div className="quiet-box"><h3>Related prompts</h3>{t.prompts.map((p) => <p key={p.name}><Link href={`/prompts?template=${encodeURIComponent(t.id)}&name=${encodeURIComponent(p.name)}`}>{p.title}</Link> <code className="prompt-path">{p.name.split("/").pop()}</code></p>)}</div>
            : <p className="os">No named template-specific prompt is mapped. See the <Link href="/prompts">prompt library</Link> for planning and review.</p>}
          <p><b>Makes:</b> {t.what}</p>
          <p className="muted"><b>A yes covers:</b> {t.covers}</p>
        </div>

        <section className="sect" aria-label="Code flow">
          <div className="sect-h"><h3>Code flow</h3></div>
          <div style={{ padding: 12, display: "grid", gap: 12 }}>
            <StepMap nodes={nodes} selected={hl} onSelect={pick} name={`${key} flow`} />
            {rows.length === 0 ? <p className="empty">No steps. Nothing runs.</p> : (
              <div className="tablewrap">
                <table className="tt">
                  <caption className="sr">Steps of {key}, in run order</caption>
                  <thead><tr><th scope="col">#</th><th scope="col">Step</th><th scope="col">Job type</th><th scope="col">What it does</th><th scope="col">Code</th><th scope="col">When it runs</th><th scope="col">Model role</th><th scope="col">Model</th><th scope="col">Connections</th><th scope="col">Stops for you</th></tr></thead>
                  <tbody>
                    {rows.map((r, i) => (
                      <tr key={r.type + i} id={`flow-row-${key}-${i}`} className={hl === String(i) ? "hl" : ""} aria-current={hl === String(i) ? "true" : undefined}>
                        <td className="num">{r.n}</td>
                        <td>{r.step}</td>
                        <td className="mono">{r.type}</td>
                        <td>{r.what || "-"}</td>
                        <td className="mono">{r.code ?? "-"}</td>
                        <td>{r.when || "-"}</td>
                        <td className="mono">{r.role || "-"}</td>
                        <td className="mono">{r.model || "-"}</td>
                        <td>{r.connections.length ? r.connections.join(", ") : "-"}</td>
                        <td>{v.ask_before.includes(r.type) ? <span className="need">● You set it to ask first</span> : r.stops ? <span className="need">● {r.stops}</span> : <span className="muted">Runs on its own</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {!t.flow && <p className="os">This engine has not sent the code for each step yet, so only the step list is shown.</p>}
          </div>
        </section>

        {testable && app && (
          <section className="sect" aria-label="Test this template">
            <div className="sect-h"><h3>Test this template</h3></div>
            <div style={{ padding: 12 }}>
              <p className="os">Runs this workspace&apos;s version of the template (its picture and voice settings) step by step, with the step map above following along. Measuring and the result are not part of a test.</p>
              <TestPanel app={app} source={{ builtin: t.id }} ft={ft} />
            </div>
          </section>
        )}

        <div className="ed-grid">
          <div className="ed-col">
            {t.agent_capable && (
              <section className="sect" aria-label="The agent">
                <div className="sect-h"><h3>The agent</h3></div>
                <div className="togs">
                  <label className="tog">
                    <input type="checkbox" checked={!!v.agent} disabled={!!busy} onChange={(e) => setV({ ...v, agent: e.target.checked })} />
                    <span>The agent writes the code (ends in a draft PR; merging stays yours)</span>
                  </label>
                </div>
              </section>
            )}
            <RunControls id={`t-${t.id}`} value={v} shape={t} onChange={setV} disabled={!!busy} title="Settings: toggles, limits and models" />
            <section className="sect" aria-label="Versions">
              <div className="sect-h"><h3>Versions</h3></div>
              {t.history.length === 0 ? <p className="sect-f">Still the first version (v0). Nothing has been changed.</p> : (
                <ol style={{ display: "grid", gap: 0 }}>
                  {[...t.history].sort((a, b) => b.version - a.version).map((h) => (
                    <li key={h.version} className="sect-f" style={{ borderBottom: "1px solid var(--line)" }}>
                      <b style={{ color: "var(--ink)" }}>v{h.version}</b> <span>{Number.isNaN(Date.parse(h.at)) ? h.at : when(h.at, zone)}</span>
                      {h.note && <p>{h.note}</p>}
                      {h.changes.length > 0 && <ul className="ul">{h.changes.map((c, i) => <li key={i}>{c}</li>)}</ul>}
                    </li>
                  ))}
                </ol>
              )}
            </section>
          </div>
          <div className="ed-col">
            <section className="sect" aria-label="Connections it needs">
              <div className="sect-h"><h3>Connections it needs</h3></div>
              <div style={{ padding: 12 }}>
                {t.connections.length === 0 ? <p className="empty">None.</p> : (
                  <ul className="conns">
                    {t.connections.map((c) => (
                      <li key={c.id} className={`conn c-${c.state}`}><span className="d" aria-hidden="true" /><span className="cn">{c.name}<i>{c.state}</i></span><span className="cs">{c.note}{c.any_of ? " (any one of these)" : ""}</span></li>
                    ))}
                  </ul>
                )}
              </div>
            </section>
            <section className="sect" aria-label="Cards on this template">
              <div className="sect-h"><h3>Cards on this template</h3></div>
              <div style={{ padding: 12 }}>
                {!t.recent ? <p className="empty">{plural(t.cards, "card")} made. The engine has not sent the recent ones yet.</p> : t.recent.length === 0 ? <p className="empty">No card has been made from it yet.</p> : (
                  <ul style={{ display: "grid", gap: 8 }}>
                    {t.recent.map((r) => {
                      const p = phasePill(r.phase);
                      return (
                        <li key={r.mission_id} className="template-history-row">
                          <a href={historyHash(r.mission_id)} style={{ minWidth: 0, overflowWrap: "anywhere" }}>{r.title || r.mission_id}</a>
                          <span className={`qpill ${p.cls}`}>{p.text}</span>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </section>
          </div>
        </div>
      </div>
      <div className="ed-foot">
        <div className="tf-l">
          {dirty ? (
            <>
              <b>If you save, this changes:</b>
              <ul className="ul">{words.map((w, i) => <li key={i}>{w}</li>)}</ul>
            </>
          ) : <span className="muted">Nothing changed yet.</span>}
          <label className="os" htmlFor={`note-${t.id}`}>Note for this version (optional)</label>
          <input id={`note-${t.id}`} type="text" value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
          <div role="status">{msg && <b className={msg.ok ? "ok" : ""} style={msg.ok ? undefined : { color: "var(--amber)" }}>{msg.text}</b>}</div>
        </div>
        <div className="tf-r">
          {dirty && <button type="button" className="qbtn" disabled={!!busy} onClick={() => setV(t.settings)}>Undo changes</button>}
          <button type="button" className="qbtn primary big" disabled={!dirty || !!busy} onClick={save}>Save as v{t.version + 1}</button>
        </div>
      </div>
    </section>
  );
}
