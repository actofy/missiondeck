"use client";

import { useEffect, useRef, useState } from "react";
import { pct } from "@/lib/format";
import type { Flow } from "@/lib/types";

const SCALE_MAX = 0.5; // the bar runs from 0 to 50%
const TIER = 44; // height of one row of labels
const GAP = 8;

type Marker = { key: string; value: number; label: string; row: "above" | "below"; color: string };
type Placed = Marker & { x: number; left: number; width: number; tier: number };

// Labels sit on their row of the bar; one that would touch its neighbour moves to the next tier out.
function place(markers: Marker[], width: number) {
  const placed: Placed[] = [];
  for (const row of ["above", "below"] as const) {
    const edges: number[] = [];
    for (const m of markers.filter((m) => m.row === row).sort((a, b) => a.value - b.value)) {
      const x = (Math.min(m.value / SCALE_MAX, 1) * width);
      const w = Math.min(Math.max(m.label.length * 7.2, pct(m.value).length * 8.5) + 8, width);
      const left = Math.min(Math.max(x - w / 2, 0), width - w);
      let tier = edges.findIndex((edge) => left >= edge + GAP);
      if (tier < 0) tier = edges.length;
      edges[tier] = left + w;
      placed.push({ ...m, x, left, width: w, tier });
    }
  }
  return placed;
}

export default function PassLine({ line }: { line: Flow["pass_line"] }) {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const own = line.own_history;
  const markers: Marker[] = [];
  if (line.median !== null) markers.push({ key: "median", value: line.median, label: own ? "Your median" : "Starting baseline", row: "above", color: "text-ink" });
  if (line.target) markers.push({ key: "target", value: line.target.value, label: "Outside target", row: "above", color: "text-ink" });
  if (line.stop !== null) markers.push({ key: "stop", value: line.stop, label: "Stop line", row: "below", color: "text-amber" });
  if (line.pass !== null) markers.push({ key: "pass", value: line.pass, label: own ? "Pass line: your top quarter" : "Pass line", row: "below", color: "text-accent" });

  const placed = place(markers, width);
  const tiers = (row: string) => Math.max(1, ...placed.filter((p) => p.row === row).map((p) => p.tier + 1));
  const barTop = 8 + tiers("above") * TIER + 14;
  const belowTop = barTop + 28;
  const height = belowTop + tiers("below") * TIER;
  const at = (v: number) => `${Math.min(v / SCALE_MAX, 1) * 100}%`;
  const summary = markers.map((m) => `${m.label} ${pct(m.value)}`).join(", ");

  return (
    <div className="flex flex-col gap-1">
      <div ref={box} role="img" aria-label={`Share of a video watched, scale 0 to 50%. ${summary}.`} className="relative mx-2" style={{ height }}>
        <div className="absolute inset-x-0 h-3.5 rounded-full bg-track" style={{ top: barTop }} />
        {line.stop !== null && <div className="absolute left-0 h-3.5 rounded-l-full bg-[#5a3a10]" style={{ top: barTop, width: at(line.stop) }} />}
        {line.pass !== null && <div className="absolute right-0 h-3.5 rounded-r-full bg-[#1e3a6b]" style={{ top: barTop, left: at(line.pass) }} />}
        {placed.map((m) => {
          const above = m.row === "above";
          const labelTop = above ? 8 + (tiers("above") - 1 - m.tier) * TIER : belowTop + m.tier * TIER;
          const leaderTop = above ? labelTop + 38 : barTop + 22;
          const leaderEnd = above ? barTop - 12 : labelTop;
          return (
            <div key={m.key} aria-hidden="true">
              {leaderEnd > leaderTop && <div className="absolute w-px bg-faint" style={{ left: m.x, top: leaderTop, height: leaderEnd - leaderTop }} />}
              {m.key === "median" && <div className="absolute h-[38px] w-3.5 -translate-x-1/2 rounded-[7px] bg-ink" style={{ left: m.x, top: barTop - 12 }} />}
              {m.key === "target" && <div className="absolute h-[38px] w-0 -translate-x-px border-l-2 border-dashed border-ink" style={{ left: m.x, top: barTop - 12 }} />}
              {(m.key === "stop" || m.key === "pass") && (
                <div className={`absolute h-[30px] w-0.5 -translate-x-px ${m.key === "stop" ? "bg-amber" : "bg-accent"}`} style={{ left: m.x, top: barTop - 8 }} />
              )}
              <div className={`absolute whitespace-nowrap ${above ? "flex flex-col" : "flex flex-col-reverse"} text-center`} style={{ left: m.left, width: m.width, top: labelTop, height: 38, justifyContent: above ? "flex-start" : "flex-end" }}>
                <span className="text-[13px] leading-[1.35] text-muted">{m.label}</span>
                <span className={`figure leading-[1.35] ${m.color}`}>{pct(m.value)}</span>
              </div>
            </div>
          );
        })}
      </div>
      <div aria-hidden="true" className="mx-2 flex justify-between font-mono text-[11px] text-muted">
        <span>0%</span>
        <span>50%</span>
      </div>
    </div>
  );
}
