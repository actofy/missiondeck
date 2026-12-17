"use client";

import type { Note } from "@/lib/act-client";
import type { Draft } from "@/lib/flowdraft";
import type { FlowGraph, StepFacts } from "@/lib/flowgraph";
import { usdFine } from "@/lib/format";
import { DATA_WORDS, type Problem } from "@/lib/pipeline";
import type { ReactNode } from "react";
import type { FlowCheck, Recipe, UnitCatalog } from "@/lib/types";
import Pane from "./Pane";

export type FlowResult = { rev: number; checked?: FlowCheck }; // what the engine said about the flow as it stood at `rev`

// The flow itself, shown when no step or block is chosen: its note and whether it books, what the checks say, what the engine's check found,
// its test, and the steps in the order they run (the canvas shows what feeds what; this shows what runs when).
export default function FlowPanel({ draft, graph, facts, cat, saved, unchanged, result, note, test, onMeta, onSelect }: {
  draft: Draft;
  graph: FlowGraph;
  facts: StepFacts[];
  cat: UnitCatalog;
  saved?: Recipe; // the saved template or part this draft is a version of
  unchanged: boolean;
  result: FlowResult | null;
  note: Note | null;
  test?: ReactNode; // the test panel: run the flow step by step with stand-ins at both ends
  onMeta: (patch: { note?: string; book?: boolean }) => void;
  onSelect: (key: string) => void;
}) {
  const { flow, keys } = draft;
  const part = flow.kind === "part";
  // an empty flow is not a problem to fix yet: it gets the hint below, not a warning
  const problems: Problem[] = flow.steps.length ? [...(flow.name.trim().length < 3 ? [{ at: null, text: "Name it first (3 to 60 characters)." }] : []), ...graph.check.problems] : [];
  const fresh = result && result.rev === draft.rev ? result : null;
  const quote = Object.entries(fresh?.checked?.quote_one ?? {});
  return (
    <Pane label="The flow" hue="#6ea8ff" kind={part ? "part" : "start"} eyebrow={part ? "Part" : "Reel template"} title={flow.name.trim() || (part ? "New part" : "New template")}
      sub={saved ? `version ${saved.version}${unchanged ? " · saved" : " · edited, not saved"}` : flow.steps.length ? "a draft, not saved yet" : "nothing here yet"}>
      <section className="st-sec pl-form" aria-label="About it">
        <label>Note<input type="text" value={flow.note ?? ""} maxLength={400} placeholder="What it is for" onChange={(e) => onMeta({ note: e.target.value })} /></label>
        {part ? <p className="os">A part is a piece other templates use as one step. It books nothing.</p> : (
          <label className="check"><input type="checkbox" checked={!!flow.book} onChange={(e) => onMeta({ book: e.target.checked })} />
            Book the passed reels on the card&apos;s channels, then measure them</label>
        )}
      </section>
      <section className="st-sec" aria-label="What the checks say">
        <h4 className="lab">Checks <span>as you build; the engine checks again when you save</span></h4>
        <div role="status">
          {note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}
          {problems.length ? (
            <ul className="st-alerts">
              {problems.map((p, i) => (
                <li key={i}>{p.at === null ? p.text : <button type="button" onClick={() => onSelect(keys[p.at as number])}>{p.text}</button>}</li>
              ))}
            </ul>
          ) : flow.steps.length ? (
            <p className="pl-note ok">Every step has what it reads{part ? `; it needs ${graph.check.inputs.map((d) => DATA_WORDS[d] ?? d).join(", ") || "nothing"} from the template that uses it` : ", and it ends in a checked reel"}.</p>
          ) : <p className="os">Add a step from the library, or start from a preset.</p>}
        </div>
        {fresh?.checked && (fresh.checked.ok ? (
          <div className="pl-run">
            <h4 className="lab">Worst cost of one reel</h4>
            {quote.length ? (
              <ul className="ul">{quote.map(([src, q]) => <li key={src}><b>{src}</b>: {q.calls} call(s), at most {usdFine(q.usd)} · {q.what.join("; ")}</li>)}</ul>
            ) : <p className="os">No paid calls: code and Claude only (inside the card&apos;s Claude limit).</p>}
          </div>
        ) : <p className="pl-err">{fresh.checked.problem}</p>)}
      </section>
      {test && (
        <section className="st-sec" aria-label="Test it">
          <h4 className="lab">Test it <span>every step in order, with what each makes; nothing is booked or posted</span></h4>
          {test}
        </section>
      )}
      {flow.steps.length > 0 && (
        <section className="st-sec" aria-label="The steps in the order they run">
          <h4 className="lab">Run order <span>the engine runs the steps top to bottom</span></h4>
          <ol className="st-order">
            {flow.steps.map((_, i) => {
              const out = graph.check.outs[i];
              const bad = graph.check.problems.some((p) => p.at === i);
              return (
                <li key={keys[i]}>
                  <button type="button" className={bad ? "bad" : undefined} onClick={() => onSelect(keys[i])}>
                    <span className="n">{String(i + 1).padStart(2, "0")}</span>
                    <span className="t">{facts[i].title}</span>
                    <span className="m">{bad ? "needs a fix" : out ? `→ ${DATA_WORDS[out] ?? out}` : ""}</span>
                  </button>
                </li>
              );
            })}
          </ol>
        </section>
      )}
      {!part && cat.checks.length > 0 && (
        <section className="st-sec">
          <details>
            <summary>What is checked before a reel is booked ({cat.checks.length})</summary>
            <ul className="ul">{cat.checks.map((c) => <li key={c}>{c}</li>)}</ul>
          </details>
        </section>
      )}
    </Pane>
  );
}
