"use client";

import { useMemo, useRef, useState } from "react";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { cap, num, plural, times } from "@/lib/format";
import type { Pattern, Patterns } from "@/lib/types";
import { EngineDown, Section, StatusLine } from "./engine/parts";
import { ChapterHead } from "./market/bits";
import PatternCard from "./market/PatternCard";

type Filter = "all" | Pattern["status"];
const STATUSES: Pattern["status"][] = ["new", "approved", "held", "rejected"];
const FIRST = 10; // rows shown before "Show more": the list stays short enough that the sections below are still in reach
const STATUS_TONE: Record<Pattern["status"], string> = { approved: "border-green text-green", held: "border-amber text-amber", rejected: "text-muted", new: "" };

/** A pattern's template on one line, its blanks marked as in the card (spans only: it sits inside a button). */
function Template({ text }: { text: string }) {
  return (
    <span className="block truncate font-semibold leading-snug">
      {text.split(/(\{[^}]*\})/g).map((part, k) =>
        part.startsWith("{") && part.endsWith("}") ? (
          <span key={k} className="mx-0.5 rounded border border-dashed border-accent bg-accent/10 px-1 font-normal text-link">{part.slice(1, -1)}</span>
        ) : (
          <span key={k}>{part}</span>
        ),
      )}
    </span>
  );
}

/** One row of the ranked list: what the pattern says, where it was seen, how far it beat the accounts' usual views, and where it stands. */
function PatternRow({ p, rank, on, onPick }: { p: Pattern; rank: number; on: boolean; onPick: () => void }) {
  const queued = (p.cards?.length ?? 0) > 0;
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onPick}
      className={`grid w-full grid-cols-[1.75rem_minmax(0,1fr)_auto] items-center gap-3 rounded-xl border px-3 py-2.5 text-left transition-colors ${on ? "border-accent bg-card" : "border-card-line bg-bg hover:border-ctrl-line"}`}
    >
      <span className="figure text-sm text-muted">{rank}</span>
      <span className="flex min-w-0 flex-col gap-1">
        <Template text={p.template} />
        <span className="flex flex-wrap gap-x-1.5 text-xs text-muted">
          {[p.hook_type && cap(p.hook_type), p.format && cap(p.format), plural(p.accounts, "account"), plural(p.reels, "reel")].filter(Boolean).join(" · ")}
          {queued && <span className="text-green">· card in the Queue</span>}
        </span>
      </span>
      <span className="flex flex-col items-end gap-1">
        <span className="figure font-semibold" title="median outlier: views against the account's usual">{p.median_outlier !== null ? times(p.median_outlier) : "–"}</span>
        {p.status !== "new" && <span className={`pill !py-0 text-xs ${STATUS_TONE[p.status]}`}>{cap(p.status)}</span>}
      </span>
    </button>
  );
}
const EMPTY: Patterns = { app: "", counts: { new: 0, approved: 0, held: 0, rejected: 0 }, books: [], patterns: [] };

function judgeLine(j: Patterns["judge"]): string | null {
  if (!j) return null;
  const e = j.exam;
  // "correct" may arrive as a fraction, a count of pairs or a percent: read it all three ways.
  const right = e ? (e.correct <= 1 ? e.correct * 100 : e.correct > e.pairs ? e.correct : (e.correct / e.pairs) * 100) : 0;
  const score = e && e.pairs > 0 ? `${Math.round(right)}% of ${e.pairs} pairs` : null;
  if (j.state === "on") return score ? `The judge is on: it picked the real outlier in ${score}. Written openings are ranked two at a time.` : "The judge is on. Written openings are ranked two at a time.";
  if (!e || !score) return "The two-at-a-time judge is off: it has not been examined yet. Written openings keep the writer's order.";
  return `The judge is off: it picked the real outlier in ${score} and needs ${Math.round(e.pass_at <= 1 ? e.pass_at * 100 : e.pass_at)}%. Written openings keep the writer's order.`;
}

export default function PatternsSection() {
  const { data, failed, app: chosen } = useEngine();
  const { note, run } = useAction();
  const [asked, setAsked] = useState<{ finished: string | null } | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [lone, setLone] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  const [all, setAll] = useState(false);
  const detail = useRef<HTMLDivElement>(null);
  const d = useMemo<Patterns>(() => ({ ...EMPTY, ...(data.patterns ?? {}), counts: { ...EMPTY.counts, ...(data.patterns?.counts ?? {}) }, judge: data.patterns?.judge, books: data.patterns?.books ?? [], patterns: data.patterns?.patterns ?? [] }), [data.patterns]);
  const app = d.app || data.market?.app || chosen;
  // Seen in one account only is hidden unless it has a tick, a card in the Queue or written openings.
  const blocked = d.card?.blocked || null;
  const finished = d.card?.refresh?.finished_at ?? null;
  // After a click the button stays "refreshing" until the engine reports a newer finish time (or 90 seconds pass).
  const running = (asked !== null && asked.finished === finished) || d.card?.refresh?.state === "running";
  const reread = async () => {
    setAsked({ finished });
    setTimeout(() => setAsked(null), 90_000);
    if (!(await run("refresh", "numbers_refresh", "-", { app }, () => ""))) setAsked(null);
  };
  const strong = (p: Pattern) => p.accounts >= 2 || p.status !== "new" || (p.cards?.length ?? 0) > 0 || p.openings.length > 0;
  const byStatus = d.patterns.filter((p) => filter === "all" || p.status === filter);
  const hidden = byStatus.filter((p) => !strong(p));
  const shown = lone ? byStatus : byStatus.filter(strong);
  const listed = all ? shown : shown.slice(0, FIRST);
  const current = shown.find((p) => p.id === picked) ?? shown[0] ?? null;
  const pick = (id: string) => {
    setPicked(id);
    // Side by side the card is already in view; stacked (narrow screens) it sits under the list, so bring it up.
    if (window.matchMedia("(max-width: 1023px)").matches) requestAnimationFrame(() => detail.current?.scrollIntoView({ block: "start", behavior: "smooth" }));
  };

  return (
    <Section id="patterns" className="span-all scroll-mt-20">
      <ChapterHead id="patterns-h" eyebrow="pattern library" title="Patterns"
        blurb={<>Hooks that keep working across accounts, strongest first. Pick one to see its examples; &ldquo;Make a card&rdquo; sends it to the Queue, where it waits for your yes.</>} />

      {failed && !data.patterns && <EngineDown className="">The engine is not answering yet, so no patterns can be shown.</EngineDown>}

      {blocked && (
        <div role="status" className="flex flex-col gap-3 rounded-xl border border-amber bg-card p-4">
          <p>{blocked}</p>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className="btn bg-bg" disabled={!app || running} aria-describedby="refresh-cost" onClick={() => void reread()}>
              {running ? "Refreshing the numbers…" : "Refresh the numbers"}
            </button>
            <span id="refresh-cost" className="text-sm text-muted">Free. It reads your own numbers again and takes about half a minute.</span>
          </div>
          {(d.card?.refresh?.errors ?? []).map((e, i) => (
            <p key={i} className="text-sm text-amber">Could not refresh {e.source}: {e.reason}</p>
          ))}
          <StatusLine note={note} />
        </div>
      )}

      {judgeLine(d.judge) && <p className="reading flex gap-2 text-sm text-muted"><span aria-hidden="true" className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full bg-faint" />{judgeLine(d.judge)}</p>}

      <div role="group" aria-label="Show patterns by status" className="flex w-fit max-w-full flex-wrap gap-1 rounded-lg border border-card-line bg-bg p-1">
        <button type="button" aria-pressed={filter === "all"} onClick={() => setFilter("all")} className={`inline-flex min-h-9 items-center gap-2 rounded-md px-3 text-sm transition-colors ${filter === "all" ? "bg-card text-ink shadow-[inset_0_0_0_1px_var(--color-accent)]" : "text-muted hover:text-ink"}`}>
          All <span className="figure text-[12px]">{num(d.patterns.length)}</span>
        </button>
        {STATUSES.map((s) => (
          <button key={s} type="button" aria-pressed={filter === s} onClick={() => setFilter(s)} className={`inline-flex min-h-9 items-center gap-2 rounded-md px-3 text-sm transition-colors ${filter === s ? "bg-card text-ink shadow-[inset_0_0_0_1px_var(--color-accent)]" : "text-muted hover:text-ink"}`}>
            {cap(s)} <span className="figure text-[12px]">{num(d.counts[s])}</span>
          </button>
        ))}
      </div>

      {d.patterns.length === 0 ? (
        <p className="card p-5 text-muted">No patterns yet. They appear after the first run on the Market screen above.</p>
      ) : byStatus.length === 0 ? (
        <p className="card p-5 text-muted">No {filter} patterns.</p>
      ) : (
        <>
          <p className="reading text-sm text-muted">
            {lone
              ? `${plural(shown.length, "pattern")}, including ${hidden.length} seen in one account only. The strongest come first.`
              : `${plural(shown.length, "pattern")} seen in two or more accounts, or with a tick or a card, strongest first.`}
          </p>
          <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
            <div className="flex min-w-0 flex-col gap-3">
              <div className="grid grid-cols-[1.75rem_minmax(0,1fr)_auto] gap-3 px-3 text-xs text-muted" aria-hidden="true">
                <span>#</span><span>pattern · where it was seen</span><span>median outlier</span>
              </div>
              <ol aria-label="Patterns, strongest first" className="m-0 flex list-none flex-col gap-1.5 p-0">
                {listed.map((p, i) => (
                  <li key={p.id}><PatternRow p={p} rank={i + 1} on={p.id === current?.id} onPick={() => pick(p.id)} /></li>
                ))}
              </ol>
              <div className="flex flex-wrap gap-2">
                {shown.length > FIRST && (
                  <button type="button" className="btn bg-bg" onClick={() => setAll(!all)}>
                    {all ? `Show the first ${FIRST}` : `Show ${shown.length - FIRST} more`}
                  </button>
                )}
                {(hidden.length > 0 || lone) && (
                  <button type="button" className="btn bg-bg" onClick={() => setLone(!lone)}>
                    {lone ? "Hide the ones seen in one account" : `Show the ${hidden.length} seen in one account only`}
                  </button>
                )}
              </div>
            </div>
            <div ref={detail} className="min-w-0 scroll-mt-20 lg:sticky lg:top-20 lg:max-h-[calc(100dvh-6rem)] lg:overflow-y-auto lg:overscroll-contain">
              {current && <PatternCard key={current.id} p={current} data={d} app={app} />}
            </div>
          </div>
        </>
      )}
    </Section>
  );
}
