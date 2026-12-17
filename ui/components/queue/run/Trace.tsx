"use client";

import { useEffect, useRef } from "react";
import { usdFine } from "@/lib/format";
import type { RunEvent } from "@/lib/types";

// The engine's times may come without a zone: those are UTC.
export const ms = (iso: string) => Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso.replace(" ", "T")}Z`);

function timeAt(iso: string, zone: string): string {
  const t = ms(iso);
  return Number.isNaN(t) ? "" : new Intl.DateTimeFormat("en-US", { timeZone: zone, hour: "numeric", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(t));
}

export const KIND: Record<string, string> = { lease: "took it", stage: "stage", model: "model", tool: "tool", agent: "agent", note: "note", check: "check", done: "done", error: "error", pause: "paused", stall: "stalled", you: "you", start: "start", resume: "resume", wait: "wait", result: "result" };
const WARN = new Set(["error", "stall", "pause"]);

export default function Trace({ events, zone }: { events: RunEvent[]; zone: string }) {
  const box = useRef<HTMLOListElement>(null);
  const stuck = useRef(true); // follow the newest line until the owner scrolls up
  useEffect(() => {
    const el = box.current;
    if (el && stuck.current) el.scrollTop = el.scrollHeight;
  }, [events]);
  if (events.length === 0) return <p className="empty">Nothing has happened yet. Each step writes a line here as it runs.</p>;
  return (
    <ol
      ref={box}
      tabIndex={0}
      aria-label="What happened, oldest first"
      onScroll={(e) => {
        const el = e.currentTarget;
        stuck.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
      }}
      className="trace"
    >
      {events.map((e) => (
        <li key={e.id} className={`${e.kind === "stage" ? "is-stage" : ""}${WARN.has(e.kind) ? " is-warn" : ""}`}>
          <time className="t" dateTime={e.at}>{timeAt(e.at, zone)}</time>
          <span className={`k k-${e.kind}`}>{(KIND[e.kind] ?? e.kind).toUpperCase()}</span>
          <span className="x">{e.text}{e.kind === "you" && typeof (e.data as { actor?: string } | null)?.actor === "string" ? ` (by ${(e.data as { actor: string }).actor})` : ""}</span>
          <span className="c">{e.cost_usd > 0 ? `+${usdFine(e.cost_usd)}` : ""}</span>
        </li>
      ))}
    </ol>
  );
}
