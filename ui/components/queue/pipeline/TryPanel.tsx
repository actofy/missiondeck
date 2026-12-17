"use client";

import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { usdFine } from "@/lib/format";
import { show } from "@/lib/pipeline";
import type { TraceEntry, TryFile, UnitTryResult } from "@/lib/types";

type Choice = { provider?: string; model?: string } | null;

// A file a try or rehearsal made, as the engine serves it: pictures shown, sound and video playable, the rest linked.
export function TryFiles({ app, id, files, only }: { app: string; id: string; files: TryFile[]; only?: (f: TryFile) => boolean }) {
  const { engineUrl } = useEngine();
  const shown = files.filter((f) => (only ? only(f) : true) && !f.path.endsWith(".txt"));
  if (!shown.length) return null;
  const url = (f: TryFile) => `${engineUrl}/media/try/${encodeURIComponent(app)}/${encodeURIComponent(id)}/${f.path.split("/").map(encodeURIComponent).join("/")}`;
  return (
    <ul style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(120px,1fr))", gap: 8, listStyle: "none", padding: 0 }}>
      {shown.slice(0, 24).map((f) => (
        <li key={f.path} style={{ display: "grid", gap: 3, fontSize: 11 }}>
          {f.path.endsWith(".png") || f.path.endsWith(".jpg") ? (
            // eslint-disable-next-line @next/next/no-img-element -- the engine serves the try's own file
            <img src={url(f)} alt={`Made by the try: ${f.path}`} loading="lazy" style={{ width: "100%", aspectRatio: "2 / 3", objectFit: "cover", borderRadius: 6, border: "1px solid var(--line)" }} />
          ) : f.path.endsWith(".mp3") ? (
            <audio controls preload="none" src={url(f)} style={{ width: "100%" }} aria-label={`Sound: ${f.path}`} />
          ) : f.path.endsWith(".mp4") ? (
            <video controls preload="none" src={url(f)} style={{ width: "100%", borderRadius: 6 }} aria-label={`Video: ${f.path}`} />
          ) : null}
          <a href={url(f)} target="_blank" rel="noopener noreferrer" className="mono" style={{ overflowWrap: "anywhere" }}>{f.path}<span className="sr"> (opens in a new tab)</span></a>
        </li>
      ))}
    </ul>
  );
}

export function Trace({ trace }: { trace: TraceEntry[] }) {
  if (!trace.length) return null;
  return (
    <details>
      <summary>Each call, in order ({trace.length})</summary>
      <ol className="ul" style={{ fontSize: 12 }}>
        {trace.map((t, i) => (
          <li key={i}>
            <b>{t.step}</b>{t.item != null ? ` · item ${t.item + 1}` : ""}{t.ms != null ? ` · ${(t.ms / 1000).toFixed(1)} s` : ""}{t.usd ? ` · ${usdFine(t.usd)}` : ""}
            {t.error && <span className="pl-err"> · {t.error}</span>}
            {t.would && <span className="os"> · would call {t.would.provider} {t.would.model}</span>}
          </li>
        ))}
      </ol>
    </details>
  );
}

// Run one unit on its own, with the step's params and model: rehearsed (free stand-ins, real files), dry (the exact request it would send and
// its worst cost) or live (the real provider, only after its worst cost is accepted; Claude runs inside the monthly Claude limit and costs
// nothing to accept). Inputs are made by a free rehearsal of the built-in flow.
export default function TryPanel({ app, unit, params, model, candidates, judge, paid }: {
  app: string;
  unit: string;
  params: Record<string, unknown>;
  model?: Choice;
  candidates?: number;
  judge?: Choice;
  paid: boolean; // it calls a paid source, so a live try needs an accepted amount (Claude does not: a live try of it accepts $0)
}) {
  const [res, setRes] = useState<UnitTryResult | null>(null);
  const [accept, setAccept] = useState<number | null>(null);
  const { busy, note, run } = useAction();
  const go = async (mode: "rehearse" | "dry" | "live") => {
    const payload = { app, params, mode, ...(model ? { model } : {}), ...(candidates && candidates > 1 ? { candidates, ...(judge ? { judge } : {}) } : {}),
      ...(mode === "live" ? { accept_usd: paid ? accept ?? 0 : 0 } : {}) };
    await run(`try-${mode}`, "unit_try", unit, payload, (r) => {
      const t = r.try as UnitTryResult;
      setRes(t);
      if (t.would) setAccept(Math.max(Math.ceil(t.worst_usd * 100) / 100, 0.01));
      return t.error ? "The try ran and stopped: see why below." : mode === "dry" ? "Nothing was called. This is what it would send." :
        mode === "live" ? `Done, for ${usdFine(t.spent.reduce((a, s) => a + s.usd, 0))}.` : "Rehearsed for $0.";
    });
  };
  return (
    <div className="pl-form" role="group" aria-label="Try this unit on its own">
      <div className="row">
        <button type="button" className="qbtn primary" disabled={!!busy} onClick={() => go("rehearse")}>{busy === "try-rehearse" ? "Rehearsing…" : "Rehearse ($0)"}</button>
        <button type="button" className="qbtn" disabled={!!busy} onClick={() => go("dry")}>{busy === "try-dry" ? "Reading…" : "Show the request"}</button>
        {accept != null && (
          <button type="button" className="qbtn ghost" disabled={!!busy} onClick={() => go("live")}>
            {busy === "try-live" ? "Running…" : paid ? `Run it live, up to ${usdFine(accept)}` : "Run it live (inside the Claude limit)"}
          </button>
        )}
      </div>
      {paid && accept == null && <p className="os">A live try spends money. Show the request first to see its worst cost, then run it.</p>}
      <div role="status">{note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}</div>
      {res && (
        <div style={{ display: "grid", gap: 6 }}>
          {res.error && <p className="pl-err">{res.error}</p>}
          {res.would && (
            <>
              <p className="os">Would call <b>{res.would.provider}</b> {res.would.model} for {res.would.capability}, at most {usdFine(res.would.worst_usd)}.</p>
              <pre className="pl-pre">{show(res.would.request)}</pre>
            </>
          )}
          {res.output !== undefined && (
            <details open>
              <summary>What came out</summary>
              <pre className="pl-pre">{show(res.output)}</pre>
            </details>
          )}
          <details>
            <summary>What went in</summary>
            <pre className="pl-pre">{show(res.inputs)}</pre>
          </details>
          <TryFiles app={app} id={res.id} files={res.files} only={(f) => f.path.startsWith("run/")} />
          <Trace trace={res.trace} />
        </div>
      )}
    </div>
  );
}
