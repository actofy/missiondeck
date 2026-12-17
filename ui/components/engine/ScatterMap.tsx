"use client";

import { useRef, type KeyboardEvent, type ReactNode } from "react";
// The light chart panel behind the Market, Editing and Search maps: a plot with ticks, guide lines, one tab stop
// and arrow keys between the items. Positions are fractions of the plot, 0 to 1, y counted upward.
export type MapPoint = {
  id: string;
  x: number;
  y: number;
  label: string; // the accessible name
  z: string; // stacking class, so the caller decides what sits on top
  node: ReactNode;
  dy?: number; // a small sideways-of-the-data nudge in pixels, used only to keep chips from hiding each other
};
export type MapGuide = { axis: "x" | "y"; at: number; label: string; style: "dashed" | "dotted" };

// Every computed position is written the same way on the server and in the browser.
export const pc = (v: number) => `${(v * 100).toFixed(2)}%`;
export const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

export default function ScatterMap({
  ariaLabel,
  tag,
  status,
  points,
  order,
  selectedId,
  onSelect,
  xTicks,
  yTicks,
  guides,
  xLabel,
  yLabel,
  badge,
  caption,
  heightClass = "h-[var(--map-h)]",
  leftGutter = "left-11",
}: {
  ariaLabel: string;
  tag: string;
  status?: ReactNode;
  points: MapPoint[]; // in drawing order, the last on top
  order: string[]; // the order the arrow keys walk
  selectedId: string | null;
  onSelect: (id: string) => void;
  xTicks: [number, string][];
  yTicks: [number, string][];
  guides: MapGuide[];
  xLabel: string;
  yLabel: string;
  badge: string;
  caption: ReactNode;
  heightClass?: string;
  leftGutter?: string;
}) {
  const plot = useRef<HTMLDivElement>(null);
  const tabbable = order.includes(selectedId ?? "") ? selectedId : order[0];

  const onKeyDown = (e: KeyboardEvent) => {
    const keys: Record<string, (i: number) => number> = { ArrowRight: (i) => i + 1, ArrowDown: (i) => i + 1, ArrowLeft: (i) => i - 1, ArrowUp: (i) => i - 1, Home: () => 0, End: () => order.length - 1 };
    const move = keys[e.key];
    const here = order.indexOf((e.target as HTMLElement).dataset.id ?? "");
    if (!move || here < 0) return;
    e.preventDefault();
    const next = order[clamp(move(here), 0, order.length - 1)];
    onSelect(next);
    plot.current?.querySelector<HTMLElement>(`[data-id="${CSS.escape(next)}"]`)?.focus();
  };

  return (
    <section aria-label={ariaLabel} className="flex min-w-0 flex-col rounded-xl border border-chart-line bg-chart p-4 text-chart-ink">
      <div className="flex items-start justify-between gap-3">
        <span className="font-mono text-[11px] lowercase tracking-[0.04em] text-chart-muted">{tag}</span>
        {status}
      </div>

      <div className={`relative mt-2 ${heightClass}`}>
        <div ref={plot} onKeyDown={onKeyDown} className={`absolute bottom-8 ${leftGutter} right-3 top-3 border-b border-l border-chart-line`}>
          {yTicks.map(([t, name]) => (
            <div key={name} aria-hidden="true" className="absolute inset-x-0 border-t border-chart-line/70" style={{ top: pc(1 - t) }}>
              <span className="absolute -left-10 w-8 -translate-y-1/2 text-right font-mono text-[10px] text-chart-muted">{name}</span>
            </div>
          ))}
          {xTicks.map(([t, name]) => (
            <div key={name} aria-hidden="true" className="absolute inset-y-0 border-l border-chart-line/70" style={{ left: pc(t) }}>
              <span className="absolute -bottom-6 -translate-x-1/2 whitespace-nowrap font-mono text-[10px] text-chart-muted">{name}</span>
            </div>
          ))}

          {guides.map((g) =>
            g.axis === "y" ? (
              <div key={`y${g.label}`} aria-hidden="true" className={`absolute inset-x-0 z-10 border-t-2 ${g.style === "dashed" ? "border-dashed" : "border-dotted"} border-[#6b7da0]`} style={{ top: pc(1 - g.at) }}>
                <span className="absolute -top-5 right-1 bg-chart/90 px-1 font-mono text-[10px] text-chart-muted">{g.label}</span>
              </div>
            ) : (
              <div key={`x${g.label}`} aria-hidden="true" className={`absolute inset-y-0 z-10 border-l-2 ${g.style === "dashed" ? "border-dashed" : "border-dotted"} border-[#6b7da0]`} style={{ left: pc(g.at) }}>
                <span className="absolute left-1 top-1 bg-chart/90 px-1 font-mono text-[10px] text-chart-muted">{g.label}</span>
              </div>
            ),
          )}

          {points.map((p) => (
            <button
              key={p.id}
              type="button"
              data-id={p.id}
              tabIndex={p.id === tabbable ? 0 : -1}
              aria-label={p.label}
              aria-pressed={p.id === selectedId}
              onClick={() => onSelect(p.id)}
              style={{ left: pc(p.x), top: pc(1 - p.y), ...(p.dy ? { marginTop: p.dy } : {}) }}
              className={`absolute -translate-x-1/2 -translate-y-1/2 border-0 bg-transparent p-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-select ${p.z}`}
            >
              {p.node}
            </button>
          ))}
        </div>
        <span aria-hidden="true" className="absolute left-0 top-0 font-mono text-[10px] text-chart-muted">{yLabel}</span>
        <span aria-hidden="true" className="absolute bottom-0 right-3 font-mono text-[10px] text-chart-muted">{xLabel}</span>
        <span className={`absolute bottom-0 ${leftGutter} rounded-full bg-chart-ink px-3 py-0.5 font-mono text-[11px] text-chart`}>{badge}</span>
      </div>

      <p className="mt-2 font-mono text-[10px] leading-snug text-chart-muted">{caption}</p>
    </section>
  );
}
