"use client";

import { useLayoutEffect, useState, type RefObject } from "react";

// One dashed wire. `down` runs from the bottom of `from` to the top of `to` (with an elbow when they are not in line); `side` runs
// level from the side of `from` to `x` (a rail panel tapping into the centre). fx/tx pick the point along each edge (0 left, 1 right).
export type Wire = { from: string; to?: string; kind?: "down" | "side"; color?: "ink" | "ind" | "grn" | "amb" | "soft"; hot?: boolean; lit?: boolean; fx?: number; tx?: number; toX?: "mid-l" | "mid-r"; knot?: boolean };

type Drawn = { d: string; head: string | null; knot: [number, number] | null; color: string; hot: boolean; lit: boolean };

export default function Wires({ board, wires, version }: { board: RefObject<HTMLDivElement | null>; wires: Wire[]; version: string }) {
  const [drawn, setDrawn] = useState<Drawn[]>([]);
  useLayoutEffect(() => {
    const root = board.current;
    if (!root) return;
    const measure = () => {
      // Layout coordinates (the offset chain up to the board), not screen rects: they hold still while the board zooms.
      const box = (id: string) => {
        const el = root.querySelector<HTMLElement>(`[data-wid="${id}"]`);
        if (!el) return null;
        let x = 0, y = 0;
        for (let n: HTMLElement | null = el; n && n !== root; n = n.offsetParent as HTMLElement | null) {
          x += n.offsetLeft;
          y += n.offsetTop;
        }
        return { l: x, r: x + el.offsetWidth, t: y, b: y + el.offsetHeight };
      };
      const mid = box("mid");
      const out: Drawn[] = [];
      for (const w of wires) {
        const a = box(w.from);
        if (!a) continue;
        const color = w.color ?? "ink";
        if (w.kind === "side") {
          if (!mid) continue;
          const y = a.t + (a.b - a.t) / 2, left = w.toX === "mid-r";
          const x1 = left ? a.l : a.r, x2 = left ? mid.r + 6 : mid.l - 6;
          out.push({ d: `M${x1},${y} H${x2}`, head: null, knot: [(x1 + x2) / 2, y], color, hot: !!w.hot, lit: !!w.lit });
          continue;
        }
        const b = w.to ? box(w.to) : null;
        if (!b) continue;
        const x1 = a.l + (a.r - a.l) * (w.fx ?? 0.5), y1 = a.b, x2 = b.l + (b.r - b.l) * (w.tx ?? 0.5), y2 = b.t;
        const my = (y1 + y2) / 2;
        let d: string;
        if (Math.abs(x1 - x2) < 2) d = `M${x1},${y1} V${y2 - 7}`;
        else {
          const s = x2 > x1 ? 1 : -1, r = Math.min(8, Math.abs(x2 - x1) / 2, Math.abs(y2 - y1) / 4);
          d = `M${x1},${y1} V${my - r} Q${x1},${my} ${x1 + s * r},${my} H${x2 - s * r} Q${x2},${my} ${x2},${my + r} V${y2 - 7}`;
        }
        out.push({ d, head: `${x2},${y2} ${x2 - 4.5},${y2 - 8} ${x2 + 4.5},${y2 - 8}`, knot: w.knot === false || Math.abs(x1 - x2) < 2 ? null : [(x1 + x2) / 2, my], color, hot: !!w.hot, lit: !!w.lit });
      }
      setDrawn(out);
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(root);
    return () => ro.disconnect();
  }, [board, wires, version]);

  return (
    <svg className="wires" aria-hidden>
      {drawn.map((w, i) => (
        <g key={i} className={`${w.color}${w.hot ? " hot" : ""}${w.lit ? " lit" : ""}`}>
          <path className="w" d={w.d} />
          {w.head && <polygon className="ah" points={w.head} />}
          {w.knot && <circle className="kn" cx={w.knot[0]} cy={w.knot[1]} r={3.6} />}
          {w.hot && <circle className="pk" r={3.4}><animateMotion dur="2s" repeatCount="indefinite" path={w.d} /></circle>}
        </g>
      ))}
    </svg>
  );
}
