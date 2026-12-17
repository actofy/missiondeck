"use client";

import { useState } from "react";
import { useAction } from "@/lib/act-client";
import type { StepFacts } from "@/lib/flowgraph";
import { BLOCK, changedParams, costWords, DATA_WORDS, fieldsOf, ITEM, LIST } from "@/lib/pipeline";
import type { BlockInfo, FlowStepIn, UnitCatalog, UnitInfo } from "@/lib/types";
import { doerWord, ModelPicker, ParamInput } from "../pipeline/Fields";
import TryPanel from "../pipeline/TryPanel";
import Pane, { IconButton } from "./Pane";

type Tab = "settings" | "try";

// One step of the flow, chosen on the canvas: its name, settings, model, what it repeats over and its candidates, and a try of the unit with
// these settings. A block step shows its block and version, marks the settings this template changes, and can move to the block's newest version.
export default function StepEditor({ app, step, at, count, facts, cat, repeat, problems, hue, onChange, onMove, onRemove, onClose, onBlockSaved, onOpenBlock }: {
  app: string;
  step: FlowStepIn;
  at: number;
  count: number;
  facts: StepFacts;
  cat: UnitCatalog;
  repeat: string | null; // the list the checks say it repeats over
  problems: string[];
  hue: string;
  onChange: (s: FlowStepIn) => void;
  onMove: (by: number) => void;
  onRemove: () => void;
  onClose: () => void;
  onBlockSaved: () => void;
  onOpenBlock: (id: string) => void;
}) {
  const [tab, setTab] = useState<Tab>("settings");
  const { unit, part, block, resolved: rs } = facts;
  const own = step.params ?? {};
  const params = { ...(unit?.defaults ?? {}), ...(rs?.params ?? own) };
  const set = (k: string, v: unknown) => onChange({ ...step, params: { ...own, [k]: v } });
  const model = rs?.model ?? null;
  const candidates = rs?.candidates ?? step.candidates ?? 1;
  const source = unit?.capability ? (unit.choices.find((x) => x.provider === (model?.provider ?? unit.choices[0]?.provider))?.source ?? null) : null;
  const changedHere = rs?.changed.map((k) => (unit ? fieldsOf(unit).find((f) => f.key === k)?.label : undefined) ?? k) ?? [];
  return (
    <Pane label={`Step ${at + 1}: ${facts.title}`} hue={hue} kind={facts.kind} eyebrow={`Step ${String(at + 1).padStart(2, "0")} of ${count}`} title={facts.title} sub={facts.doer}
      tabs={unit ? [{ id: "settings", label: "Settings" }, { id: "try", label: "Try it" }] : undefined} tab={tab} onTab={setTab}
      tools={<>
        <IconButton kind="earlier" label="Run it earlier" disabled={at === 0} onClick={() => onMove(-1)} />
        <IconButton kind="later" label="Run it later" disabled={at === count - 1} onClick={() => onMove(1)} />
        <IconButton kind="close" label="Close this step" onClick={onClose} />
      </>}
      alerts={(problems.length > 0 || facts.error) && (
        <ul className="st-alerts">{(problems.length ? problems : [facts.error as string]).map((p) => <li key={p}>{p}</li>)}</ul>
      )}
      foot={<>
        <span className="os" style={{ flex: 1 }}>Changes are kept in the draft as you make them.</span>
        <button type="button" className="qbtn ghost" onClick={onRemove}>Remove the step</button>
      </>}>
      {tab === "settings" && <>
        {block && (
          <section className="st-sec st-from" aria-label="Its block">
            <p>From the block <b>{block.name}</b>, version {block.version}{block.archived ? " (archived)" : ""}.
              {changedHere.length ? ` This template changes ${changedHere.join(", ")}.` : " It uses the block's settings as they are."}</p>
            <div className="row">
              {block.version < block.newest && <button type="button" className="qbtn" onClick={() => onChange({ ...step, version: block.newest })}>Use version {block.newest}</button>}
              {changedHere.length > 0 && (
                <button type="button" className="qbtn ghost" onClick={() => onChange({ unit: step.unit, version: step.version, name: step.name, for_each: step.for_each, params: {} })}>
                  Use the block&apos;s settings
                </button>
              )}
              <button type="button" className="qbtn ghost" onClick={() => onOpenBlock(block.id)}>Open the block</button>
            </div>
          </section>
        )}
        <section className="st-sec">
          <p>{unit?.what ?? (part ? `A part: ${part.steps.map((s) => s.unit).join(", ")}. Its settings live in its own steps.` : "This step cannot be read.")}</p>
          {unit && (
            <dl className="pl-dl">
              <dt>Reads</dt><dd>{[...unit.reads, ...unit.uses.map((u) => `${DATA_WORDS[u] ?? u} (when there)`)].map((x) => DATA_WORDS[x] ?? x).join(", ")}</dd>
              <dt>Makes</dt><dd>{DATA_WORDS[unit.makes] ?? unit.makes}{unit.per === "item" ? " (one per item)" : ""}</dd>
              <dt>Cost</dt><dd>{costWords(unit.capability, source)}</dd>
              {unit.prompt && <><dt>Prompt</dt><dd className="mono">{unit.prompt}</dd></>}
            </dl>
          )}
        </section>
        <section className="st-sec pl-form" aria-label="Its settings">
          <label>Name in this template<input type="text" value={step.name ?? ""} maxLength={60} placeholder={block?.name ?? unit?.label ?? part?.name} onChange={(e) => onChange({ ...step, name: e.target.value })} /></label>
          {unit && fieldsOf(unit).map((f) => (
            <ParamInput key={f.key} f={f} value={params[f.key]} onChange={(v) => set(f.key, v)}
              note={block ? (f.key in own ? "changed here" : f.key in block.params ? "the block's" : null) : params[f.key] !== unit.defaults[f.key] ? "changed" : null} />
          ))}
          {unit?.capability && unit.choices.length > 0 && (
            <ModelPicker label={`Who ${doerWord(unit.capability)}`} choices={unit.choices} value={model} onChange={(m) => onChange({ ...step, model: m })} />
          )}
          {(unit?.per === "item" || (part?.makes && part.makes in LIST)) && (
            <label>Repeat
              <select value={step.for_each ?? ""} onChange={(e) => onChange({ ...step, for_each: e.target.value || null })}>
                <option value="">{repeat ? `for each ${ITEM[repeat] ?? repeat} (by itself)` : "by itself"}</option>
                {Object.keys(ITEM).map((l) => <option key={l} value={l}>for each {ITEM[l]}</option>)}
              </select>
            </label>
          )}
          {unit?.judge && (
            <>
              <label>Candidates<select value={candidates} onChange={(e) => onChange({ ...step, candidates: Number(e.target.value), judge: Number(e.target.value) > 1 ? step.judge : null })}>
                {[1, 2, 3, 4].map((n) => <option key={n} value={n}>{n === 1 ? "1 (no judge)" : `${n}, a judge keeps the best`}</option>)}
              </select></label>
              {candidates > 1 && <ModelPicker label="Judge" choices={cat.models.vision ?? []} value={rs?.judge ?? step.judge} onChange={(m) => onChange({ ...step, judge: m })} />}
            </>
          )}
        </section>
        {unit && !block && !step.unit.startsWith(BLOCK) && (
          <SaveAsBlock app={app} step={step} unit={unit} onSaved={(id) => { onBlockSaved(); onChange({ unit: `${BLOCK}${id}`, version: 1, name: step.name, for_each: step.for_each, params: {} }); }} />
        )}
      </>}
      {tab === "try" && unit && (
        <section className="st-sec" aria-label="Try it">
          <p className="os">Runs this one unit with the settings here, on example inputs.</p>
          <TryPanel app={app} unit={unit.name} params={changedParams(params, unit)} model={model?.provider ? { provider: model.provider, model: model.model } : null}
            candidates={candidates} judge={candidates > 1 ? (rs?.judge ?? null) : null} paid={!!source} />
        </section>
      )}
    </Pane>
  );
}

// Keep a unit step's settings as a block in the library, so other templates can use them; the step then uses the block.
function SaveAsBlock({ app, step, unit, onSaved }: { app: string; step: FlowStepIn; unit: UnitInfo; onSaved: (id: string) => void }) {
  const [name, setName] = useState(step.name?.trim() || "");
  const { busy, note, run } = useAction();
  const n = step.candidates ?? 1;
  const save = () => run("block", "block_save", "new", {
    app, block: { unit: unit.name, name: name.trim(), params: changedParams(step.params ?? {}, unit), ...(step.model?.provider ? { model: step.model } : {}),
      candidates: n, ...(n > 1 && step.judge?.provider ? { judge: step.judge } : {}) },
  }, (r) => {
    const b = r.block as BlockInfo;
    onSaved(b.id);
    return `Saved the block ${b.name}. This step uses it now; change it in the library once for every template.`;
  });
  return (
    <section className="st-sec pl-form" aria-label="Keep as a block">
      <h4 className="lab">Keep as a block <span>these settings, reusable in any template</span></h4>
      <div className="row">
        <input type="text" value={name} maxLength={60} placeholder={`${unit.label}, warm`} aria-label="The new block's name" style={{ flex: "1 1 140px" }} onChange={(e) => setName(e.target.value)} />
        <button type="button" className="qbtn" disabled={!!busy || name.trim().length < 3} onClick={save}>{busy === "block" ? "Saving…" : "Save as a block"}</button>
      </div>
      <div role="status">{note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}</div>
    </section>
  );
}
