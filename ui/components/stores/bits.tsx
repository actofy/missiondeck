"use client";

import type { ReactNode } from "react";
import { shortDate, SOURCE_TEXT, type SourceKind } from "@/lib/stores";

// The source and the date of a number, as words: "API · Dec 6, 2026". Never colour alone.
export function Src({ source, at }: { source: SourceKind; at: string | null }) {
  const d = shortDate(at);
  return <span className={`qtag ${source === "missing" ? "warn" : source === "agent" ? "ex" : source === "api" ? "real" : ""}`} title={d ? `Read ${d}` : "No date given"}>{SOURCE_TEXT[source]}{d ? ` · ${d}` : " · no date"}</span>;
}

export function Stat({ label, value, source, at }: { label: string; value: ReactNode; source?: SourceKind; at?: string | null }) {
  return (
    <div className="sx-stat">
      <span className="lab">{label}</span>
      <b>{value}</b>
      {source ? <Src source={source} at={at ?? null} /> : null}
    </div>
  );
}
