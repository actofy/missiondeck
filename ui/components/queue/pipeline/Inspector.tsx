"use client";

import Link from "next/link";
import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { useZone } from "@/lib/engine";
import { usdFine, when } from "@/lib/format";
import { costWords, DATA_WORDS, fieldsOf, show } from "@/lib/pipeline";
import type { ModelChoice, StepRun, UnitInfo } from "@/lib/types";
import PromptEditor from "./PromptEditor";
import TryPanel from "./TryPanel";

export type InspectorStep = {
  type: string;
  label: string;
  what: string | null;
  provider: string | null;
  prompt: string | null;
  reads: string[];
  writes: string[];
  settings: Record<string, unknown>;
  block: boolean;
  unit?: string | null; // the unit it runs (none for a built-in template's own step)
  model?: ModelChoice | null;
  for_each?: string | null;
  candidates?: number;
  judge?: ModelChoice | null;
  planned_input?: unknown; // on a card: what the card gives this step
  runs?: StepRun[]; // on a card: every run of it, one per day
};

const value = (v: unknown) => (typeof v === "boolean" ? (v ? "on" : "off") : typeof v === "string" && v.length > 120 ? `${v.slice(0, 120)}…` : String(v));

// The chosen step, on the left of the canvas: what it does, what it reads and writes, who does it, its prompt (open and edit it here), its settings,
// and on a card what went into each run and what came out.
export default function Inspector({ step, app, info, onClose, onChanged }: {
  step: InspectorStep;
  app: string;
  info?: UnitInfo; // the unit's catalog entry: setting labels, model choices, the workspace's name for it
  onClose: () => void;
  onChanged?: () => void; // after a rename, so the canvas reads the new name
}) {
  const zone = useZone();
  const [promptOpen, setPromptOpen] = useState(false);
  const [tryOpen, setTryOpen] = useState(false);
  const [name, setName] = useState<string | null>(null);
  const { busy, note, run } = useAction();
  const labels = Object.fromEntries((info ? fieldsOf(info) : []).map((f) => [f.key, f.label]));
  const rename = async () => {
    const to = (name ?? "").trim();
    if (await run("rename", "unit_name", info?.name ?? step.unit ?? "", { app, name: to }, () => (to ? `Called “${to}” everywhere in this workspace.` : "Back to its own name."))) {
      setName(null);
      onChanged?.();
    }
  };
  const runs = [...(step.runs ?? [])].reverse();
  return (
    <aside className="pl-insp" aria-label={`Step: ${step.label}`}>
      <header>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h3>{step.label}</h3>
          <button type="button" className="qbtn ghost" onClick={onClose} aria-label="Close this step">Close</button>
        </div>
        <span className="os mono">{step.type}</span>
      </header>
      {step.what && <section><p style={{ fontSize: 13 }}>{step.what}</p></section>}
      <section aria-label="Who does it and what it costs">
        <dl>
          <dt>Done by</dt><dd>{step.provider ?? "code"}</dd>
          {info && <><dt>Cost</dt><dd>{costWords(info.capability, step.model?.source)}</dd></>}
          {step.for_each && <><dt>Repeats</dt><dd>once for each {DATA_WORDS[step.for_each]?.toLowerCase() ?? step.for_each} item</dd></>}
          {(step.candidates ?? 1) > 1 && <><dt>Candidates</dt><dd>{step.candidates}, the best kept by {step.judge?.model ?? "the judge"}</dd></>}
          <dt>Reads</dt><dd>{step.reads.length ? step.reads.join("; ") : "-"}</dd>
          <dt>Writes</dt><dd>{step.writes.length ? step.writes.join("; ") : "-"}</dd>
        </dl>
      </section>
      {step.prompt && (
        <section aria-label="Its prompt">
          <h4 className="lab">Prompt</h4>
          <p className="os mono" style={{ overflowWrap: "anywhere" }}>{step.prompt}</p>
          <div className="row">
            <button type="button" className="qbtn" aria-expanded={promptOpen} onClick={() => setPromptOpen(!promptOpen)}>{promptOpen ? "Close the prompt" : "Open and edit the prompt"}</button>
            <Link href={`/prompts?name=${encodeURIComponent(step.prompt)}`}>In the prompt library</Link>
          </div>
          {promptOpen && <PromptEditor name={step.prompt} app={app} />}
        </section>
      )}
      {Object.keys(step.settings).length > 0 && (
        <section aria-label="Its settings">
          <h4 className="lab">Settings <span>signed on the card; change them in the template</span></h4>
          <dl>{Object.entries(step.settings).map(([k, v]) => <FragmentRow key={k} term={labels[k] ?? k.replace(/_/g, " ")} value={value(v)} />)}</dl>
        </section>
      )}
      {info && (
        <section aria-label="Rename this unit">
          <label className="pl-form" style={{ gap: 4 }}>
            <span className="os">This unit&apos;s name in this workspace{info.label !== info.default_label ? ` (its own: ${info.default_label})` : ""}</span>
            <span className="row" style={{ flexWrap: "nowrap" }}>
              <input type="text" value={name ?? info.label} maxLength={60} onChange={(e) => setName(e.target.value)} />
              <button type="button" className="qbtn" disabled={!!busy || name === null || name.trim() === info.label} onClick={rename}>Rename</button>
            </span>
          </label>
          <div role="status">{note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}</div>
        </section>
      )}
      {info && (
        <section aria-label="Try this unit">
          <button type="button" className="qbtn" aria-expanded={tryOpen} onClick={() => setTryOpen(!tryOpen)}>{tryOpen ? "Close the try" : "Try this unit on its own"}</button>
          {tryOpen && (
            <TryPanel app={app} unit={info.name} params={step.settings} model={step.model ?? null} candidates={step.candidates} judge={step.judge ?? null}
              paid={!!step.model?.source || info.choices.some((c) => c.source && (!step.model || c.provider === step.model.provider))} />
          )}
        </section>
      )}
      {step.planned_input !== undefined && (
        <section aria-label="What the card gives it">
          <h4 className="lab">What the card gives it</h4>
          <pre className="pl-pre">{show(step.planned_input)}</pre>
        </section>
      )}
      {step.runs && (
        <section aria-label="Its runs">
          <h4 className="lab">Runs <span>{runs.length ? "newest first" : "it has not run yet"}</span></h4>
          {runs.map((r, i) => {
            const spent = Object.entries(r.spend);
            return (
              <div key={r.job_id} className="pl-run">
                <p style={{ fontSize: 12.5 }}>
                  <b>{r.day ? (r.day === "end" ? "After the last day" : `Day ${r.day}`) : "Run"}</b> · {r.status}
                  {r.attempts > 0 ? ` · ${r.attempts} ${r.attempts === 1 ? "retry" : "retries"}` : ""}
                  {spent.length ? ` · ${spent.map(([p, v]) => `${usdFine(v)} ${p}`).join(", ")}` : ""}
                  {r.at ? <span className="os">{when(r.at, zone)}</span> : null}
                </p>
                {r.error && <p className="pl-err">{r.error}</p>}
                <details open={i === 0 && !!r.output}>
                  <summary>What went in</summary>
                  <pre className="pl-pre">{show(r.input)}</pre>
                </details>
                <details open={i === 0}>
                  <summary>What came out</summary>
                  <pre className="pl-pre">{show(r.output)}</pre>
                </details>
                {r.prompts.length > 0 && (
                  <ul className="ul">
                    {r.prompts.map((p) => (
                      <li key={p.use_id}>{p.name.split("/").pop()} {p.version != null ? `v${p.version}` : ""} from {p.source}{p.model ? ` on ${p.model}` : ""} · {usdFine(p.cost_usd)}</li>
                    ))}
                  </ul>
                )}
              </div>
            );
          })}
        </section>
      )}
    </aside>
  );
}

function FragmentRow({ term, value: v }: { term: string; value: string }) {
  return <><dt>{term}</dt><dd>{v}</dd></>;
}
