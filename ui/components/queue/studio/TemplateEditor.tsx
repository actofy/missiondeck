"use client";

import { useEffect, useMemo, useRef, useState, type ActionDispatch } from "react";
import { useAction } from "@/lib/act-client";
import { draftState, nextKey, type HistoryAction, type History } from "@/lib/flowdraft";
import { flowGraph, stepFacts } from "@/lib/flowgraph";
import { nodeRuns } from "@/lib/flowtest";
import { BLOCK, bodyOf, MAX_STEPS } from "@/lib/pipeline";
import { buildHash, ownHash } from "@/lib/tplview";
import type { FlowCheck, Recipe, UnitCatalog } from "@/lib/types";
import TestPanel, { useFlowTest, type TestSource } from "../pipeline/TestRun";
import BlockEditor from "./BlockEditor";
import FlowCanvas from "./FlowCanvas";
import FlowPanel, { type FlowResult } from "./FlowPanel";
import Library from "./Library";
import Pane, { IconButton } from "./Pane";
import StepEditor from "./StepEditor";
import Switcher from "./Switcher";
import { Glyph, hueOf, NEUTRAL, type Focus } from "./theme";
import "../pipeline/pipeline.css";
import "./studio.css";

type Props = {
  app: string;
  cat: UnitCatalog;
  reload: () => void;
  h: History; // the template in progress, owned by the Templates area
  dispatch: ActionDispatch<[HistoryAction]>;
  open: string | null; // a saved template to load, from the address; null keeps the one in progress
  selected: string | null; // a block to show beside the canvas, from the address
};

// The template editor: the library of units and blocks on the left, the template on a canvas in the middle, and whatever is chosen on the
// right. One read of the engine's catalog feeds all three; the template being built is one value with its undo history (lib/flowdraft).
export default function TemplateEditor({ app, cat, reload, h, dispatch, open, selected }: Props) {
  const [focus, setFocus] = useState<Focus>(selected ? { kind: "block", id: selected } : null);
  const [lib, setLib] = useState(true);
  const [flash, setFlash] = useState<string | null>(null); // what the last block save said: its editor opens afresh on the new version
  const [result, setResult] = useState<FlowResult | null>(null);
  const { busy, note, run } = useAction();
  const tested = useFlowTest(app);
  const [testRev, setTestRev] = useState<number | null>(null); // the flow as it stood when the test started: the canvas shows the test only on it
  const search = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLElement>(null);
  const opened = useRef<string | null>(null);
  const draft = h.now;
  const { flow, keys } = draft;

  // The address names a saved template: load it, once, unless it is the one already in progress (its unsaved changes are kept). Loading is a
  // change like any other, so what was in progress before can be taken back.
  const [told, setTold] = useState(false);
  const missing = !!open && !told && !cat.recipes.some((r) => r.id === open);
  useEffect(() => {
    if (!open || opened.current === open) return;
    opened.current = open;
    const r = cat.recipes.find((x) => x.id === open);
    if (r && draft.editing !== open) dispatch({ type: "open", recipe: r });
  }, [open, cat.recipes, draft.editing, dispatch]);
  // The address follows what is open, undo included, so a reload opens the same thing. A block beside the canvas names itself instead.
  useEffect(() => {
    if (focus?.kind === "block" || (open && opened.current !== open)) return;
    const want = draft.editing ? ownHash(draft.editing) : buildHash();
    if (window.location.hash !== want) history.replaceState(null, "", want);
  }, [draft.editing, focus, open]);

  // Cmd/Ctrl+Z takes back the last change to the flow. A field keeps its own undo. The window is listened to, not the studio: removing a step
  // removes the node that had the focus, and the next key press would otherwise go nowhere.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (!(e.metaKey || e.ctrlKey) || e.shiftKey || e.altKey || e.key.toLowerCase() !== "z" || !t) return;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) || t.isContentEditable) return;
      if (t !== document.body && !root.current?.contains(t)) return; // pressed somewhere else on the page
      e.preventDefault();
      dispatch({ type: "undo" });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dispatch]);

  const units = cat.units;
  const parts = cat.parts;
  const blocks = useMemo(() => cat.blocks ?? [], [cat.blocks]);
  const groups = useMemo(() => (cat.groups?.length ? cat.groups : [...new Set(units.map((u) => u.group ?? "Other"))]), [cat.groups, units]);
  const byUnit = useMemo(() => new Map(units.map((u) => [u.name, u])), [units]);
  const graph = useMemo(() => flowGraph(flow, units, parts, blocks), [flow, units, parts, blocks]);
  const facts = useMemo(() => flow.steps.map((s) => stepFacts(s, byUnit, parts, blocks)), [flow.steps, byUnit, parts, blocks]);

  const part = flow.kind === "part";
  const full = flow.steps.length >= MAX_STEPS;
  const { state: where, saved } = draftState(draft, cat.recipes, units, blocks);
  const body = () => bodyOf(flow, byUnit, blocks);
  const unchanged = where === "saved";
  const problems = graph.check.problems.length;
  const ready = flow.steps.length > 0 && flow.name.trim().length >= 3;

  // The address follows what is open: a block beside the canvas, else the saved template being edited, else the one in progress.
  const go = (f: Focus, editing = draft.editing) => {
    setFocus(f);
    history.replaceState(null, "", f?.kind === "block" ? buildHash(f.id) : editing ? ownHash(editing) : buildHash());
  };
  const add = (name: string, version?: number): string | null => {
    if (full) return null;
    const key = nextKey(draft);
    const pin = version ?? (name.startsWith(BLOCK) ? blocks.find((b) => `${BLOCK}${b.id}` === name)?.version : undefined);
    dispatch({ type: "add", unit: name, version: pin });
    setFlash(null);
    go({ kind: "step", key });
    return key;
  };
  const preset = (k: string) => {
    if (!cat.presets[k]) return;
    dispatch({ type: "preset", preset: cat.presets[k] });
    go(null, null);
  };
  const showLibrary = () => {
    setLib(true);
    setTimeout(() => search.current?.focus(), 0);
  };

  // The engine's own check, a whole rehearsal for $0, and the save. What they say is shown with the flow, so the flow is what is chosen after.
  const check = () => { go(null); void run("check", "flow_check", "", { app, flow: body() }, (r) => {
    const c = r as unknown as FlowCheck;
    setResult({ rev: draft.rev, checked: c });
    return c.ok ? "The engine checked it: it fits." : "The engine found a problem.";
  }); };
  // The test runs what is saved when nothing changed since, else the flow as it stands here. A part is tested inside a template that uses it.
  const source: TestSource | null = part || !ready ? null : saved && unchanged ? { recipe: saved.id } : { flow: body() };
  const blocked = part ? "A part is tested inside a template that uses it." : !ready ? "Name it and add a step first." : problems ? "Fix what the checks found first." : null;
  const ft = { ...tested, start: (src: TestSource, o: Parameters<typeof tested.start>[1]) => { setTestRev(draft.rev); go(null); return tested.start(src, o); } };
  const testing = tested.test?.state === "running";
  const runs = useMemo(() => (tested.test && testRev === draft.rev ? nodeRuns(tested.test, flow.steps.length) : undefined), [tested.test, testRev, draft.rev, flow.steps.length]);
  const save = () => { go(null); void run("save", "recipe_save", draft.editing ?? "new", { app, recipe: body() }, (r) => {
    const s = r.recipe as Recipe;
    dispatch({ type: "saved", id: s.id });
    go(null, s.id);
    reload();
    return `Saved ${s.name}, version ${s.version}. ${s.kind === "part" ? "Reel templates can use it as one step now." : "It is a template of the reels family now."}`;
  }); };

  const at = focus?.kind === "step" ? keys.indexOf(focus.key) : -1;
  const block = focus?.kind === "block" ? blocks.find((b) => b.id === focus.id) : undefined;
  const unit = block ? byUnit.get(block.unit) : focus?.kind === "unit" ? byUnit.get(focus.name) : undefined;
  const seed = focus?.kind === "unit" ? focus.seed : undefined;
  const state = saved ? `v${saved.version} · ${unchanged ? "saved" : "edited"}` : where === "new" ? "not saved" : "empty";
  const title = flow.name.trim() || (part ? "Untitled part" : "Untitled template");

  return (
    <section ref={root} className={`qx span-all st${lib ? "" : " nolib"}`} aria-label={`Template editor: ${title}`}>
      <header className="st-bar nokey">
        <IconButton kind="panel" label={lib ? "Hide the library" : "Show the library"} pressed={lib} onClick={() => setLib(!lib)} />
        <a className="st-back" href="#templates"><Glyph kind="earlier" size={13} /> Templates</a>
        <span className="st-crumb" aria-hidden="true">/</span>
        <input className="st-name" type="text" value={flow.name} maxLength={60} placeholder={part ? "Name this part" : "Name this template"} aria-label="The flow's name"
          onChange={(e) => dispatch({ type: "meta", patch: { name: e.target.value } })} />
        <Switcher cat={cat} editing={draft.editing} name={title} state={state} unsaved={where === "new" || where === "edited"}
          onOpen={(r) => { dispatch({ type: "open", recipe: r }); go(null, r.id); }} onBlank={(kind) => { dispatch({ type: "blank", kind }); go(null, null); }} onPreset={preset} />
        <div className="st-seg" role="group" aria-label="What it is">
          <button type="button" aria-pressed={!part} title="Brief in, checked reel out" onClick={() => dispatch({ type: "meta", patch: { kind: "reel" } })}>Template</button>
          <button type="button" aria-pressed={part} title="A piece other templates use as one step" onClick={() => dispatch({ type: "meta", patch: { kind: "part" } })}>Part</button>
        </div>
        <span className={`qpill${saved && unchanged ? " ok" : ""}`}>{state}</span>
        <span className="st-gap" />
        {flow.steps.length > 0 && (
          <button type="button" className={`qpill ${problems ? "gate" : "ok"}`} onClick={() => go(null)} aria-label={problems ? `${problems} to fix: show them` : "It fits: show the checks"}>
            {problems ? `! ${problems} to fix` : "✓ fits"}
          </button>
        )}
        <IconButton kind="undo" label="Take back the last change" disabled={!h.past.length} onClick={() => dispatch({ type: "undo" })} />
        <button type="button" className="qbtn" disabled={!!busy || !ready} onClick={check}>{busy === "check" ? "Checking…" : "Check"}</button>
        <button type="button" className="qbtn" disabled={!!busy || !source || !!blocked || !!tested.busy || testing} title="Run every step in order on stand-ins for $0: the brief, the source and booking are stand-ins"
          onClick={() => source && void ft.start(source, { mode: "rehearse" })}>{tested.busy === "test" ? "Starting…" : testing ? "Testing…" : "Test · $0"}</button>
        <button type="button" className="qbtn primary" disabled={!!busy || !ready || problems > 0 || unchanged} onClick={save}>
          {busy === "save" ? "Saving…" : draft.editing ? "Save new version" : "Save"}
        </button>
      </header>
      <div className="st-body">
        {lib && <Library app={app} cat={cat} focus={focus} part={part} full={full} search={search} onFocus={(f) => { setFlash(null); go(f); }} onAdd={add} />}
        <FlowCanvas draft={draft} graph={graph} facts={facts} groups={groups} selected={at >= 0 ? keys[at] : null}
          onSelect={(key) => go(key && keys.includes(key) ? { kind: "step", key } : null)} onRemove={(key) => dispatch({ type: "remove", key })} onDropItem={add} onAdd={showLibrary}
          empty={flow.steps.length === 0 && (
            <div className="st-start" role="group" aria-label="Start a flow">
              <h3>Start a flow</h3>
              <p className="os">Pick a preset, or drag a block or unit here from the library. Each step is wired to the step that makes what it reads.</p>
              <div className="row" style={{ justifyContent: "center" }}>
                {Object.entries(cat.presets).map(([k, p]) => <button key={k} type="button" className="qbtn" title={p.note} onClick={() => preset(k)}>{p.name}{p.kind === "part" ? " (part)" : ""}</button>)}
              </div>
            </div>
          )}
          runs={runs}
          toast={(flash || missing) && <p className="st-toast" role="status">{flash ?? `No saved template "${open}" in this workspace: this is the one in progress.`} <button type="button" className="qbtn ghost" onClick={() => { setFlash(null); setTold(true); }}>Dismiss</button></p>} />
        {at >= 0 ? (
          <StepEditor key={keys[at]} app={app} step={flow.steps[at]} at={at} count={flow.steps.length} facts={facts[at]} cat={cat} repeat={graph.check.repeats[at]}
            problems={graph.check.problems.filter((p) => p.at === at).map((p) => p.text)} hue={hueOf(facts[at].group, groups)}
            onChange={(step) => dispatch({ type: "step", key: keys[at], step })} onMove={(by) => dispatch({ type: "move", key: keys[at], by })}
            onRemove={() => dispatch({ type: "remove", key: keys[at] })} onClose={() => go(null)} onBlockSaved={reload} onOpenBlock={(id) => go({ kind: "block", id })} />
        ) : unit ? (
          <BlockEditor key={block ? `${block.id}-${block.version}` : `new-${unit.name}-${seed?.form.name ?? ""}`} app={app} unit={unit} block={block} cat={cat} seed={seed}
            hue={hueOf(unit.group, groups)} canAdd={!full} onSaved={(id, text) => { setFlash(text); reload(); go({ kind: "block", id }); }} onReload={reload} onClose={() => go(null)} onAdd={add} />
        ) : focus && focus.kind !== "step" ? (
          <Pane label="Not found" hue={NEUTRAL} kind="unknown" eyebrow="Block" title="Not in this workspace" tools={<IconButton kind="close" label="Close" onClick={() => go(null)} />}>
            <section className="st-sec"><p className="pl-err">That block is not in this workspace any more.</p></section>
          </Pane>
        ) : (
          <FlowPanel draft={draft} graph={graph} facts={facts} cat={cat} saved={saved} unchanged={unchanged} result={result} note={note}
            test={!part && <TestPanel app={app} source={source} ft={ft} blocked={blocked} stale={!!tested.test && testRev !== draft.rev} />}
            onMeta={(patch) => dispatch({ type: "meta", patch })} onSelect={(key) => go({ kind: "step", key })} />
        )}
      </div>
    </section>
  );
}
