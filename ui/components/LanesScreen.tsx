"use client";

import { useEngine } from "@/lib/engine";
import { useRead } from "./queue/pipeline/useRead";

type Lane = { slug: string; group: string; name: string; mode_word: string; next_step: string; built: boolean };
type Lanes = { lanes: Lane[] };
type SourceRow = { slug: string; state: string; last_fetch: string | null; newest_day: string | null; age_hours: number | null; missing_key: string | null; words: string };
type Sources = { sources: SourceRow[] };

export default function LanesScreen() {
  const { app } = useEngine();
  const url = app ? `/api/engine/v2/lanes?app=${encodeURIComponent(app)}` : null;
  const { data, error } = useRead<Lanes>(url);
  const sources = useRead<Sources>(app ? `/api/engine/v2/sources?app=${encodeURIComponent(app)}` : null);
  const groups = ["Grow", "Convert", "Keep", "Run"];
  return (
    <>
      <div className="ops-hero span-all">
        <span className="eyebrow">Growth operations / {app || "…"}</span>
        <h1 className="font-display text-[34px] font-semibold leading-[1.15]">Lanes</h1>
        <p className="reading text-base text-muted">Each lane, its mode, and what it will do next. A lane that is not built says so.</p>
      </div>
      {error && <p className="span-all text-muted">{error}</p>}
      {!data && !error && <p className="span-all text-muted">Loading lanes…</p>}
      <section className="card span-all gap-3 p-6">
        <h2 className="heading">Sources</h2>
        {sources.error && <p className="text-muted">{sources.error}</p>}
        {!sources.data && !sources.error && <p className="text-muted">Loading sources…</p>}
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {(sources.data?.sources ?? []).map((row) => (
            <li key={row.slug} className="flex flex-wrap items-baseline justify-between gap-2 border-t border-line pt-2 first:border-0 first:pt-0">
              <span><strong>{row.slug}</strong> <span className="tag ml-2">{row.state}</span>{row.missing_key && <span className="tag ml-2">Missing key {row.missing_key}</span>}</span>
              <span className="text-[13px] text-muted">{row.words}{row.last_fetch ? ` Last fetch ${row.last_fetch}.` : ""}</span>
            </li>
          ))}
        </ul>
      </section>
      {groups.map((group) => (
        <section key={group} className="card span-all gap-3 p-6">
          <h2 className="heading">{group}</h2>
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {(data?.lanes ?? []).filter((lane) => lane.group === group).map((lane) => (
              <li key={lane.slug} className="flex flex-wrap items-baseline justify-between gap-2 border-t border-line pt-2 first:border-0 first:pt-0">
                <span><strong>{lane.name}</strong> <span className="tag ml-2">{lane.mode_word}</span></span>
                <span className="text-[13px] text-muted">{lane.next_step}</span>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}
