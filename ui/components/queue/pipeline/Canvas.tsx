"use client";

import { Fragment } from "react";
import { DATA_WORDS, ITEM, type StepState } from "@/lib/pipeline";

export type CanvasStep = {
  id: string;
  label: string;
  provider: string | null;
  prompt: string | null; // the named prompt it sends, when it sends one
  makes: string[]; // the data it adds: script, visuals ...
  state?: StepState | null; // on a card: its newest run's state
  note?: string | null; // one short line under it (a cost, a problem)
  problem?: boolean;
  end?: boolean; // a read-out that runs after the last day
  repeat?: string | null; // the list it repeats over: once for each scene
};

const STATE_WORDS: Record<StepState, string> = {
  done: "done", running: "running now", failed: "failed, will try again", paused: "paused for you", queued: "queued", waiting: "not run yet", canceled: "canceled",
};

// The process, left to right: the brief, then each step with the data it adds. Every step is a button that opens the inspector.
export default function Canvas({ steps, selected, onSelect, name, start = ["brief"] }: {
  steps: CanvasStep[];
  selected: string | null;
  onSelect: (id: string) => void;
  name: string;
  start?: string[];
}) {
  return (
    <div className="pl-canvas" role="group" aria-label={name}>
      <ol className="pl-track" style={{ listStyle: "none", margin: 0, padding: 0 }}>
        <li className="pl-start" aria-label="What the first step is given">
          {start.map((d) => <span key={d} className="pl-chip in">{DATA_WORDS[d] ?? d}</span>)}
        </li>
        {steps.map((s, i) => (
          <Fragment key={s.id}>
            <li className="pl-edge" aria-hidden="true"><span className="ar">→</span></li>
            <li style={{ display: "flex" }}>
              <button type="button" className={`pl-node${s.problem ? " problem" : ""}`} data-st={s.state ?? undefined} aria-pressed={selected === s.id}
                onClick={() => onSelect(s.id)} aria-describedby={`pl-${name.replace(/\W+/g, "-")}-${i}`}>
                {s.state && <span className="pl-dot" aria-hidden="true" />}
                <span className="n">{String(i + 1).padStart(2, "0")}{s.end ? " · after the last day" : ""}{s.repeat ? ` · each ${ITEM[s.repeat] ?? s.repeat}` : ""}</span>
                <span className="t">{s.label}</span>
                {s.provider && <span className="p">{s.provider}</span>}
                <span className="b">
                  {s.prompt && <span className="qtag">prompt</span>}
                  {s.makes.map((d) => <span key={d} className="pl-chip">{DATA_WORDS[d] ?? d}</span>)}
                </span>
                <span id={`pl-${name.replace(/\W+/g, "-")}-${i}`} className="p">
                  {s.state ? STATE_WORDS[s.state] : null}{s.state && s.note ? " · " : ""}{s.note}
                </span>
              </button>
            </li>
          </Fragment>
        ))}
      </ol>
    </div>
  );
}
