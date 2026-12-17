"use client";

import { useState } from "react";
import { cap, day, num, pct, tidy } from "@/lib/format";
import { FIELD } from "../engine/parts";
import type { Part, Parts } from "@/lib/types";

export const GROUPS = [
  { kind: "opening", title: "Openings", one: "opening", help: "The first 2 to 3 seconds. Written first, tested most." },
  { kind: "story", title: "Stories", one: "story", help: "The body, cut from a chapter film." },
  { kind: "ending", title: "Endings", one: "ending", help: "What you ask the viewer to do. Only approved wording." },
] as const;

type Sort = "watched" | "views" | "used";
const SHOWN = 20;

const typeOf = (p: Part) => (p.kind === "opening" ? p.hook_type : p.kind === "story" ? p.source : null);

function describe(p: Part, books: Parts["books"]): string {
  const bits: (string | null | undefined)[] = [books.find((b) => b.code === p.book)?.name];
  if (p.kind === "opening" && p.hook_type) bits.push(`${cap(p.hook_type)} opening`);
  if (p.kind === "story" && p.length_s) bits.push(`${Math.round(p.length_s)} seconds`);
  if (p.kind === "story" && p.clean_master === false) bits.push("no clean master");
  if (p.source) bits.push(cap(p.source));
  return bits.filter(Boolean).join(" · ");
}

function value(p: Part, sort: Sort): number {
  const v = sort === "watched" ? p.mean_watch_ratio : sort === "views" ? p.median_views : p.posts;
  return v ?? -1;
}

export function Group({ spec, data }: { spec: (typeof GROUPS)[number]; data: Parts }) {
  const [book, setBook] = useState("");
  const [type, setType] = useState("");
  const [sort, setSort] = useState<Sort>("watched");
  const [all, setAll] = useState(false);

  const mine = data.parts.filter((p) => p.kind === spec.kind);
  const types = [...new Set(mine.map(typeOf).filter((t): t is string => !!t))].sort();
  const rows = mine
    .filter((p) => (!book || p.book === book) && (!type || typeOf(p) === type))
    .sort((a, b) => Number(b.enough) - Number(a.enough) || value(b, sort) - value(a, sort) || a.text.localeCompare(b.text));
  const used = mine.filter((p) => p.posts > 0).length;
  const id = `group-${spec.kind}`;
  const idBooks = new Set(mine.map((p) => p.book).filter(Boolean));

  return (
    <section aria-labelledby={id} className="card min-w-0 gap-4 p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 id={id} className="heading">
          {spec.title} <span className="figure text-base text-muted">{mine.length}</span>
        </h2>
        <p className="text-sm text-muted">{spec.help}</p>
      </div>

      {mine.length === 0 ? (
        <p className="text-muted">Nothing stored yet.</p>
      ) : (
        <>
          <div className="flex flex-wrap gap-3">
            {idBooks.size > 0 && (
              <label className="flex flex-col gap-1 text-sm text-muted">
                Book
                <select className={FIELD} value={book} onChange={(e) => setBook(e.target.value)}>
                  <option value="">All books</option>
                  {data.books.filter((b) => idBooks.has(b.code)).map((b) => <option key={b.code} value={b.code}>{b.name}</option>)}
                </select>
              </label>
            )}
            {types.length > 0 && (
              <label className="flex flex-col gap-1 text-sm text-muted">
                Type
                <select className={FIELD} value={type} onChange={(e) => setType(e.target.value)}>
                  <option value="">All types</option>
                  {types.map((t) => <option key={t} value={t}>{cap(t.replace(/_/g, " "))}</option>)}
                </select>
              </label>
            )}
            <label className="flex flex-col gap-1 text-sm text-muted">
              Sort by
              <select className={FIELD} value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
                <option value="watched">Share watched</option>
                <option value="views">Views</option>
                <option value="used">Most used</option>
              </select>
            </label>
          </div>

          {used === 0 && <p className="text-sm text-muted">No posted reel records {spec.title.toLowerCase()} yet, so there are no results to show for them.</p>}

          {rows.length === 0 ? (
            <p className="text-muted">Nothing matches these filters.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col p-0">
              {rows.slice(0, all ? undefined : SHOWN).map((p) => (
                <li key={p.id} className={`flex flex-wrap items-start justify-between gap-x-6 gap-y-2 border-t border-line py-3 first:border-0 ${p.enough ? "" : "opacity-70"}`}>
                  <div className="min-w-0 flex-[1_1_260px]">
                    <p className={`line-clamp-2 font-medium ${p.enough ? "" : "text-muted"}`}>{cap(tidy(p.text))}</p>
                    <p className="text-sm text-muted">{describe(p, data.books)}</p>
                  </div>
                  <div className="flex min-w-0 flex-[1_1_220px] flex-col gap-1 text-sm sm:items-end">
                    {p.posts === 0 ? (
                      <span className="text-muted">No results yet</span>
                    ) : (
                      <>
                        <span className="flex flex-wrap gap-x-4 gap-y-0.5 text-muted">
                          <span><span className="figure text-ink">{num(p.posts)}</span> {p.posts === 1 ? "post" : "posts"}</span>
                          <span>Median views <span className="figure text-ink">{p.median_views === null ? "–" : num(p.median_views)}</span></span>
                          <span>Watched <span className="figure text-ink">{p.mean_watch_ratio === null ? "–" : pct(p.mean_watch_ratio)}</span></span>
                        </span>
                        {!p.enough && <span className="text-amber">Too few to judge</span>}
                        {p.last_used && <span className="text-muted">Last used {day(p.last_used)}</span>}
                      </>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {rows.length > SHOWN && (
            <div>
              <button type="button" className="btn bg-bg" onClick={() => setAll(!all)}>
                {all ? "Show fewer" : `Show all ${rows.length}`}
              </button>
            </div>
          )}
        </>
      )}
    </section>
  );
}
