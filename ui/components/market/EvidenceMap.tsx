"use client";

import { useEffect, useMemo, useState } from "react";
import { useAction } from "@/lib/act-client";
import { num, usd } from "@/lib/format";
import type { Market } from "@/lib/types";
import InsideReel from "./InsideReel";
import PerformanceChart from "./PerformanceChart";
import ThumbStrip, { MAP_GRID } from "../engine/ThumbStrip";
import { Section } from "../engine/parts";
import { ChapterHead, Counter, useReducedMotion } from "./bits";

const TOUR_MS = 2500;

export default function EvidenceMap({ market, app }: { market: Market; app: string }) {
  const { items, totals, run } = market;
  const reduced = useReducedMotion();
  const decoded = useMemo(() => items.filter((i) => i.dna !== null), [items]);
  const top = useMemo(() => [...items].sort((a, b) => (b.views ?? -1) - (a.views ?? -1)).slice(0, 60), [items]);
  const [pick, setPick] = useState<string | null>(null);
  const [touring, setTouring] = useState(true);
  const { busy, note, run: send } = useAction();

  const selected = items.find((i) => i.id === pick) ?? decoded[0] ?? items[0] ?? null;
  const position = selected ? items.indexOf(selected) + 1 : 0;
  const running = run.state === "running";
  const tourOn = touring && !reduced && decoded.length > 1;

  useEffect(() => {
    if (!tourOn) return;
    const t = setInterval(() => {
      setPick((cur) => decoded[(decoded.findIndex((d) => d.id === cur) + 1) % decoded.length].id);
    }, TOUR_MS);
    return () => clearInterval(t);
  }, [tourOn, decoded]);

  const choose = (id: string) => {
    setTouring(false);
    setPick(id);
  };
  // Touching anything in the map hands the selection to the person.
  const hold = { onPointerDownCapture: () => setTouring(false), onFocusCapture: () => setTouring(false) };

  const restart = () => send("run", "market_run", "-", { app }, () => "The loop is running on free sources. This screen updates as each step finishes.");

  return (
    <Section id="trend" labelledBy="evidence-title">
      <ChapterHead id="evidence-title" eyebrow="evidence map" title="Reels by outlier score"
        blurb="Every reel we captured, placed by how far it beat its account's usual views. Pick one to see inside it.">
          <span className="pill !px-3 !py-1.5 font-mono">
            <b className="font-semibold"><Counter value={totals.captured} /></b> reels plotted
          </span>
          <span className="pill !px-3 !py-1.5 font-mono">
            <b className="font-semibold"><Counter value={totals.accounts} /></b> accounts
          </span>
          <button type="button" className="btn bg-card" disabled={!app || busy !== null || running} aria-describedby="run-note" onClick={() => void restart()}>
            {running ? "Running…" : busy !== null ? "Starting…" : "Restart loop"}
          </button>
      </ChapterHead>

      <div id="run-note" role="status" className="min-h-0 text-sm empty:hidden">
        {note?.text ? (
          <p className={`rounded-lg border bg-bg p-3 ${note.ok ? "border-green" : "border-amber"}`}>{note.text}</p>
        ) : totals.last_sweep === null && totals.captured === 0 ? (
          <p className="rounded-lg border border-card-line bg-card p-3 text-muted">No sweep has run yet. &ldquo;Restart loop&rdquo; starts one on free sources.</p>
        ) : running ? (
          <p className="text-muted">A run is going. It stops at {usd(run.max_usd)} of model spend; {usd(run.spent_usd)} so far.</p>
        ) : null}
      </div>

      <div className={MAP_GRID}>
        <ThumbStrip
          ariaLabel="Top reels by views"
          tag="top reels · by views"
          empty="Nothing captured yet."
          items={top.map((i) => ({ id: i.id, label: `${i.account}: ${i.title}`, src: i.thumb }))}
          selectedId={selected?.id ?? null}
          onChoose={choose}
          {...hold}
        />
        <div className="min-w-0" {...hold}>
          <PerformanceChart market={market} selectedId={selected?.id ?? null} onSelect={choose} />
        </div>
        <div className="min-w-0">
          <InsideReel item={selected} position={position} total={items.length} app={app} />
          {!tourOn && !reduced && decoded.length > 1 && (
            <button type="button" className="btn mt-2 bg-bg" onClick={() => setTouring(true)}>
              Resume tour
            </button>
          )}
        </div>
      </div>
      <p className="sr-only" aria-live="polite">{selected ? `Showing ${selected.account}: ${selected.title}. ${num(position)} of ${num(items.length)}.` : ""}</p>
    </Section>
  );
}
