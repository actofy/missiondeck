"use client";

import { useMemo, useState } from "react";
import { useAction } from "@/lib/act-client";
import { compact, num, pctWhole, plural, safeUrl } from "@/lib/format";
import { demandX, shortLabel, VERDICT_LOOK, VERDICTS } from "@/lib/search";
import type { Search, SearchQuestion } from "@/lib/types";
import { label } from "@/lib/words";
import ScatterMap, { type MapPoint } from "../engine/ScatterMap";
import { ExtLink, QueueLink } from "../engine/parts";
import { Tag } from "../market/bits";

const Y_TICKS: [number, string][] = [[0, "0%"], [0.25, "25%"], [0.5, "50%"], [0.75, "75%"], [1, "100%"]];
const KINDS = [
  { kind: "page", name: "Make a page card" },
  { kind: "refresh", name: "Refresh our page" },
  { kind: "compare", name: "Make a comparison card" },
] as const;

function Inside({ q, app, total }: { q: SearchQuestion | null; app: string; total: number }) {
  const { busy, note, run } = useAction();

  if (!q) {
    return (
      <section aria-label="Inside the question" className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
        <Tag>inside the question</Tag>
        <p className="text-muted">Pick a question on the map to see who answers it.</p>
      </section>
    );
  }

  const look = VERDICT_LOOK[q.verdict] ?? VERDICT_LOOK.absent;
  const page = q.our_page ? safeUrl(q.our_page.url) : undefined;
  const hasPage = !!q.our_page;
  const held = q.card_id !== null && q.card_id !== undefined && q.card_id !== "";

  const make = (kind: (typeof KINDS)[number]["kind"]) =>
    run(kind, "search_card", q.id, { app, kind }, (d) => `Made a card: ${typeof d.title === "string" && d.title ? d.title : "it is waiting in the Queue"}.`);

  return (
    <section aria-label="Inside the question" tabIndex={0} className="flex min-w-0 flex-col gap-3 rounded-xl border border-card-line bg-panel p-4 lg:max-h-[calc(var(--map-h)+6rem)] lg:overflow-y-auto">
      <div className="flex items-baseline justify-between gap-2">
        <Tag>inside the question</Tag>
        <Tag>{num(total)} in all</Tag>
      </div>
      <div key={q.id} className="flex flex-col gap-3">
        <h3 className="font-display text-xl font-semibold leading-snug">{q.text}</h3>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="pill">{label(q.group)}</span>
          <span className={`font-mono text-[12px] font-medium lowercase ${look.text}`}>{VERDICTS.includes(q.verdict as (typeof VERDICTS)[number]) ? q.verdict : label(q.verdict)} · named in {pctWhole(q.visibility)} of answers</span>
        </div>

        <p className="text-sm">
          {hasPage ? (
            <>
              Our page:{" "}
              {page ? (
                <ExtLink href={page}>{q.our_page?.title || page}</ExtLink>
              ) : (
                q.our_page?.title || "a page of ours"
              )}
            </>
          ) : (
            <span className="text-muted">No page of ours answers this yet.</span>
          )}
        </p>

        {q.engines.length === 0 ? (
          <p className="text-muted">No answer has been stored for this question yet.</p>
        ) : (
          q.engines.map((e) => (
            <div key={e.engine} className="flex flex-col gap-2 rounded-lg border border-card-line bg-bg p-3">
              <p className="flex flex-wrap items-baseline justify-between gap-2">
                <b className="font-display text-base font-semibold">{label(e.engine)}</b>
                <span className="tag">
                  asked {plural(e.asked, "time")} · named us in {num(e.named)}
                </span>
              </p>
              <p className="text-[13px] text-muted">{e.best_position !== null && e.best_position !== undefined ? `Our best place among the names: ${num(e.best_position)}.` : "We are not in the list of names."}</p>
              {e.competitors.length > 0 && (
                <div className="flex flex-col gap-1">
                  <Tag>names it gave</Tag>
                  <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
                    {e.competitors.map((c) => (
                      <li key={c} className="pill">{c}</li>
                    ))}
                  </ul>
                </div>
              )}
              {e.cited.length > 0 && (
                <div className="flex flex-col gap-1">
                  <Tag>domains it cited</Tag>
                  <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
                    {e.cited.map((c, k) => {
                      const u = safeUrl(c.url);
                      return (
                        <li key={`${c.domain}${k}`}>
                          {u ? (
                            <ExtLink href={u} title={c.title ?? undefined} className="pill no-underline">{c.domain}</ExtLink>
                          ) : (
                            <span className="pill">{c.domain}</span>
                          )}
                          {c.read && (
                            <span className="mt-1 block text-[12px] text-muted">
                              {num(c.read.words)} words{c.read.answer_first ? ", answer first" : ""}{c.read.statistics ? `, ${num(c.read.statistics)} numbers` : ""}{c.read.quotes ? `, ${num(c.read.quotes)} quotations` : ""}
                            </span>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              )}
              {e.answer && (
                <details className="rounded-md border border-line px-2.5 py-1.5">
                  <summary className="cursor-pointer text-[13px] font-medium">The stored answer</summary>
                  <p className="mt-1.5 whitespace-pre-line text-[13px] leading-snug text-muted">{e.answer}</p>
                </details>
              )}
            </div>
          ))
        )}

        <div className="flex flex-col gap-2 border-t border-card-line pt-3">
          <Tag>make a card</Tag>
          <div className="flex flex-wrap gap-2">
            {KINDS.filter((k) => k.kind !== "refresh" || hasPage).map((k) => (
              <button key={k.kind} type="button" className="btn bg-card" disabled={!app || held || busy !== null} aria-describedby={held ? "card-held" : "card-note"} onClick={() => void make(k.kind)}>
                {busy === k.kind ? "Making…" : k.name}
              </button>
            ))}
          </div>
          {held && (
            <p id="card-held" className="text-[13px] text-muted">
              A card for this question is already waiting. <QueueLink>Open the Queue to answer it.</QueueLink>
            </p>
          )}
          <div id="card-note" role="status" className="text-sm">
            {note?.text && (
              <p className={`rounded-lg border bg-bg p-3 ${note.ok ? "border-green" : "border-amber"}`}>
                {note.text} {note.ok && <QueueLink>Open the Queue to answer it.</QueueLink>}
              </p>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}

export default function SearchMap({ search, app }: { search: Search; app: string }) {
  const { questions, totals } = search;
  const [pick, setPick] = useState<string | null>(null);
  const selected = questions.find((q) => q.id === pick) ?? questions[0] ?? null;
  const { x, known } = useMemo(() => demandX(questions), [questions]);

  const ranked = useMemo(() => {
    const placed = questions.map((q, i) => ({ q, x: x(q, i) }));
    return [...placed].sort((a, b) => a.x - b.x || b.q.visibility - a.q.visibility);
  }, [questions, x]);
  const order = useMemo(() => ranked.map((r) => r.q.id), [ranked]);
  // With many chips, each is nudged a few pixels up or down by its place in the row, so none hides another.
  const crowded = questions.length > 8;
  const points: MapPoint[] = useMemo(
    () =>
      ranked.map(({ q, x: px }, k) => {
        const picked = q.id === selected?.id;
        const look = VERDICT_LOOK[q.verdict] ?? VERDICT_LOOK.absent;
        return {
          id: q.id,
          x: px,
          y: Math.min(1, Math.max(0, q.visibility)),
          label: `${q.text} Verdict: ${q.verdict}, named in ${pctWhole(q.visibility)} of answers`,
          z: picked ? "z-30" : "z-20",
          dy: crowded ? ((k % 3) - 1) * 22 : 0,
          node: <span className={`block whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-medium leading-tight ${look.tile} ${picked ? "ring-2 ring-select ring-offset-1 ring-offset-chart" : ""}`}>{shortLabel(q)}</span>,
        };
      }),
    [ranked, selected?.id, crowded],
  );

  const demands = questions.map((q) => q.demand).filter((v): v is number => typeof v === "number" && v > 0);
  const xTicks: [number, string][] = known && demands.length > 0 ? [[0.06, `${compact(Math.min(...demands))}`], [0.94, `${compact(Math.max(...demands))}`]] : [];

  return (
    <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_400px] xl:grid-cols-[minmax(0,1fr)_440px]">
      <div className="min-w-0">
        <ScatterMap
          ariaLabel="Visibility map"
          tag="visibility map"
          status={
            <ul aria-label="Verdicts" className="m-0 flex list-none flex-wrap justify-end gap-x-2.5 gap-y-1 p-0">
              {VERDICTS.map((v) => (
                <li key={v} className="flex items-center gap-1 font-mono text-[10px] lowercase text-chart-muted">
                  <span aria-hidden="true" className={`h-2.5 w-2.5 rounded-full border ${VERDICT_LOOK[v].tile}`} />
                  {v}
                </li>
              ))}
            </ul>
          }
          points={points}
          order={order}
          selectedId={selected?.id ?? null}
          onSelect={setPick}
          xTicks={xTicks}
          yTicks={Y_TICKS}
          guides={[]}
          xLabel={known ? "demand, log scale →" : "questions, in the order given →"}
          yLabel="named in ↑"
          badge={`${num(totals.questions || questions.length)} questions`}
          caption={
            <>
              each chip is one question · up is the share of stored answers that name us, 0 to 100%
              {known ? " · across is demand on a log scale" : " · Demand is not known until Search Console is connected, so the questions are spaced evenly in the order given"}
              {crowded && " · chips are nudged a little up or down so none hides another"}
            </>
          }
        />
      </div>
      <div className="min-w-0">
        <Inside q={selected} app={app} total={questions.length} />
      </div>
    </div>
  );
}
