"use client";

import { useMemo } from "react";
import { useZone } from "@/lib/engine";
import { clock, dayHeading, dayKey, num, tidy } from "@/lib/format";
import type { Editing } from "@/lib/types";
import { label } from "@/lib/words";
import { Tag } from "../market/bits";

export default function EditingPosting({ posting }: { posting: Editing["posting"] }) {
  const zone = useZone();
  const { slots, limits, reads } = posting;
  const days = useMemo(() => {
    const by = new Map<string, { heading: string; rows: typeof slots }>();
    for (const s of [...slots].sort((a, b) => a.when.localeCompare(b.when))) {
      if (Number.isNaN(Date.parse(s.when))) continue;
      const k = dayKey(s.when, zone);
      if (!by.has(k)) by.set(k, { heading: dayHeading(s.when, zone), rows: [] });
      by.get(k)!.rows.push(s);
    }
    return [...by.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([k, v]) => ({ key: k, ...v }));
  }, [slots, zone]);

  const chips = [
    limits.per_platform_per_day !== null && limits.per_platform_per_day !== undefined ? `${num(limits.per_platform_per_day)} a day on each platform at most` : null,
    limits.min_hours_between !== null && limits.min_hours_between !== undefined ? `at least ${num(limits.min_hours_between)} hours between posts` : null,
    limits.same_book_gap_days !== null && limits.same_book_gap_days !== undefined ? `${num(limits.same_book_gap_days)} days between posts of one book` : null,
  ].filter((c): c is string => c !== null);

  return (
    <div className="grid gap-3 lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
        <Tag>booked slots · your time zone</Tag>
        {days.length === 0 ? (
          <p className="text-muted">Nothing is booked yet.</p>
        ) : (
          days.map((d) => (
            <div key={d.key} className="flex flex-col gap-1.5">
              <h3 className="font-display text-[15px] font-semibold">{d.heading}</h3>
              <ul className="m-0 flex list-none flex-col p-0">
                {d.rows.map((s, k) => (
                  <li key={`${s.when}${s.channel}${k}`} className="grid grid-cols-[84px_1fr] gap-x-3 gap-y-1 border-t border-line py-2 first:border-0 sm:grid-cols-[84px_100px_1fr_auto]">
                    <time dateTime={s.when} className="figure text-[13px]">{clock(s.when, zone)}</time>
                    <span className="pill w-fit">{label(s.channel)}</span>
                    <span className="col-span-2 min-w-0 text-[13px] sm:col-span-1">{s.title ? tidy(s.title) : "Untitled reel"}</span>
                    <span className="col-span-2 flex flex-wrap gap-1.5 sm:col-span-1 sm:justify-end">
                      {s.route && <span className="pill !py-0 text-muted">{label(s.route)}</span>}
                      <span className={`pill !py-0 ${s.status === "booked" ? "border-green/60 text-green" : ""}`}>{label(s.status)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          ))
        )}
      </div>
      <div className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
          <Tag>limits</Tag>
          {chips.length === 0 ? (
            <p className="text-muted">The limits are not listed yet.</p>
          ) : (
            <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
              {chips.map((c) => (
                <li key={c} className="pill">{c}</li>
              ))}
            </ul>
          )}
        </div>
        <div className="flex flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
          <Tag>reads after posting</Tag>
          {reads.length === 0 ? (
            <p className="text-muted">No reads are due yet.</p>
          ) : (
            <dl className="m-0 grid grid-cols-3 gap-2">
              {reads.map((r) => (
                <div key={r.label} className="flex flex-col gap-1 rounded-lg border border-card-line px-3 py-2">
                  <dt className="tag">{r.label}</dt>
                  <dd className="m-0 flex flex-col text-[13px]">
                    <span><b className="figure">{num(r.done)}</b> done</span>
                    <span className={r.due > 0 ? "text-amber" : "text-muted"}><b className="figure">{num(r.due)}</b> due</span>
                  </dd>
                </div>
              ))}
            </dl>
          )}
        </div>
      </div>
    </div>
  );
}
