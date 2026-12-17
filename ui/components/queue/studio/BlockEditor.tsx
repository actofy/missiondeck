"use client";

import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { BLOCK, blockBody, costWords, DATA_WORDS, fieldsOf, formOf, settingProblems, tagsOf, versionChanges, type BlockForm } from "@/lib/pipeline";
import type { BlockInfo, BlockVersion, UnitCatalog, UnitInfo } from "@/lib/types";
import { doerWord, ModelPicker, ParamInput } from "../pipeline/Fields";
import TryPanel from "../pipeline/TryPanel";
import Pane, { IconButton } from "./Pane";
import type { Seed } from "./theme";

type Tab = "settings" | "uses" | "versions" | "try";
const day = (iso: string) => iso.slice(0, 10);

// One block: its words and settings (a save is a new version), where it is used and on which version, its history, and a try with these settings.
// With no block it is a new one, of the unit chosen in the library or drafted from the owner's words.
export default function BlockEditor({ app, unit, block, cat, seed, hue, canAdd, onSaved, onReload, onClose, onAdd }: {
  app: string;
  unit: UnitInfo;
  block?: BlockInfo;
  cat: UnitCatalog;
  seed?: Seed;
  hue: string;
  canAdd: boolean;
  onSaved: (id: string, text: string) => void;
  onReload: () => void;
  onClose: () => void;
  onAdd: (name: string, version?: number) => void;
}) {
  const [f, setF] = useState<BlockForm>(() => seed?.form ?? formOf(unit, block));
  const [tab, setTab] = useState<Tab>("settings");
  const { busy, note, run } = useAction();
  const body = blockBody(unit, f);
  const saved = block ? blockBody(unit, formOf(unit, block)) : null;
  const unchanged = !!saved && JSON.stringify(body) === JSON.stringify(saved);
  const problems = [
    ...(f.name.trim().length < 3 ? ["Name it (3 to 60 characters)."] : []),
    ...(f.tags.split(",").filter((t) => t.trim()).length > 6 ? ["Up to 6 tags."] : []),
    ...tagsOf(f.tags).filter((t) => !/^[a-z0-9][a-z0-9 -]{0,23}$/.test(t)).map((t) => `The tag "${t}" is not a short word or two.`),
    ...settingProblems(body.params, unit).map((p) => `${p}.`),
  ];
  const set = (k: string, v: unknown) => setF({ ...f, params: { ...f.params, [k]: v } });
  const source = unit.capability ? (unit.choices.find((x) => x.provider === (f.model?.provider ?? unit.choices[0]?.provider))?.source ?? null) : null;
  const save = () => run("save", "block_save", block ? block.id : "new", { app, block: body }, (r) => {
    const b = r.block as BlockInfo;
    const late = block?.used_by.length ? " Templates on an older version keep theirs until you move them." : "";
    const text = block ? `Saved ${b.name}, version ${b.version}.${late}` : `Saved the block ${b.name}. Press + on it, or drag it onto the canvas, to use it.`;
    onSaved(b.id, text);
    return text;
  });
  const toggle = () => block && run("archive", "block_archive", block.id, { app, archived: !block.archived }, () => {
    onReload();
    return block.archived ? `${block.name} is back in the library.` : `${block.name} is archived. Templates saved with it still work.`;
  });
  const upgrade = () => block && run("upgrade", "block_upgrade", block.id, { app }, (r) => {
    onReload();
    const moved = (r.moved as { name: string; version: number }[]) ?? [];
    const kept = (r.kept as { name: string; problem: string }[]) ?? [];
    return [moved.length ? `Moved ${moved.map((m) => `${m.name} (now v${m.version})`).join(", ")} to version ${block.version}.` : "",
      kept.length ? `Kept ${kept.map((k) => `${k.name}: ${k.problem}`).join("; ")}.` : ""].filter(Boolean).join(" ") || "Nothing was behind.";
  });
  const versions: BlockVersion[] = block ? [...block.history].sort((a, b) => b.version - a.version) : [];
  const late = block ? block.used_by.filter((x) => x.behind) : [];
  const usable = !!block && block.ok && !block.archived && canAdd;
  const title = block ? block.name : seed ? seed.form.name || `New block of ${unit.label}` : `New block of ${unit.label}`;
  return (
    <Pane label={block ? `Block ${block.name}` : `New block of ${unit.label}`} hue={hue} kind={unit.capability ?? "code"} eyebrow={block ? `Block · version ${block.version}` : "New block"} title={title}
      sub={`${unit.label}${unit.group ? ` · ${unit.group}` : ""}${block ? ` · saved ${day(block.created_at)}` : ""}${block?.archived ? " · archived" : ""}`}
      tabs={[{ id: "settings", label: "Settings" }, ...(block ? [{ id: "uses" as const, label: "Used in", count: block.used_by.length }, { id: "versions" as const, label: "Versions", count: versions.length }] : []),
        { id: "try", label: "Try it" }]} tab={tab} onTab={setTab}
      tools={<>
        {block && <IconButton kind="plus" label={usable ? "Add it to the flow" : "It cannot be added to the flow now"} disabled={!usable} onClick={() => onAdd(`${BLOCK}${block.id}`, block.version)} />}
        <IconButton kind="close" label="Close this block" onClick={onClose} />
      </>}
      alerts={<>
        {seed && <p className="pl-note ok">Drafted from your words, not saved yet: {seed.why} Look it over, try it, then save it.</p>}
        {(seed?.problem || (block && !block.ok)) && (
          <ul className="st-alerts">
            {seed?.problem && <li>The draft does not fit the unit yet: {seed.problem}</li>}
            {block && !block.ok && <li>It does not fit its unit as the unit is now: {block.problem} Save a new version that fits.</li>}
          </ul>
        )}
      </>}
      foot={<>
        <button type="button" className="qbtn primary" disabled={!!busy || problems.length > 0 || unchanged} onClick={save}>
          {busy === "save" ? "Saving…" : block ? `Save as version ${block.version + 1}` : "Save the block"}
        </button>
        {block && !unchanged && <button type="button" className="qbtn ghost" onClick={() => setF(formOf(unit, block))}>Undo changes</button>}
        {block && (
          <button type="button" className="qbtn ghost" style={{ marginLeft: "auto" }} disabled={!!busy || (!block.archived && block.used_by.length > 0)} onClick={toggle}
            title={!block.archived && block.used_by.length ? "Templates use it: move them off it first" : undefined}>
            {block.archived ? "Restore" : "Archive"}
          </button>
        )}
        <div role="status" style={{ flexBasis: "100%" }}>{note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}</div>
      </>}>
      {tab === "settings" && <>
        <section className="st-sec">
          <p>{unit.what}</p>
          <dl className="pl-dl">
            <dt>Reads</dt><dd>{[...unit.reads.map((r) => DATA_WORDS[r] ?? r), ...unit.uses.map((u) => `${DATA_WORDS[u] ?? u} (when there)`)].join(", ")}</dd>
            <dt>Makes</dt><dd>{DATA_WORDS[unit.makes] ?? unit.makes}{unit.per === "item" ? " (one per item)" : ""}</dd>
            <dt>Cost</dt><dd>{costWords(unit.capability, source)}</dd>
            {unit.prompt && <><dt>Prompt</dt><dd className="mono">{unit.prompt}</dd></>}
          </dl>
        </section>
        <section className="st-sec pl-form" aria-label="Its settings">
          <label>Name<input type="text" value={f.name} maxLength={60} placeholder={`${unit.label}, warm`} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
          <label>Note<input type="text" value={f.note} maxLength={400} placeholder="What it is for, so the next person picks the right one" onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
          <label>Tags<input type="text" value={f.tags} placeholder="warm, vertical" onChange={(e) => setF({ ...f, tags: e.target.value })} /></label>
          {fieldsOf(unit).map((x) => (
            <ParamInput key={x.key} f={x} value={f.params[x.key]} onChange={(v) => set(x.key, v)} note={f.params[x.key] !== unit.defaults[x.key] ? "changed from the unit's" : null} />
          ))}
          {unit.capability && unit.choices.length > 0 && (
            <ModelPicker label={`Who ${doerWord(unit.capability)}`} choices={unit.choices} value={f.model} onChange={(m) => setF({ ...f, model: m })} />
          )}
          {unit.judge && (
            <>
              <label>Candidates<select value={f.candidates} onChange={(e) => setF({ ...f, candidates: Number(e.target.value), judge: Number(e.target.value) > 1 ? f.judge : null })}>
                {[1, 2, 3, 4].map((n) => <option key={n} value={n}>{n === 1 ? "1 (no judge)" : `${n}, a judge keeps the best`}</option>)}
              </select></label>
              {f.candidates > 1 && <ModelPicker label="Judge" choices={cat.models.vision ?? []} value={f.judge} onChange={(m) => setF({ ...f, judge: m })} />}
            </>
          )}
          {problems.length > 0 && <ul className="st-alerts">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}
        </section>
      </>}
      {tab === "uses" && block && (
        <section className="st-sec" aria-label="Where it is used">
          {block.used_by.length ? (
            <ul className="st-rows">
              {block.used_by.map((x) => (
                <li key={`${x.id}-${x.step}`}>
                  <b>{x.name}</b>
                  <span className="os">{x.kind === "part" ? "part" : "template"} v{x.version} · step {x.step} · on version {x.on}</span>
                  {x.behind && <span className="st-badge warn">behind</span>}
                </li>
              ))}
            </ul>
          ) : <p className="os">No template or part uses it yet.</p>}
          {late.length > 0 && (
            <>
              <button type="button" className="qbtn" style={{ justifySelf: "start" }} disabled={!!busy} onClick={upgrade}>
                {busy === "upgrade" ? "Moving…" : `Move ${late.length === 1 ? "it" : `all ${late.length}`} to version ${block.version}`}
              </button>
              <span className="os">Each becomes a new version of its own, checked first. Cards already made keep their steps.</span>
            </>
          )}
        </section>
      )}
      {tab === "versions" && block && (
        <section className="st-sec" aria-label="Its versions">
          <ol className="st-rows">
            {versions.map((v) => {
              const before = versions.find((h) => h.version === v.version - 1);
              return (
                <li key={v.version}>
                  <b>v{v.version}{v.version === block.version ? " · newest" : ""}</b>
                  <span className="os">{day(v.created_at)} · {versionChanges(before, v, unit).join(", ")}</span>
                  {v.version !== block.version && <button type="button" className="qbtn ghost" onClick={() => { setF(formOf(unit, v)); setTab("settings"); }}>Load into the form</button>}
                </li>
              );
            })}
          </ol>
        </section>
      )}
      {tab === "try" && (
        <section className="st-sec" aria-label="Try it">
          <p className="os">Runs the unit with the settings on the Settings tab, saved or not, on example inputs.</p>
          <TryPanel app={app} unit={unit.name} params={body.params} model={f.model?.provider ? { provider: f.model.provider, model: f.model.model } : null}
            candidates={f.candidates} judge={f.candidates > 1 ? f.judge : null} paid={!!source} />
        </section>
      )}
    </Pane>
  );
}
