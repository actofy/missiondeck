"use client";

import { day, num, tidy } from "@/lib/format";
import type { Editing } from "@/lib/types";
import { label } from "@/lib/words";
import { Counter, Tag, Thumb } from "../market/bits";

const TICK = (
  <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M3 8.5l3.2 3L13 4.5" />
  </svg>
);
const WARN = (
  <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
    <path d="M8 2l6.5 11.5h-13z" />
    <path d="M8 6.5v3M8 11.6v.1" />
  </svg>
);

export function Making({ making }: { making: Editing["making"] }) {
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="font-display text-xl font-semibold">
          <span className="figure"><Counter value={making.done} /></span> of <span className="figure">{num(making.of)}</span> done
        </p>
        <ul aria-label="Tools" className="m-0 flex list-none flex-wrap gap-1.5 p-0">
          {making.tools.map((t) => (
            <li key={t.step} className="pill !bg-card">
              <span className="text-muted">{label(t.step)}</span>
              {t.tool}
            </li>
          ))}
        </ul>
      </div>
      {making.items.length === 0 ? (
        <p className="text-muted">Nothing is being made right now. Reels from a running mission appear here.</p>
      ) : (
        <ul className="cards m-0 list-none gap-2.5 p-0 [--card-min:17rem]">
          {making.items.map((i) => (
            <li key={i.asset_id} className="flex gap-2.5 rounded-lg border border-card-line bg-bg p-2">
              <Thumb src={i.thumb} code={i.book} size={[48, 64]} className="rounded-md" />
              <div className="flex min-w-0 flex-col gap-1">
                <p className="text-[13px] font-medium leading-snug">{tidy(i.title)}</p>
                <p className="tag">
                  {[i.book, i.format ? label(i.format) : null].filter(Boolean).join(" · ")}
                </p>
                <div className="flex flex-wrap gap-1.5">
                  <span className={`pill !py-0 ${i.status === "held" ? "border-amber text-amber" : i.status === "checked" || i.status === "rendered" ? "border-green/60 text-green" : ""}`}>{label(i.status)}</span>
                  {i.step && <span className="pill !py-0 text-muted">at {label(i.step).toLowerCase()}</span>}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export function SecondCheck({ inspector }: { inspector: Editing["inspector"] }) {
  if (inspector.length === 0) return <p className="rounded-xl border border-card-line bg-panel p-4 text-muted">No reel has been inspected yet. Each one is measured after it is made, before it ships.</p>;
  return (
    <ul className="cards m-0 list-none p-0 [--card-min:22rem]">
      {inspector.map((r) => {
        const ship = r.verdict === "ship";
        return (
          <li key={r.asset_id} className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-3">
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <p className="font-display text-[15px] font-semibold leading-snug">{tidy(r.title)}</p>
                {r.checked_at && <Tag>checked {day(r.checked_at)}</Tag>}
              </div>
              <span className={`shrink-0 rounded-md border px-2 py-0.5 font-mono text-[11px] font-semibold uppercase tracking-[0.06em] ${ship ? "border-green text-green" : "border-amber text-amber"}`}>{ship ? "ship" : "held"}</span>
            </div>
            <ul className="m-0 flex list-none flex-col p-0">
              {r.checks.map((c) => (
                <li key={c.name} className="grid grid-cols-[18px_1fr] gap-2 border-t border-line py-1.5 first:border-0">
                  <span className={`pt-0.5 ${c.ok ? "text-green" : "text-amber"}`}>
                    {c.ok ? TICK : WARN}
                    <span className="sr-only">{c.ok ? "Passed" : "Warning"}</span>
                  </span>
                  <div className="min-w-0">
                    <p className="flex flex-wrap items-baseline justify-between gap-x-3 text-[13px]">
                      <span className="font-medium">{c.name}</span>
                      {c.value && <span className="figure text-[12px]">{c.value}</span>}
                    </p>
                    {c.note && <p className="text-[12px] leading-snug text-muted">{c.note}</p>}
                  </div>
                </li>
              ))}
            </ul>
          </li>
        );
      })}
    </ul>
  );
}
