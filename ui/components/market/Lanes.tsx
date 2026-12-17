"use client";

import { Fragment, useEffect, useMemo, useState } from "react";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { compact, safeUrl, times, usdFine } from "@/lib/format";
import { canSuggest, cardMeta, normalizeLanes, runLine, runPrice, sourceLine, suggestPrice, type Lane, type LaneCard } from "@/lib/lanes";
import { Thumb } from "./bits";
import MakeReel from "./MakeReel";

const SHOWN = 8;          // cards in a lane's row before "Show all"
const POLL_RUNNING = 5000; // while a lane runs, read again this often

function Badge({ best, kind }: { best: boolean; kind: LaneCard["kind"] }) {
  if (best) return <span className="rounded px-1.5 py-0.5 text-[11px] font-medium bg-accent/15 text-link">Best to build</span>;
  if (kind === "idea") return <span className="rounded px-1.5 py-0.5 text-[11px] bg-track text-muted">Idea</span>;
  return null;
}

function Card({ c, on, onPick }: { c: LaneCard; on: boolean; onPick: () => void }) {
  return (
    <li className="w-[168px] shrink-0 snap-start">
      <button type="button" aria-pressed={on} onClick={onPick}
        className={`flex h-full w-full flex-col gap-1.5 rounded-lg border bg-bg p-2 text-left transition-colors ${c.best ? "border-2 border-accent" : on ? "border-accent" : "border-card-line hover:border-ctrl-line"}`}>
        {c.thumb || c.kind === "find" ? <Thumb src={c.thumb} size={[150, 84]} className="w-full rounded-md" /> : null}
        <Badge best={c.best} kind={c.kind} />
        <span className="line-clamp-2 text-[13px] leading-snug text-ink">{c.title ?? "Untitled"}</span>
        <span className="mt-auto text-[11px] text-muted">{cardMeta(c, { compact, times })}</span>
      </button>
    </li>
  );
}

function CardDetail({ c, app, onClose }: { c: LaneCard; app: string; onClose: () => void }) {
  const url = safeUrl(c.url);
  const facts: [string, string | null][] = [
    ["account", c.account], ["hook", c.hook_type], ["format", c.format], ["opening", c.opening], ["pattern", c.pattern],
    ["views", typeof c.views === "number" ? compact(c.views) : null], ["outlier", typeof c.outlier === "number" ? `${times(c.outlier)} the account's usual views` : null],
  ];
  return (
    <div className="flex min-w-0 flex-col gap-3 rounded-lg border border-card-line bg-bg p-3 text-sm">
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-col gap-1">
          <Badge best={c.best} kind={c.kind} />
          <p className="font-medium text-ink">{c.title}</p>
          {c.angle && <p className="text-muted">{c.angle}</p>}
          {c.why && <p className="text-muted">{c.why}</p>}
        </div>
        <button type="button" className="shrink-0 text-muted underline" onClick={onClose}>Close</button>
      </div>
      <dl className="m-0 grid grid-cols-[80px_minmax(0,1fr)] gap-x-3 gap-y-1 text-[13px]">
        {facts.filter(([, v]) => v).map(([k, v]) => (<Fragment key={k}><dt className="tag pt-0.5">{k}</dt><dd className="m-0 break-words">{v}</dd></Fragment>))}
      </dl>
      {c.expired && <p className="text-[13px] text-muted">YouTube&apos;s details for this reel were cleared after 30 days, as its rules ask; our own decode is kept.</p>}
      {url && <a href={url} target="_blank" rel="noreferrer noopener" className="w-fit text-[13px]">Watch the source reel ↗</a>}
      {c.make ? (
        <MakeReel app={app} kind={c.make.kind} refId={c.make.ref} what={c.title ?? "this card"} compact />
      ) : (
        <p className="text-[13px] text-muted">Not decoded yet, so there is no shape to follow. The next live run reads it.</p>
      )}
    </div>
  );
}

function LaneRow({ lane, app, busyLane, onRun }: { lane: Lane; app: string; busyLane: string | null; onRun: (op: "run" | "suggest", lane: Lane) => Promise<void> }) {
  const [open, setOpen] = useState(lane.state !== "locked");
  const [all, setAll] = useState(false);
  const [pick, setPick] = useState<string | null>(null);
  const [ask, setAsk] = useState<"run" | "suggest" | null>(null);
  const cards = all ? lane.cards : lane.cards.slice(0, SHOWN);
  const picked = lane.cards.find((c) => c.id === pick) ?? null;
  const busy = busyLane === lane.id;
  const locked = lane.state === "locked";
  const id = `lane-${lane.id}`;

  return (
    <section aria-labelledby={`${id}-h`} id={id} className={`flex min-w-0 flex-col gap-3 rounded-xl border border-card-line p-4 scroll-mt-20 ${locked ? "bg-transparent" : "bg-card"}`}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <button type="button" aria-expanded={open} aria-controls={`${id}-body`} onClick={() => setOpen(!open)} className="flex min-w-0 items-center gap-2 text-left">
          <span aria-hidden="true" className={`text-muted transition-transform ${open ? "rotate-90" : ""}`}>›</span>
          <h3 id={`${id}-h`} className={`font-display text-base font-semibold ${locked ? "text-muted" : "text-ink"}`}>{lane.name}</h3>
        </button>
        <span className="rounded bg-track px-1.5 py-0.5 text-[11px] text-muted">{sourceLine(lane)}</span>
        <span className="text-[13px] text-muted">
          {locked ? lane.note : <>{lane.state === "running" && <span aria-hidden="true" className="mr-1 inline-block h-2 w-2 animate-pulse rounded-full bg-accent" />}{runLine(lane)} · {lane.counts.cards} card{lane.counts.cards === 1 ? "" : "s"}</>}
        </span>
        {!locked && (
          <span className="ml-auto flex gap-2">
            <button type="button" className="btn !min-h-9 text-[13px]" disabled={busy || lane.state === "running" || lane.state === "waiting"} onClick={() => setAsk(ask === "run" ? null : "run")}>
              {lane.state === "running" ? "Running…" : "Run live"}
            </button>
            <button type="button" className="btn !min-h-9 text-[13px]" disabled={busy || !canSuggest(lane)} title={canSuggest(lane) ? suggestPrice(lane) : "Run it live first: there is nothing decoded to read."}
              onClick={() => setAsk(ask === "suggest" ? null : "suggest")}>
              {busy && ask === null ? "Working…" : "Suggest"}
            </button>
          </span>
        )}
      </div>

      {ask && (
        <div role="group" aria-label={ask === "run" ? "Confirm the live run" : "Confirm the suggestion"} className="flex flex-wrap items-center gap-2 rounded-lg border border-card-line bg-bg px-3 py-2 text-[13px]">
          <span className="min-w-0 flex-1">{ask === "run" ? runPrice(lane) : `${suggestPrice(lane)} It reads this lane's stored cards and marks the best one to build.`}</span>
          <button type="button" className="btn btn-primary !min-h-8 text-[13px]" onClick={() => { const op = ask; setAsk(null); void onRun(op, lane); }}>
            {ask === "run" ? "Run it" : "Suggest"}
          </button>
          <button type="button" className="text-muted underline" onClick={() => setAsk(null)}>Cancel</button>
        </div>
      )}

      {open && !locked && (
        <div id={`${id}-body`} className="flex min-w-0 flex-col gap-3">
          {lane.cards.length === 0 ? (
            <p className="text-[13px] text-muted">No cards yet. Run it live to fill this lane.</p>
          ) : (
            <ul className={`m-0 flex list-none gap-2 p-0 ${all ? "flex-wrap" : "snap-x overflow-x-auto pb-1"}`}>
              {cards.map((c) => <Card key={c.id} c={c} on={pick === c.id} onPick={() => setPick(pick === c.id ? null : c.id)} />)}
              {!all && lane.counts.cards > SHOWN && (
                <li className="flex w-[120px] shrink-0">
                  <button type="button" className="w-full rounded-lg border border-dashed border-card-line text-[13px] text-muted hover:text-ink" onClick={() => setAll(true)}>
                    Show all {lane.counts.cards > lane.cards.length ? `${lane.cards.length} newest` : lane.counts.cards}
                  </button>
                </li>
              )}
            </ul>
          )}
          {all && <button type="button" className="w-fit text-[13px] text-muted underline" onClick={() => setAll(false)}>Show fewer</button>}
          {picked && <CardDetail key={picked.id} c={picked} app={app} onClose={() => setPick(null)} />}
          <details className="text-[13px] text-muted">
            <summary className="w-fit cursor-pointer">About this lane</summary>
            <ul className="mt-2 flex list-disc flex-col gap-1 pl-5">
              {lane.phrases.length > 0 && <li>Searches: {lane.phrases.join(", ")}.</li>}
              <li>{lane.runs} live run{lane.runs === 1 ? "" : "s"}; {lane.counts.finds} reels found, {lane.counts.decoded} decoded; {lane.counts.ideas} ideas suggested.</li>
              {lane.last_run?.note && <li>Last run: {lane.last_run.note}{lane.last_run.spent_usd > 0 ? ` (${usdFine(lane.last_run.spent_usd)})` : ""}.</li>}
              {lane.last_suggest && <li>Last suggestion: {lane.last_suggest.note ?? "picked"} ({usdFine(lane.last_suggest.spent_usd)}).</li>}
              <li>{runPrice(lane)} Suggest: {suggestPrice(lane).toLowerCase()}</li>
            </ul>
          </details>
        </div>
      )}
    </section>
  );
}

export default function Lanes() {
  const { data, app: chosen, failed, refresh } = useEngine();
  const lanes = useMemo(() => normalizeLanes(data["market/lanes"]), [data]);
  const app = lanes.app || chosen;
  const { busy, note, run } = useAction();
  const [busyLane, setBusyLane] = useState<string | null>(null);
  const running = lanes.lanes.some((l) => l.state === "running");

  useEffect(() => { // a live run goes on in the worker: read the lanes again until it ends
    if (!running) return;
    const t = setInterval(() => void refresh(), POLL_RUNNING);
    return () => clearInterval(t);
  }, [running, refresh]);

  const onRun = async (op: "run" | "suggest", lane: Lane) => {
    setBusyLane(lane.id);
    await run(`${op}:${lane.id}`, op === "run" ? "market_lane_run" : "market_lane_suggest", lane.id, { app }, (d) => {
      if (d.ok === false) return typeof d.reason === "string" ? d.reason : "Nothing was done.";
      if (op === "suggest") return `${lane.name}: ${Array.isArray(d.ideas) ? d.ideas.length : 0} ideas added for ${usdFine(Number(d.usd) || 0)}; the best leads the row.`;
      return d.state === "waiting" ? `${lane.name}: a priced card waits for your yes in the Queue.` : `${lane.name} is running. New cards appear here when it ends.`;
    });
    setBusyLane(null);
  };

  if (!data["market/lanes"]) return failed ? <p className="text-muted">The lanes could not be read. The engine may need a restart for the lanes to load.</p>
    : <p role="status" className="animate-pulse text-muted">Loading the lanes…</p>;
  if (lanes.error) return <p role="status" className="rounded-lg border border-amber p-3 text-sm">The market settings name a lane wrongly: {lanes.error}</p>;

  return (
    <div className="flex min-w-0 flex-col gap-3">
      {note?.text && <p role="status" className={`rounded-lg border p-2 text-sm ${note.ok ? "border-card-line" : "border-amber"}`}>{note.text}</p>}
      {busy && <p role="status" className="sr-only">Working…</p>}
      {lanes.lanes.map((l) => <LaneRow key={l.id} lane={l} app={app} busyLane={busyLane} onRun={onRun} />)}
    </div>
  );
}
