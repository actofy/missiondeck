"use client";

import { useState } from "react";
import type { Step } from "@/lib/types";
import { Tag, useReducedMotion } from "../market/bits";

const LOCK = (
  <svg aria-hidden="true" width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
    <rect x="3.5" y="7" width="9" height="6.5" rx="1.5" />
    <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" />
  </svg>
);

export function currentStep(steps: Step[]): Step | null {
  return steps.find((s) => s.state === "running") ?? steps.find((s) => s.state === "idle") ?? [...steps].reverse().find((s) => s.state === "done") ?? steps[0] ?? null;
}

// "Step 2 of 10 · what it loops on": a numbered pill for each step. Clicking one scrolls to its section.
export default function StepStrip({ name, steps, targetFor }: { name: string; steps: Step[]; targetFor: (n: number) => string | undefined }) {
  const reduced = useReducedMotion();
  const [look, setLook] = useState<number | null>(null); // the pill under the pointer or focus
  const now = currentStep(steps);
  const shown = steps.find((s) => s.n === look) ?? now;

  const go = (n: number) => {
    const el = document.getElementById(targetFor(n) ?? "");
    if (!el) return;
    el.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "start" });
    el.focus({ preventScroll: true });
  };

  return (
    <nav aria-label={`${name}: steps`} className="flex flex-col gap-2.5 rounded-xl border border-card-line bg-panel px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
        <div className="flex min-w-0 flex-col gap-0.5">
          <p className="font-display text-base font-semibold leading-tight">{name}</p>
          <Tag>{now ? `step ${now.n} of ${steps.length} · ${now.title.toLowerCase()}` : "no steps listed yet"}</Tag>
        </div>
        {steps.length > 0 && (
          <ol className="m-0 flex max-w-full list-none gap-1.5 overflow-x-auto p-1">
            {steps.map((s) => {
              const closed = s.state === "locked" || s.state === "off";
              const here = s.n === now?.n;
              return (
                <li key={s.n}>
                  <button
                    type="button"
                    aria-current={here ? "step" : undefined}
                    aria-label={`Step ${s.n}: ${s.title}.${s.stat ? ` ${s.stat}.` : ""}${closed ? ` ${s.state === "locked" ? "Locked" : "Switched off"}.` : ""}`}
                    title={`${s.title}${s.stat ? `: ${s.stat}` : ""}`}
                    onClick={() => go(s.n)}
                    onMouseEnter={() => setLook(s.n)}
                    onMouseLeave={() => setLook(null)}
                    onFocus={() => setLook(s.n)}
                    onBlur={() => setLook(null)}
                    className={`flex min-h-9 min-w-10 items-center justify-center gap-1 rounded-full border px-2.5 font-mono text-[12px] ${
                      here ? "border-accent bg-accent font-semibold text-bg" : closed ? "border-dashed border-amber/60 text-muted" : s.state === "done" ? "border-green/60 text-green" : "border-ctrl-line text-ink"
                    }`}
                  >
                    {closed && LOCK}
                    {s.state === "running" && <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-lime motion-safe:animate-pulse" />}
                    {String(s.n).padStart(2, "0")}
                  </button>
                </li>
              );
            })}
          </ol>
        )}
      </div>
      <p role="status" className="min-h-5 text-sm text-muted">
        {steps.length === 0 ? (
          "The engine has not listed its steps yet."
        ) : shown ? (
          <>
            <b className="font-semibold text-ink">{shown.title}</b>
            {shown.state === "locked" || shown.state === "off" ? (
              <span className="text-amber"> · {shown.state === "locked" ? "Locked" : "Switched off"}{shown.stat ? `: ${shown.stat}` : ""}</span>
            ) : shown.stat ? (
              ` · ${shown.stat}`
            ) : null}
          </>
        ) : null}
      </p>
    </nav>
  );
}
