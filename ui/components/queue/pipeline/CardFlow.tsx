"use client";

import { useEffect, useMemo, useState } from "react";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { usdFine } from "@/lib/format";
import { briefChanges, stepSpend, stepState } from "@/lib/pipeline";
import { historyHash } from "@/lib/tabs";
import type { IoAsset, MissionIO, ReelBrief, UnitCatalog } from "@/lib/types";
import Canvas, { type CanvasStep } from "./Canvas";
import Inspector from "./Inspector";
import { useRead } from "./useRead";
import "./pipeline.css";

// The templates of the reels family: a card on one of them gets this view.
export const REEL_TEMPLATES = new Set(["reels.daily", "reels.still", "reels.recipe", "studio.reel"]);

// A reel card's own pipeline: which template makes it (switch to another of the family), the brief its first step reads (change it), each step
// on the canvas with what went in and came out, and the reels it made. A change remakes the card from the brief, so it needs the owner's yes again.
export default function CardFlow({ id }: { id: string }) {
  const { app, onRuns } = useEngine();
  const io = useRead<MissionIO>(app ? `/api/engine/missions/${encodeURIComponent(id)}/io?app=${encodeURIComponent(app)}` : null);
  const cat = useRead<UnitCatalog>(app ? `/api/engine/units?app=${encodeURIComponent(app)}` : null);
  const [sel, setSel] = useState<string | null>(null);
  const reload = io.reload;
  useEffect(() => onRuns(() => reload()), [onRuns, reload]);
  const info = useMemo(() => new Map((cat.data?.units ?? []).map((u) => [u.name, u])), [cat.data]);
  const d = io.data;
  const steps: CanvasStep[] = useMemo(() => (d?.steps ?? []).map((s) => {
    const spent = stepSpend(s);
    const planned = (s.planned_input ?? {}) as Record<string, unknown>;
    return { id: String(s.seq), label: s.label, provider: s.provider, prompt: s.prompt, makes: s.makes ? [s.makes] : [], state: stepState(s),
      note: spent > 0 ? usdFine(spent) : null, end: planned.when === "end", repeat: s.for_each ?? null };
  }), [d]);

  if (io.error) return <p className="pl-note bad" role="status">The steps of this card could not be read: {io.error}</p>;
  if (!d || !app) return <p className="empty" role="status">Reading this card&apos;s steps…</p>;
  if (!d.family) return null;
  const chosen = sel !== null ? d.steps.find((s) => String(s.seq) === sel) : undefined;
  const name = d.template_name ?? d.switch_to.find((x) => x.key === d.key)?.name ?? d.key;
  return (
    <section id={`reel-preview-${id}`} className="pl sect" aria-label="How this reel is made" style={{ padding: 12 }}>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3>How this reel is made</h3>
        <span className="os">Template <b>{name}</b> <span className="mono">{d.key}</span> · {usdFine(d.spent_usd)} spent</span>
      </div>
      {d.assets.length > 0 && <Reels assets={d.assets} />}
      {d.can_change ? (
        <div className="pl-split" style={{ gridTemplateColumns: "repeat(auto-fit,minmax(280px,1fr))" }}>
          <Switch key={`s-${d.key}`} io={d} id={id} app={app} onDone={reload} />
          {d.brief && <BriefForm key={`b-${JSON.stringify(d.brief)}`} io={d} brief={d.brief} id={id} app={app} onDone={reload} />}
        </div>
      ) : (
        <p className="os">{d.status === "running" ? "It is running, so its template and brief stay as they are. Stop it or let it finish to change them." :
          "Its template and brief can no longer change (it posted, or it is closed)."}</p>
      )}
      <div className={`pl-split${chosen ? "" : " closed"}`}>
        {chosen && (
          <Inspector key={chosen.seq} app={app} info={chosen.unit ? info.get(chosen.unit) : undefined} onClose={() => setSel(null)} onChanged={() => { reload(); cat.reload(); }}
            step={{ ...chosen, planned_input: chosen.planned_input, runs: chosen.runs }} />
        )}
        <div style={{ display: "grid", gap: 6, minWidth: 0 }}>
          <Canvas name={`Steps of ${name}`} steps={steps} selected={sel} onSelect={(x) => setSel(sel === x ? null : x)} />
          <p className="os">Pick a step to see what went in and what came out of each run. The first step reads the brief.</p>
        </div>
      </div>
    </section>
  );
}

function Switch({ io, id, app, onDone }: { io: MissionIO; id: string; app: string; onDone: () => void }) {
  const [to, setTo] = useState(io.switch_to[0]?.key ?? "");
  const [made, setMade] = useState<string | null>(null);
  const { busy, note, run } = useAction();
  const target = io.switch_to.find((x) => x.key === to);
  const go = async () => {
    await run("switch", "template_switch", id, { app, to }, (r) => {
      const fresh = r.replaced && typeof r.id === "string" ? r.id : null;
      setMade(fresh);
      return fresh ? "A new card was made with that template; this one closed as replaced. Read the new plan and say yes." :
        "Switched. The brief carried over; read the plan and say yes again.";
    });
    onDone();
  };
  if (io.switch_to.length === 0) return <p className="os">No other template of this family is ready on this engine.</p>;
  return (
    <div className="pl-form" role="group" aria-label="Switch the template">
      <h4 className="lab">Template</h4>
      <label>Make it with
        <select value={to} onChange={(e) => setTo(e.target.value)} disabled={!!busy}>
          {io.switch_to.map((x) => <option key={x.key} value={x.key}>{x.name ?? x.recipe}</option>)}
        </select>
      </label>
      {target && <p className="os">{target.makes}</p>}
      <div className="row"><button type="button" className="qbtn primary" disabled={!!busy || !to} onClick={go}>{busy ? "Switching…" : "Switch template"}</button></div>
      <p className="os">The card&apos;s brief carries over to the new template. The plan changes, so it needs your yes again.</p>
      <div role="status">
        {note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}
        {made && <a href={historyHash(made)}>Open the new card</a>}
      </div>
    </div>
  );
}

function BriefForm({ io, brief, id, app, onDone }: { io: MissionIO; brief: ReelBrief; id: string; app: string; onDone: () => void }) {
  const [b, setB] = useState<ReelBrief>(brief);
  const [channels, setChannels] = useState(brief.channels.join(", "));
  const { busy, note, run } = useAction();
  const next: ReelBrief = { ...b, channels: channels.split(",").map((c) => c.trim().toLowerCase()).filter(Boolean) };
  const diff = briefChanges(brief, next);
  const dirty = Object.keys(diff).length > 0;
  const set = <K extends keyof ReelBrief>(k: K, v: ReelBrief[K]) => setB({ ...b, [k]: v });
  const num = (v: string) => (v.trim() === "" ? null : Number(v));
  const save = async () => {
    await run("brief", "brief_set", id, { app, brief: diff }, (r) => (r.replaced ? "A new card was made from the changed brief; this one closed as replaced." :
      "The card was made again from the changed brief. Read the plan and say yes again."));
    onDone();
  };
  const f = io.fields;
  return (
    <div className="pl-form" role="group" aria-label="The brief">
      <h4 className="lab">Brief <span>what the first step reads</span></h4>
      <div className="two">
        <label>{f.book ?? "Book"}
          {io.books.length ? (
            <select value={b.book} onChange={(e) => set("book", e.target.value)}>
              {!io.books.includes(b.book) && <option value={b.book}>{b.book}</option>}
              {io.books.map((x) => <option key={x} value={x}>{x}</option>)}
            </select>
          ) : <input type="text" value={b.book} onChange={(e) => set("book", e.target.value)} />}
        </label>
        <label>{f.chapter ?? "Chapter"}<input type="number" min={1} max={99} value={b.chapter ?? ""} placeholder="any" onChange={(e) => set("chapter", num(e.target.value))} /></label>
        <label>{f.hook ?? "Hook type"}<input type="text" value={b.hook ?? ""} placeholder="tension, curiosity…" onChange={(e) => set("hook", e.target.value.trim() || null)} /></label>
        <label>{f.theme ?? "Theme"}<input type="text" value={b.theme ?? ""} onChange={(e) => set("theme", e.target.value.trim() || null)} /></label>
        <label>{f.per_day ?? "Reels a day"}<input type="number" min={1} max={4} value={b.per_day} onChange={(e) => set("per_day", Number(e.target.value))} /></label>
        <label>{f.days ?? "Days"}<input type="number" min={1} max={14} value={b.days} onChange={(e) => set("days", Number(e.target.value))} /></label>
      </div>
      <label>{f.angle ?? "Angle"}<input type="text" value={b.angle} maxLength={300} onChange={(e) => set("angle", e.target.value)} /></label>
      <label>{f.channels ?? "Channels"} <span className="os">comma-separated</span><input type="text" value={channels} onChange={(e) => setChannels(e.target.value)} /></label>
      {io.key === "reels.daily" && <label>{f.format ?? "Film cut"}<input type="text" value={b.format ?? ""} placeholder="text_hook, promo, glimpse…" onChange={(e) => set("format", e.target.value.trim() || null)} /></label>}
      {io.dropped.length > 0 && <p className="os">Not carried in a brief: {io.dropped.join("; ")}.</p>}
      <div className="row">
        <button type="button" className="qbtn primary" disabled={!dirty || !!busy} onClick={save}>{busy ? "Saving…" : "Save the brief"}</button>
        {dirty && <button type="button" className="qbtn ghost" disabled={!!busy} onClick={() => { setB(brief); setChannels(brief.channels.join(", ")); }}>Undo</button>}
      </div>
      <div role="status">{note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}</div>
    </div>
  );
}

function Reels({ assets }: { assets: IoAsset[] }) {
  const { engineUrl } = useEngine();
  return (
    <div style={{ display: "grid", gap: 8 }}>
      <h4 className="lab">Reels it made <span>{assets.length}</span></h4>
      {assets.map((a) => (
        <article key={a.id} className="pl-run" aria-label={`Reel ${a.id}`}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <b style={{ fontSize: 13.5 }}>{a.hook ?? a.id}</b>
            <span className="row">
              <span className={`qpill ${a.status === "checked" || a.status === "booked" ? "ok" : a.status === "held" ? "gate" : ""}`}>{a.status}</span>
              {a.length_s != null && <span className="os">{a.length_s.toFixed(1)} s</span>}
              {a.video && <a href={`${engineUrl}/media/${encodeURIComponent(a.id)}`} target="_blank" rel="noopener noreferrer">Open<span className="sr"> the reel in a new tab</span></a>}
            </span>
          </div>
          {a.reasons.length > 0 && <ul className="ul">{a.reasons.map((r, i) => <li key={i} className="pl-err">{r}</li>)}</ul>}
          {a.video && (
            <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "flex-start" }}>
              <video controls playsInline preload="metadata" src={`${engineUrl}/media/${encodeURIComponent(a.id)}`} aria-label={`The finished reel: ${a.hook ?? a.id}`}
                poster={a.poster ? `${engineUrl}/media/${encodeURIComponent(a.id)}/poster` : undefined}
                style={{ width: 240, maxWidth: "100%", aspectRatio: "9 / 16", borderRadius: 8, border: "1px solid var(--line)", background: "#000" }} />
              {Object.keys(a.captions).length > 0 && (
                <dl style={{ display: "grid", gap: 6, fontSize: 12, flex: "1 1 240px", minWidth: 0 }} aria-label="What each platform posts with it">
                  {Object.entries(a.captions).map(([ch, text]) => (
                    <div key={ch}><dt className="lab">{ch}</dt><dd className="muted" style={{ margin: 0, whiteSpace: "pre-wrap" }}>{text}</dd></div>
                  ))}
                </dl>
              )}
            </div>
          )}
          {a.scenes.length > 0 && (
            <ol style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(150px,1fr))", gap: 8 }}>
              {a.scenes.map((s, i) => {
                const v = a.visuals[i];
                return (
                  <li key={i} style={{ display: "grid", gap: 4, fontSize: 12 }}>
                    {v?.kind === "picture" ? (
                      // eslint-disable-next-line @next/next/no-img-element -- the engine serves the picture; next/image would proxy a local file
                      <img src={`${engineUrl}/media/${encodeURIComponent(a.id)}/scene/${v.n}`} alt={`Scene ${i + 1}: ${s.image_prompt}`} loading="lazy"
                        style={{ width: "100%", aspectRatio: "2 / 3", objectFit: "cover", borderRadius: 8, border: "1px solid var(--line)" }} />
                    ) : v?.kind === "film" ? <span className="qtag">film at {v.at?.toFixed(1)} s</span> : <span className="qtag ex">no picture yet</span>}
                    <b>{s.on_screen}</b>
                    <span className="muted">{s.narration}</span>
                  </li>
                );
              })}
            </ol>
          )}
          {a.scenes.length === 0 && a.on_screen.length > 0 && <p className="os">On screen: {a.on_screen.join(" / ")}</p>}
        </article>
      ))}
    </div>
  );
}
