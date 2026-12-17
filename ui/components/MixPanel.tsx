"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { act, plainError } from "@/lib/act-client";
import { NO_ID } from "@/lib/act";
import { useEngine } from "@/lib/engine";
import { cap, day, num, pct, plural, tidy, usd, when } from "@/lib/format";
import { failKind } from "@/lib/market";
import { criticNote, label } from "@/lib/words";
import type { MixPreview, Part, Parts, Settings } from "@/lib/types";
import ConfirmDialog from "./ConfirmDialog";
import { FIELD } from "./engine/parts";

const FORMATS: Record<string, string> = {
  promo: "Promo: the poster, then three excerpts from the book's films",
  text_hook: "Text hook: the poster, then one excerpt",
  glimpse: "Glimpse: the opening over fast cuts, then 5 to 8 seconds of film",
};
const SHOWN = 12;
const field = `${FIELD} w-full min-w-0`;

function result(p: Part): string {
  if (p.posts === 0) return "No results yet";
  const bits = [plural(p.posts, "post"), p.median_views === null ? null : `median ${num(p.median_views)} views`, p.mean_watch_ratio === null ? null : `${pct(p.mean_watch_ratio)} watched`];
  return bits.filter(Boolean).join(", ") + (p.enough ? "" : ", too few to judge");
}

function Picker({ title, number, help, parts, picked, max, onToggle }: {
  title: string;
  number: string;
  help: string;
  parts: Part[];
  picked: string[];
  max: number;
  onToggle: (id: string) => void;
}) {
  const [all, setAll] = useState(false);
  const rows = [...parts].sort((a, b) => Number(b.enough) - Number(a.enough) || (b.mean_watch_ratio ?? -1) - (a.mean_watch_ratio ?? -1) || a.text.localeCompare(b.text));
  const shown = all ? rows : rows.filter((p, i) => i < SHOWN || picked.includes(p.id));
  return (
    <fieldset className="flex min-w-0 flex-[1_1_260px] flex-col gap-2.5 rounded-[10px] border border-card-line bg-panel-deep p-4">
      <legend className="sr-only">{title}</legend>
      <div className="flex items-baseline justify-between gap-2">
        <span className="label text-accent">{number} {title}</span>
        <span className="text-[13px] text-muted">{picked.length} of {max} chosen · {parts.length} stored</span>
      </div>
      <p className="text-[13px] text-muted">{help}</p>
      {parts.length === 0 && <p className="text-sm text-muted">Nothing stored for this book yet.</p>}
      <div className="flex max-h-[clamp(28rem,50vh,60rem)] flex-col gap-2 overflow-y-auto">
        {shown.map((p) => {
          const on = picked.includes(p.id);
          return (
            <label key={p.id} className={`flex min-h-11 items-start gap-2.5 rounded-lg border bg-card px-2.5 py-2 ${on ? "border-accent" : "border-card-line"} ${p.enough ? "" : "opacity-80"}`}>
              <input type="checkbox" className="mt-1 size-4 accent-accent" checked={on} disabled={!on && picked.length >= max} onChange={() => onToggle(p.id)} />
              <span className="min-w-0">
                <span className="line-clamp-2">{cap(tidy(p.text))}</span>
                <span className="block text-[13px] text-muted">{result(p)}</span>
              </span>
            </label>
          );
        })}
      </div>
      {rows.length > shown.length && (
        <button type="button" className="btn self-start bg-bg" onClick={() => setAll(true)}>Show all {rows.length}</button>
      )}
    </fieldset>
  );
}

function usePreview(s: Settings | undefined, query: string | null) {
  const [state, setState] = useState<{ query: string; data?: MixPreview; error?: string } | null>(null);
  useEffect(() => {
    if (!query || !s) return;
    const ctl = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`/api/engine/mix/preview?${query}`, { cache: "no-store", signal: ctl.signal });
        const body = await res.json().catch(() => null);
        if (res.ok) setState({ query, data: body });
        else setState({ query, error: typeof body?.detail === "string" ? body.detail : "The engine could not work this out." });
      } catch (e) {
        if ((e as Error).name !== "AbortError") setState({ query, error: "The engine cannot be reached." });
      }
    }, 350);
    return () => {
      clearTimeout(timer);
      ctl.abort();
    };
  }, [query, s]);
  return query && state?.query === query ? state : null;
}

type Outcome = { kind: "card" | "held" | "full" | "error"; text: string };

export default function MixPanel() {
  const { data } = useEngine();
  if (!data.settings || !data.parts) return null;
  if (data.settings.mix.books.length === 0) return <p className="card p-5 text-muted">No book in the reels pool has a finished chapter yet.</p>;
  return <MixForm s={data.settings} parts={data.parts} />;
}

function MixForm({ s, parts }: { s: Settings; parts: Parts }) {
  const { refresh } = useEngine();
  const [slug, setSlug] = useState("");
  const [chapter, setChapter] = useState(0);
  const [openings, setOpenings] = useState<string[]>([]);
  const [endings, setEndings] = useState<string[]>([]);
  const [format, setFormat] = useState("");
  const [ask, setAsk] = useState(false);
  const [busy, setBusy] = useState(false);
  const [outcome, setOutcome] = useState<Outcome | null>(null);

  const book = s.mix.books.find((b) => b.slug === slug) ?? s.mix.books[0];
  const ch = book.chapters.find((c) => c.n === chapter) ?? book.chapters[0];
  const fmt = format || s.mix.formats[0];
  const max = s.mix.max_picks;
  const mine = (kind: Part["kind"]) => parts.parts.filter((p) => p.kind === kind && (kind === "ending" || !p.book || p.book === book.code));
  const toggle = (set: (f: (v: string[]) => string[]) => void) => (id: string) => set((v) => (v.includes(id) ? v.filter((x) => x !== id) : [...v, id]));
  const ready = !!ch && openings.length > 0 && endings.length > 0 && !!fmt;
  const query = ready ? new URLSearchParams({ app: s.app, book: book.slug, chapter: String(ch.n), openings: openings.join(","), endings: endings.join(","), format: fmt }).toString() : null;
  const live = usePreview(s, query);
  const p = live?.data;
  const ok = !!p && p.card.review.length === 0 && !p.card.no_free_slot;

  const make = async () => {
    setBusy(true);
    // act() directly, not useAction: the screen needs r.status to tell a 409 "full" from "held".
    const r = await act("mix", NO_ID, { app: s.app, book: book.slug, chapter: ch.n, openings, endings, format: fmt });
    setBusy(false);
    setAsk(false);
    setOutcome(r.ok ? { kind: "card", text: criticNote(r.data).trim() } : { kind: failKind(r.status, r.message), text: plainError(r) });
    if (r.ok) {
      setOpenings([]);
      setEndings([]);
    }
    await refresh();
  };

  return (
    <section aria-labelledby="mix-title" className="card span-all gap-4 p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <h2 id="mix-title" className="heading">Build from parts</h2>
        <span className="font-mono text-xs uppercase tracking-[0.04em] text-muted">Book {book.code} · {book.name} · Chapter {ch?.n}</span>
      </div>
      <p className="reading text-sm text-muted">Pick one chapter, some openings and some endings. Every opening meets every ending, so the videos differ by one part and the results show which part held viewers.</p>

      <div className="flex flex-wrap gap-3">
        <label className="flex min-w-0 max-w-full flex-[1_1_14rem] flex-col gap-1 text-sm text-muted">
          Book
          <select className={field} value={book.slug} onChange={(e) => { setSlug(e.target.value); setChapter(0); setOpenings([]); }}>
            {s.mix.books.map((b) => <option key={b.slug} value={b.slug}>{b.code} {b.name}</option>)}
          </select>
        </label>
        <label className="flex min-w-0 max-w-full flex-[1_1_14rem] flex-col gap-1 text-sm text-muted">
          Chapter
          <select className={field} value={ch?.n} onChange={(e) => setChapter(Number(e.target.value))}>
            {book.chapters.map((c) => <option key={c.n} value={c.n}>{c.n}. {c.title}</option>)}
          </select>
        </label>
        <label className="flex min-w-0 max-w-full flex-[1_1_14rem] flex-col gap-1 text-sm text-muted">
          Format
          <select className={field} value={fmt} onChange={(e) => setFormat(e.target.value)}>
            {s.mix.formats.map((f) => <option key={f} value={f}>{FORMATS[f] ?? cap(f.replace(/_/g, " "))}</option>)}
          </select>
        </label>
      </div>

      <div className="flex flex-wrap items-stretch gap-4">
        <Picker title="Opening" number="01" help="The first 2 to 3 seconds, as stored. Written exactly as it is." parts={mine("opening")} picked={openings} max={max} onToggle={toggle(setOpenings)} />
        <Picker title="Ending" number="02" help="What you ask the viewer to do, as stored. It is shown in the last seconds and ends the caption." parts={mine("ending")} picked={endings} max={max} onToggle={toggle(setEndings)} />
        <div className="flex min-w-0 flex-[1_1_300px] flex-col justify-between gap-3 rounded-[10px] border border-accent bg-panel-deep p-4" aria-live="polite">
          <div className="flex flex-col gap-2">
            <span className="label">This mix makes</span>
            <span className="figure text-[40px] leading-none">{openings.length * endings.length}</span>
            <span className="font-medium">{openings.length} openings × {endings.length} endings, one chapter</span>
            {!ready && <p className="text-sm text-muted">Tick at least one opening and one ending to see the combinations, the schedule and the cost.</p>}
            {ready && !live && <p role="status" className="animate-pulse text-sm text-muted">Working out the schedule…</p>}
            {live?.error && <p role="alert" className="rounded-lg border border-amber bg-bg p-3 text-sm">{live.error}</p>}
            {p && (
              <>
                <p className="text-sm">
                  Would finish on <b>{when(p.schedule.last, s.timezone)}</b>, {p.schedule.span_days} days after the first.
                </p>
                <p className="text-sm text-muted">{p.schedule.reason}</p>
                <p className={`text-sm ${p.schedule.within_14_days ? "text-green" : "text-amber"}`}>
                  {p.schedule.within_14_days
                    ? `All ${p.videos.length} finish within ${s.mix.within_days} days.`
                    : p.schedule.suggestion
                      ? `Only ${p.schedule.fits_in_14_days} of ${p.videos.length} post within ${s.mix.within_days} days. The largest mix that does: ${p.schedule.suggestion.openings} openings × ${p.schedule.suggestion.endings} endings, ${p.schedule.suggestion.videos} videos.`
                      : `Only ${p.schedule.fits_in_14_days} of ${p.videos.length} post within ${s.mix.within_days} days.`}
                </p>
                {p.card.review.length > 0 && <p className="rounded-lg border border-amber bg-bg p-3 text-sm">The review would turn this card down now: {p.card.review.join("; ")}.</p>}
                {p.card.no_free_slot && <p className="rounded-lg border border-amber bg-bg p-3 text-sm">No free slot: {p.card.no_free_slot}.</p>}
                <p className="text-sm text-muted">Making the card costs at most {usd(p.cost.worst_case_usd)} of model budget.</p>
              </>
            )}
          </div>
          <button type="button" className="btn btn-primary justify-center" disabled={!ok || busy} onClick={() => setAsk(true)}>
            Make this a card
          </button>
          {outcome && (
            <p role="status" className={`rounded-lg border bg-bg p-3 text-sm ${outcome.kind === "card" ? "border-green" : "border-amber"}`}>
              {outcome.kind === "card" ? (
                <><b>Became a card.</b> It waits for your answer in the <Link href="/queue">Queue</Link>. Nothing is made or posted until you say Yes there.{outcome.text && ` ${outcome.text}`}</>
              ) : (
                <><b>{outcome.kind === "full" ? "No free slot." : outcome.kind === "held" ? "Held back." : "Not done."}</b> {outcome.text}</>
              )}
            </p>
          )}
        </div>
      </div>

      {p && (
        <details className="rounded-[10px] border border-card-line bg-panel-deep p-4">
          <summary className="min-h-11 cursor-pointer font-medium">The {p.videos.length} videos and when each would post</summary>
          <ol className="m-0 mt-2 flex list-none flex-col p-0">
            {p.videos.map((v) => (
              <li key={v.n} className="flex flex-wrap justify-between gap-x-6 gap-y-1 border-t border-line py-2 first:border-0">
                <span className="min-w-0 flex-[1_1_320px]">
                  <span className="figure mr-2 text-muted">{v.n}</span>
                  {cap(tidy(v.opening.text))} <span className="text-muted">→</span> {cap(tidy(v.ending.text))}
                </span>
                <span className="text-sm text-muted">{day(v.when)}, {label(s.default_channels.join(", "))}</span>
              </li>
            ))}
          </ol>
        </details>
      )}

      {ask && p && (
        <ConfirmDialog title={`Make a card for ${p.videos.length} videos?`} confirmLabel="Make this a card" busy={busy} onConfirm={() => void make()} onCancel={() => setAsk(false)}>
          <p>A card is created and scored by the review and the critic, like any other. It uses at most {usd(p.cost.worst_case_usd)} of model budget.</p>
          <p>Nothing is made or posted until you say Yes to that card in the Queue.</p>
          <p className="text-sm text-muted">
            {p.videos.length} videos of {p.book_name}, chapter {ch?.n}, would post on {s.default_channels.map(label).join(", ")} from {when(p.videos[0].when, s.timezone)} to {when(p.schedule.last, s.timezone)}.
          </p>
        </ConfirmDialog>
      )}
    </section>
  );
}
