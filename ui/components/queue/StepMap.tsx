"use client";

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { edgeClass, edgePath, layout, mapWidth, NODE_GAP, NODE_W, NODE_WORDS, type NodeState } from "@/lib/stepmap";

export type MapNode = {
  id: string;
  kind: string; // the worker kind: Code, Model, Check ...
  name: string;
  state: NodeState | "neutral";
  model?: string; // the model its calls used, when known
  out?: string; // a short line under it
};

export const VERTICAL_UNDER = 620; // the map becomes a vertical list when its box is narrower than this

// The dot-grid box of step nodes, joined by curved edges. Running nodes get the ring, the edge into them moves.
export default function StepMap({ nodes, selected, onSelect, name = "Steps" }: { nodes: MapNode[]; selected?: string | null; onSelect?: (id: string) => void; name?: string }) {
  const box = useRef<HTMLDivElement>(null);
  const dag = useRef<HTMLDivElement>(null);
  const [vert, setVert] = useState(false);
  const [paths, setPaths] = useState<{ d: string; cls: string }[]>([]);
  const pos = layout(nodes.length);
  const key = nodes.map((n) => `${n.id}:${n.state}`).join(",");

  const draw = useCallback(() => {
    const el = dag.current;
    if (!el || vert) return setPaths((p) => (p.length ? [] : p));
    const kids = Array.from(el.querySelectorAll<HTMLElement>(".node"));
    const out: { d: string; cls: string }[] = [];
    for (let i = 1; i < kids.length; i++) {
      const a = kids[i - 1];
      const b = kids[i];
      const sa = a.dataset.st as NodeState;
      const sb = b.dataset.st as NodeState;
      out.push({ d: edgePath({ x: a.offsetLeft, y: a.offsetTop, w: a.offsetWidth, h: a.offsetHeight }, { x: b.offsetLeft, y: b.offsetTop, w: b.offsetWidth, h: b.offsetHeight }), cls: edgeClass(sa, sb) });
    }
    setPaths((p) => (JSON.stringify(p) === JSON.stringify(out) ? p : out));
  }, [vert]);

  // Edges are redrawn whenever the nodes change or the box is resized.
  useLayoutEffect(() => { draw(); }, [draw, key, nodes.length]);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      setVert(el.clientWidth < VERTICAL_UNDER);
      draw();
    });
    ro.observe(el);
    if (dag.current) ro.observe(dag.current);
    return () => ro.disconnect();
  }, [draw]);

  // Keep the running step in view inside the box.
  const run = nodes.find((n) => n.state === "running")?.id;
  useEffect(() => {
    if (!run || vert) return;
    const b = box.current;
    const n = dag.current?.querySelector<HTMLElement>(`[data-node="${CSS.escape(run)}"]`);
    if (b && n && b.scrollWidth > b.clientWidth) b.scrollLeft = Math.max(0, n.offsetLeft - 80);
  }, [run, vert]);

  if (nodes.length === 0) return <p className="empty">This kind of card has no steps.</p>;
  return (
    <div ref={box} className={`dag-box${vert ? " vert" : ""}`} role="group" aria-label={name} tabIndex={-1}>
      <div ref={dag} className="dag" style={{ gridTemplateColumns: `repeat(${nodes.length},minmax(${NODE_W}px,${NODE_W + 110}px))`, minWidth: vert ? undefined : mapWidth(nodes.length), columnGap: NODE_GAP }}>
        <svg aria-hidden="true">{paths.map((p, i) => <path key={i} className={p.cls} d={p.d} />)}</svg>
        {nodes.map((n, i) => (
          <Node key={n.id} n={n} i={i} col={pos[i].col + 1} row={pos[i].row + 1} sel={selected === n.id} onSelect={onSelect} />
        ))}
      </div>
    </div>
  );
}

function Node({ n, col, row, sel, onSelect }: { n: MapNode; i: number; col: number; row: number; sel: boolean; onSelect?: (id: string) => void }) {
  const inner = (
    <>
      <span className="w">{n.kind}</span>
      <span className="nn">{n.name}</span>
      <span className="ns">{n.state === "neutral" ? "" : NODE_WORDS[n.state]}</span>
      <span className="nm">{n.model ?? ""}</span>
      <span className="no">{n.out ?? ""}</span>
    </>
  );
  const cls = `node n-${n.state}${sel ? " sel" : ""}`;
  const style = { gridColumn: col, gridRow: row };
  return onSelect ? (
    <button type="button" data-node={n.id} data-st={n.state} aria-pressed={sel} onClick={() => onSelect(n.id)} className={cls} style={style}>{inner}</button>
  ) : (
    <div data-node={n.id} data-st={n.state} className={cls} style={{ ...style, cursor: "default" }}>{inner}</div>
  );
}
