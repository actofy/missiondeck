"use client";

import { useMemo } from "react";
import { num, times } from "@/lib/format";
import type { Market, MarketItem } from "@/lib/types";
import ScatterMap, { clamp, type MapPoint } from "../engine/ScatterMap";
import { Counter, Thumb } from "./bits";

const AGE_MIN = 0.7;
const AGE_MAX = 200;
const OUT_MIN = 0.2;
const OUT_MAX = 150;
const X_TICKS: [number, string][] = [[1, "1 day"], [7, "1 wk"], [30, "1 mo"], [90, "3 mo"]];
const Y_TICKS = [0.3, 1, 3, 10, 30, 100];

const fx = (age: number) => (Math.log(clamp(age, AGE_MIN, AGE_MAX)) - Math.log(AGE_MIN)) / (Math.log(AGE_MAX) - Math.log(AGE_MIN));
const fy = (out: number) => (Math.log(clamp(out, OUT_MIN, OUT_MAX)) - Math.log(OUT_MIN)) / (Math.log(OUT_MAX) - Math.log(OUT_MIN));

type Plotted = MarketItem & { age_days: number; outlier: number };
const plottable = (i: MarketItem): i is Plotted => i.age_days !== null && i.outlier !== null;

export default function PerformanceChart({ market, selectedId, onSelect }: { market: Market; selectedId: string | null; onSelect: (id: string) => void }) {
  const { items, totals, decoding } = market;
  const dots = useMemo(() => items.filter(plottable), [items]);
  const order = useMemo(() => [...dots].sort((a, b) => a.age_days - b.age_days || a.outlier - b.outlier).map((i) => i.id), [dots]);
  const left = items.length - dots.length;
  // Background first, kept on top of it, the chosen one last.
  const points: MapPoint[] = useMemo(
    () =>
      [...dots]
        .sort((a, b) => Number(a.kept) - Number(b.kept) || Number(a.id === selectedId) - Number(b.id === selectedId))
        .map((i) => {
          const picked = i.id === selectedId;
          return {
            id: i.id,
            x: fx(i.age_days),
            y: fy(i.outlier),
            label: `${i.account}: ${i.title}`,
            z: picked ? "z-30" : i.kept ? "z-20" : "z-[15]",
            node: i.kept ? (
              <Thumb src={i.thumb} size={[18, 24]} className={`rounded-[3px] border ${picked ? "scale-125 border-select ring-2 ring-select ring-offset-1 ring-offset-chart" : "border-white shadow-[0_0_0_1px_rgba(24,32,46,0.35)]"}`} />
            ) : (
              <span className={`block h-2 w-2 rounded-[1px] ${picked ? "scale-150 bg-select ring-2 ring-select ring-offset-1 ring-offset-chart" : "bg-[#aab3c3]"}`} />
            ),
          };
        }),
    [dots, selectedId],
  );

  return (
    <ScatterMap
      ariaLabel="Performance map"
      tag="performance map"
      status={
        <span className="flex items-center gap-2 font-mono text-[11px] lowercase tracking-[0.04em] text-chart-muted" role="status">
          <span aria-hidden="true" className={`h-2 w-2 rounded-full ${decoding.running ? "bg-select motion-safe:animate-pulse" : "bg-slate"}`} />
          decoding · <Counter value={decoding.done} /> / {num(decoding.of)}
        </span>
      }
      points={points}
      order={order}
      selectedId={selectedId}
      onSelect={onSelect}
      xTicks={X_TICKS.map(([t, name]) => [fx(t), name])}
      yTicks={Y_TICKS.map((t) => [fy(t), times(t)])}
      guides={[
        { axis: "y", at: fy(totals.gate_x), label: `the gate: ${times(totals.gate_x)} the account's usual views`, style: "dashed" },
        ...(totals.median_age_days !== null ? [{ axis: "x" as const, at: fx(totals.median_age_days), label: `market median ${num(totals.median_age_days)} days old`, style: "dotted" as const }] : []),
      ]}
      xLabel="days since posting →"
      yLabel="outlier ↑"
      badge={`all captured ${num(totals.captured)}`}
      caption={
        <>
          each tile is one reel · days since posting across, outlier score up, both log scale · pictures are the reels that passed the gate, grey squares the rest · dashed line = {times(totals.gate_x)} the account&apos;s usual views
          {left > 0 && ` · ${num(left)} without an outlier score are left off`}
        </>
      }
    />
  );
}
