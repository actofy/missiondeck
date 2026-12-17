"use client";

import type { ReactNode } from "react";
import { chipOf, tplHash } from "@/lib/tplview";
import type { Card } from "@/lib/types";

// Marks that carry a shape as well as a colour, so state is never told by colour alone.
const s = { "aria-hidden": true, width: 14, height: 14, viewBox: "0 0 16 16", fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round" } as const;
export const IcOk = () => <svg {...s} style={{ color: "var(--green)" }}><circle cx="8" cy="8" r="6.5" /><path d="M5 8.3l2.2 2.2L11 6" /></svg>;
export const IcBad = () => <svg {...s} style={{ color: "var(--amber)" }}><path d="M8 2l6.5 11.5h-13z" /><path d="M8 6.5v3.2M8 11.7v.1" /></svg>;
export const IcTodo = () => <svg {...s} style={{ color: "var(--faint)" }}><circle cx="8" cy="8" r="6.5" strokeDasharray="2.6 2.6" /></svg>;

// The heartbeat trace. It moves only while the run is live.
export function Ecg({ live, bad }: { live: boolean; bad?: boolean }) {
  return (
    <svg className={`ecg ${live ? "on" : bad ? "bad" : ""}`} viewBox="0 0 64 20" aria-hidden="true">
      <path d="M0 11h16l3-7 4 13 4-9 2 3h35" />
    </svg>
  );
}

export function Lab({ children, note }: { children: ReactNode; note?: ReactNode }) {
  return <h3 className="lab">{children}{note ? <span>{note}</span> : null}</h3>;
}

// The key chip on a card: "reels.daily · v1". It opens that template in the Templates view.
export function TemplateChip({ card, className = "" }: { card: Pick<Card, "template" | "template_key" | "template_version" | "template_inferred">; className?: string }) {
  const c = chipOf(card);
  return c.key
    ? <a className={`tchip mono ${className}`} href={tplHash(c.key)} title={c.title}>{c.text}</a>
    : <span className={`tchip none ${className}`} title={c.title}>{c.text}</span>;
}
