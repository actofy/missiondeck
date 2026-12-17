"use client";

import Link from "next/link";
import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { cap, num, pctWhole, plural, round1, safeUrl, times, usd } from "@/lib/format";
import type { Pattern, Patterns } from "@/lib/types";
import { criticNote } from "@/lib/words";
import { Blanks, ExtLink, FIELD, StatBoxes, StatusLine } from "../engine/parts";
import { Tag, Thumb } from "./bits";
import MakeReel from "./MakeReel";

const DECIDED = { approve: "Approved.", hold: "Held for later.", reject: "Rejected.", reset: "Back to new." };

export default function PatternCard({ p, data, app }: { p: Pattern; data: Patterns; app: string }) {
  const { busy, note, run } = useAction();
  const [made, setMade] = useState<{ id: string; videos: number | null; openings: string[]; usd: number | null; critic: string } | null>(null);
  const [book, setBook] = useState(data.books[0]?.code ?? "");
  const chosen = data.books.some((b) => b.code === book) ? book : (data.books[0]?.code ?? "");

  const decide = (action: keyof typeof DECIDED) => run(action, "market_decide", p.id, { app, action }, () => DECIDED[action]);

  const make = () => {
    setMade(null);
    return run("make", "market_card", p.id, { app }, (d) => {
      if (typeof d.id !== "string") return "The engine did not say which card it made. Check the Queue.";
      const openings = Array.isArray(d.openings) ? d.openings.filter((o): o is string => typeof o === "string" && o !== "").slice(0, 7) : [];
      setMade({ id: d.id, videos: typeof d.videos === "number" ? d.videos : null, openings, usd: typeof d.usd === "number" ? d.usd : null, critic: criticNote(d) });
      return "";
    });
  };

  const write = () =>
    run("write", "market_write", p.id, { app, book: chosen }, (d) => {
      const count = Array.isArray(d.openings) ? d.openings.length : 0;
      const spent = typeof d.usd === "number" ? ` It cost ${usd(d.usd)}.` : "";
      const judged = typeof d.judged === "boolean" ? (d.judged ? " The lines were ranked two at a time by the judge." : " The lines were not judged; they keep the writer's order.") : "";
      return count ? `Wrote ${plural(count, "opening")}.${spent}${judged}` : `No opening passed the checks.${spent}${judged}`;
    });

  const bookName = (code: string | null) => data.books.find((b) => b.code === code)?.title ?? (code ? `Book ${code}` : "No book");
  const id = `pattern-${p.id}`;
  const decided = p.status !== "new";
  const blocked = !!data.card?.blocked;

  return (
    <article aria-labelledby={id} className="card @container min-w-0 gap-4 p-5">
      <div className="flex flex-wrap items-center gap-2">
        {p.hook_type && <span className="pill">{cap(p.hook_type)}</span>}
        {p.format && <span className="pill">{cap(p.format)}</span>}
        <span className={`pill ml-auto ${p.status === "approved" ? "border-green text-green" : p.status === "rejected" ? "text-muted" : p.status === "held" ? "border-amber text-amber" : ""}`}>{cap(p.status)}</span>
      </div>
      <div id={id}>
        <Blanks text={p.template} className="font-display text-[clamp(20px,3vw,28px)] font-semibold leading-snug" />
      </div>
      {p.why && <p className="text-muted">{p.why}</p>}

      <StatBoxes
        small
        className="grid-cols-2 @min-[26rem]:grid-cols-3 @min-[44rem]:grid-cols-5"
        items={[
          { k: "reels", v: num(p.reels) },
          { k: "accounts", v: num(p.accounts) },
          { k: "median outlier", v: p.median_outlier !== null ? times(p.median_outlier) : "Unknown" },
          { k: "score", v: round1(p.score) },
          ...(p.ours ? [{ k: "our own result", v: `${plural(p.ours.posts, "post")}${p.ours.watch_ratio !== null ? `, ${pctWhole(p.ours.watch_ratio)} watched` : ""}` }] : []),
        ]}
      />

      {p.examples.length > 0 && (
        <ul className="m-0 grid list-none grid-cols-1 gap-2.5 p-0 @min-[26rem]:grid-cols-2 @min-[60rem]:grid-cols-4">
          {p.examples.slice(0, 4).map((e) => {
            const url = safeUrl(e.url);
            const body = (
              <>
                <Thumb src={e.thumb} size={[48, 64]} className="rounded-md" />
                <span className="flex min-w-0 flex-col gap-0.5">
                  <span className="text-[13px] leading-snug">{e.opening ?? e.title}</span>
                  <span className="tag">
                    {e.account}
                    {e.outlier !== null && ` · ${times(e.outlier)}`}
                  </span>
                </span>
              </>
            );
            return (
              <li key={e.id} className="flex">
                {url ? (
                  <ExtLink href={url} className="flex w-full gap-2.5 rounded-lg border border-card-line bg-bg p-2 text-ink no-underline hover:border-ctrl-line">
                    {body}
                  </ExtLink>
                ) : (
                  <div className="flex w-full gap-2.5 rounded-lg border border-card-line bg-bg p-2">{body}</div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {p.status !== "rejected" && (
        <div className="flex flex-col gap-2 border-t border-line pt-4">
          <MakeReel key={p.id} app={app} kind="pattern" refId={p.id} what="this pattern" />
          <p id={`${id}-cost`} className="text-sm text-muted">
            Or a week cut from your own book films: {typeof data.card?.usd === "number" ? `at most ${usd(data.card.usd)} of Claude, ` : ""}one card with seven reels, one a day across our books, each with its own opening on this pattern. The critic scores it; you decide in the Queue. Nothing is made or posted before your yes.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <button type="button" className="btn bg-bg" disabled={!app || busy !== null || p.card_format === null || !!blocked} aria-describedby={`${id}-cost`} onClick={() => void make()}>
              {busy === "make" ? "Making the card…" : "Make a week of seven reels"}
            </button>
            {blocked && <span className="text-sm text-muted">Waiting for fresh numbers (see the note above).</span>}
            {p.card_format === null && <span className="text-sm text-amber">None of our formats can show this pattern&rsquo;s opening yet.</span>}
          </div>
        </div>
      )}

      {made && (
        <div role="status" className="flex flex-col gap-2 rounded-lg border border-green bg-bg p-3 text-sm">
          <p>
            Card made{made.videos !== null ? ` with ${plural(made.videos, "reel")}` : ""}. It waits for your yes in the Queue. <Link href={`/queue#${made.id}`}>Open the card</Link>
            {made.usd !== null && ` It cost ${usd(made.usd)}.`}
            {made.critic}
          </p>
          {made.openings.length > 0 && (
            <ul className="m-0 flex list-disc flex-col gap-1 pl-5">
              {made.openings.map((o, i) => <li key={i}>{o}</li>)}
            </ul>
          )}
        </div>
      )}

      {(p.cards ?? []).filter((c) => c.id !== made?.id).map((c) => (
        <p key={c.id} className="text-sm text-muted">A card from this pattern is in the Queue: <Link href={`/queue#${c.id}`}>{c.title}</Link></p>
      ))}

      <div className="flex flex-wrap items-center gap-2">
        {p.status !== "rejected" && p.status !== "held" && (
          <button type="button" className="btn min-h-9 bg-bg text-sm" disabled={busy !== null} onClick={() => void decide("hold")}>Hold</button>
        )}
        {p.status !== "rejected" && (
          <button type="button" className="btn min-h-9 bg-bg text-sm" disabled={busy !== null} onClick={() => void decide("reject")}>Reject</button>
        )}
        {decided && (
          <button type="button" className="btn min-h-9 bg-bg text-sm text-muted" disabled={busy !== null} onClick={() => void decide("reset")}>Undo</button>
        )}
      </div>

      {p.status === "approved" && (
        <details className="rounded-lg border border-card-line bg-bg p-3">
          <summary className="cursor-pointer text-sm">Only write openings (for the mixer)</summary>
          <div className="mt-3 flex flex-col gap-2">
            <label className="flex flex-wrap items-center gap-2 text-sm">
              <span className="tag">book</span>
              <select className={`${FIELD} min-w-0 max-w-full`} value={chosen} onChange={(e) => setBook(e.target.value)} disabled={data.books.length === 0}>
                {data.books.length === 0 && <option value="">No books</option>}
                {data.books.map((b) => (
                  <option key={b.code} value={b.code}>{b.code} · {b.title}</option>
                ))}
              </select>
            </label>
            <p id={`${id}-wcost`} className="text-sm text-muted">This makes one small Claude call, inside the monthly cap. No card is made and nothing is posted. </p>
            <div>
              <button type="button" className="btn bg-card" disabled={busy !== null || !chosen} aria-describedby={`${id}-wcost`} onClick={() => void write()}>
                {busy === "write" ? "Writing…" : "Write openings for this book"}
              </button>
            </div>
          </div>
        </details>
      )}

      <StatusLine note={note} />

      {p.openings.length > 0 && (
        <div className="flex flex-col gap-2 border-t border-line pt-4">
          <Tag>openings written from this pattern</Tag>
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {p.openings.map((o) => (
              <li key={o.id} className="flex flex-col gap-0.5 rounded-lg border border-card-line bg-bg px-3 py-2">
                <span>{o.text}</span>
                <span className="tag">{bookName(o.book)}</span>
              </li>
            ))}
          </ul>
          <p className="text-sm"><Link href="/market#make">Use them in the mixer</Link></p>
        </div>
      )}
    </article>
  );
}

