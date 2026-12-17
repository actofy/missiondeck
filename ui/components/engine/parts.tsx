"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { Tag } from "../market/bits";
import type { Note as ActNote } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import "./engine.css";

// Small pieces the Market, Editing and Search screens share.

export function Bar({ value, max, color }: { value: number; max: number; color: string }) {
  return (
    <span aria-hidden="true" className="block h-2 w-full min-w-[60px] overflow-hidden rounded-full bg-track">
      <span className="block h-full rounded-full" style={{ width: `${Math.max(2, Math.min(100, (value / (max || 1)) * 100)).toFixed(2)}%`, background: color }} />
    </span>
  );
}

// The small tag label and the headline every section opens with.
export function SectionHead({ id, tag, title, level = 2, children }: { id: string; tag: string; title: string; level?: 1 | 2; children?: ReactNode }) {
  const H = level === 1 ? "h1" : "h2";
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="flex min-w-0 flex-col gap-2">
        <Tag>{tag}</Tag>
        <H id={id} className={`font-display font-semibold leading-[1.1] tracking-[-0.01em] ${level === 1 ? "text-[clamp(28px,5vw,44px)]" : "text-[clamp(24px,4vw,34px)]"}`}>
          {title}
        </H>
      </div>
      {children}
    </div>
  );
}

// A row of small number boxes (`small`: the compact ones inside a card).
export function StatBoxes({ items, className = "", small = false }: { items: { k: string; v: ReactNode }[]; className?: string; small?: boolean }) {
  return (
    <dl className={`m-0 grid gap-2.5 ${className}`}>
      {items.map(({ k, v }) => (
        <div key={k} className={`flex min-w-0 flex-col rounded-lg border border-card-line px-3 ${small ? "gap-0.5 bg-bg py-2" : "gap-1 bg-panel py-2.5"}`}>
          <dt className="tag">{k}</dt>
          <dd className={`figure m-0 ${small ? "break-words text-[15px]" : "text-[clamp(20px,3vw,28px)] leading-none"}`}>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

// What happened after an action (the type lives with act(); here it may also be empty).
export type Note = ActNote | null;

// The line under a button that says what happened.
export function StatusLine({ note, id }: { note: Note; id?: string }) {
  return (
    <div id={id} role="status" className="text-sm">
      {note?.text && (
        <p className={`rounded-lg border bg-bg p-3 ${note.ok ? "border-green" : "border-amber"}`}>
          <span className="sr-only">{note.ok ? "Done. " : "Not done. "}</span>
          {note.text}
        </p>
      )}
    </div>
  );
}

export const QueueLink = ({ children = "Open the Queue" }: { children?: ReactNode }) => <Link href="/queue">{children}</Link>;

export const FIELD = "min-h-11 rounded-lg border border-ctrl-line bg-bg px-3 text-ink placeholder:text-faint";

// A section of a screen: reachable from the step strip by its id. Its heading has the id `${id}-h`, or the one named in labelledBy.
export function Section({ id, labelledBy, className = "", children }: { id: string; labelledBy?: string; className?: string; children: ReactNode }) {
  return (
    <section id={id} aria-labelledby={labelledBy ?? `${id}-h`} tabIndex={-1} className={`flex scroll-mt-20 flex-col gap-4 ${className}`}>
      {children}
    </section>
  );
}

// The alert every screen shows when the engine does not answer. Pass `have` (the screen's data) to say the numbers may be old rather than missing.
export function EngineDown({ have = false, className = "span-all", children }: { have?: boolean; className?: string; children?: ReactNode }) {
  const { retry } = useEngine();
  return (
    <div role="alert" className={`${className} flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber bg-card p-4`}>
      <p>{children ?? (have ? "The engine is not answering, so this may be out of date." : "The engine cannot be reached. Start it, then try again.")}</p>
      <button type="button" onClick={retry} className="btn bg-bg">Try again</button>
    </div>
  );
}

// A link that opens a new tab and says so to a screen reader. Uses Tailwind's `sr-only` (the older `.sr` class is only in the Stores screen and goes with it).
export function ExtLink({ href, className, title, children }: { href: string; className?: string; title?: string; children: ReactNode }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={className} title={title}>
      {children}
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  );
}

// "I {did a large effort} so you don't have to": the {blanks} are drawn as boxes.
export function Blanks({ text, className = "font-display text-lg font-semibold leading-snug" }: { text: string; className?: string }) {
  return (
    <p className={className}>
      {text.split(/(\{[^}]*\})/g).map((part, k) =>
        part.startsWith("{") && part.endsWith("}") ? (
          <span key={k} className="mx-0.5 rounded-md border border-dashed border-accent bg-accent/10 px-1.5 text-link">
            {part.slice(1, -1)}
          </span>
        ) : (
          <span key={k}>{part}</span>
        ),
      )}
    </p>
  );
}
