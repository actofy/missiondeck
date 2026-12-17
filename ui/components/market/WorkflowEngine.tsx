"use client";

import "@xyflow/react/dist/style.css";
import { Background, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, useViewport, type Edge, type Node, type NodeProps, type OnNodesChange } from "@xyflow/react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { num } from "@/lib/format";
import { NODE_W, POSITIONS, THIRD_ROW } from "@/lib/market";
import type { Graph as GraphData, GraphNode, MarketSource, Trace } from "@/lib/types";
import { label } from "@/lib/words";
import { ChapterHead, KindIcon, Tag } from "./bits";

const STORE_KEY = "cc-market-graph-v1";
const KINDS = [
  { kind: "source", name: "Source", help: "Where reels come from" },
  { kind: "rule", name: "Rule", help: "A fixed step, no model" },
  { kind: "agent", name: "AI agent", help: "Reads or writes with a model" },
  { kind: "store", name: "Store", help: "Keeps what was found" },
  { kind: "person", name: "Person", help: "Waits for your pick" },
] as const;
const KIND_COLOR: Record<string, string> = { source: "var(--color-accent)", rule: "var(--color-muted)", agent: "#c58cff", store: "var(--color-green)", person: "var(--color-amber)" };
const STATE_DOT: Record<string, string> = { live: "bg-green", running: "bg-accent motion-safe:animate-pulse", done: "bg-green", idle: "bg-faint", locked: "bg-amber", off: "bg-grey-bar" };

type Pos = Record<string, { x: number; y: number }>;
type NodeData = { node: GraphNode; note: string | null };
type FlowNode = Node<NodeData, "step">;

function readSaved(key: string): Pos {
  try {
    const raw = JSON.parse(localStorage.getItem(key) ?? "{}");
    return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
  } catch {
    return {};
  }
}
function writeSaved(key: string, p: Pos) {
  try {
    localStorage.setItem(key, JSON.stringify(p));
  } catch {
    // storage may be blocked: positions just do not persist
  }
}

function Step({ data, selected }: NodeProps<FlowNode>) {
  const { node, note } = data;
  const locked = node.state === "locked";
  const off = node.state === "off";
  const running = node.state === "running";
  const handle = "!h-2 !w-2 !border !border-accent !bg-[#1b2840]";
  return (
    <div
      title={locked || off ? note ?? node.sub ?? undefined : undefined}
      style={{ width: NODE_W }}
      className={`rounded-lg border bg-[#0f1726] px-2.5 py-2 text-ink shadow-[0_6px_18px_rgba(0,0,0,0.35)] ${
        running ? "border-lime shadow-[0_0_0_1px_color-mix(in_srgb,var(--color-lime)_33%,transparent),0_0_16px_color-mix(in_srgb,var(--color-lime)_20%,transparent)]" : selected ? "border-accent" : locked ? "border-dashed border-amber/60 opacity-80" : off ? "border-dashed border-ctrl-line opacity-70" : "border-[#2c5a5a]"
      }`}
    >
      <Handle id="l" type="target" position={Position.Left} className={handle} />
      <Handle id="t" type="target" position={Position.Top} className={handle} />
      <Handle id="r" type="source" position={Position.Right} className={handle} />
      <Handle id="b" type="source" position={Position.Bottom} className={handle} />
      <span aria-hidden="true" className={`absolute right-2 top-2 h-1.5 w-1.5 rounded-full ${STATE_DOT[node.state] ?? STATE_DOT.idle}`} />
      <div className="flex items-center gap-2.5">
        <span aria-hidden="true" className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-[#18233a]" style={{ color: KIND_COLOR[node.kind] }}>
          {locked ? (
            <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round">
              <rect x="3.5" y="7" width="9" height="6.5" rx="1.5" />
              <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" />
            </svg>
          ) : (
            <KindIcon kind={node.kind} />
          )}
        </span>
        <div className="min-w-0">
          <p title={node.title} className="truncate font-display text-[14px] font-semibold leading-tight">{node.title}</p>
          <p className="truncate text-[11px] leading-tight text-muted">{node.sub ?? ""}</p>
        </div>
      </div>
      <div className="mt-1.5 flex items-center justify-between gap-2 font-mono text-[10px] lowercase text-muted">
        <span className="truncate">{node.stat ?? ""}</span>
        <span className={`shrink-0 font-semibold ${running ? "text-lime" : locked ? "text-amber" : "text-ink"}`}>{node.state}</span>
      </div>
    </div>
  );
}

const nodeTypes = { step: Step };

// What the graph needs. Market passes its own; Editing and Search bring their own positions and storage key.
export type Layout = { positions: Record<string, { x: number; y: number }>; thirdRow: number };
export type WorkflowProps = {
  graph: GraphData;
  trace: Trace;
  sources?: (Pick<MarketSource, "id" | "label" | "state" | "note"> & { items?: number })[]; // notes for locked steps; the live-inputs row too
  showInputs?: boolean; // the "live inputs" row (Market only)
  layout?: Layout;
  storeKey?: string;
  tag?: string;
  title?: string;
  blurb?: string;
};
const NO_SOURCES: NonNullable<WorkflowProps["sources"]> = [];
const MARKET_LAYOUT: Layout = { positions: POSITIONS, thirdRow: THIRD_ROW };

function Graph({ graph, trace, sources = NO_SOURCES, showInputs = true, layout = MARKET_LAYOUT, storeKey = STORE_KEY }: WorkflowProps) {
  const rf = useReactFlow();
  const { zoom } = useViewport();
  const [saved, setSaved] = useState<Pos>({});
  const [moved, setMoved] = useState<Pos>({});
  const [chosen, setChosen] = useState<string | null>(null);

  useEffect(() => {
    const t = setTimeout(() => setSaved(readSaved(storeKey)), 0); // after mount, so the server and browser draw the same first frame
    return () => clearTimeout(t);
  }, [storeKey]);

  const base = useMemo(() => {
    const unknown = graph.nodes.filter((n) => !layout.positions[n.id]);
    return (n: GraphNode) => moved[n.id] ?? saved[n.id] ?? layout.positions[n.id] ?? { x: unknown.indexOf(n) * 220, y: layout.thirdRow };
  }, [graph.nodes, moved, saved, layout]);

  const nodes: FlowNode[] = useMemo(
    () =>
      graph.nodes.map((n) => ({
        id: n.id,
        type: "step" as const,
        position: base(n),
        data: { node: n, note: sources.find((s) => s.id === n.id)?.note ?? null },
        draggable: true,
        connectable: false,
        deletable: false,
        selectable: true,
      })),
    [graph.nodes, sources, base],
  );

  const edges: Edge[] = useMemo(() => {
    const at = (id: string) => nodes.find((n) => n.id === id)?.position;
    return graph.links
      .filter((l) => at(l.from) && at(l.to))
      .map((l) => {
        const a = at(l.from)!;
        const b = at(l.to)!;
        const vertical = Math.abs(a.x - b.x) < 40 && Math.abs(a.y - b.y) > 40;
        const down = b.y > a.y;
        const turn = b.x < a.x - 100 && b.y > a.y + 100; // the snake's turn: down, across the gap, down
        return {
          id: `${l.from}>${l.to}`,
          source: l.from,
          target: l.to,
          sourceHandle: vertical || turn ? (down ? "b" : "t") : "r",
          targetHandle: vertical || turn ? (down ? "t" : "b") : "l",
          type: turn ? "smoothstep" : "default",
          ...(turn ? { pathOptions: { stepPosition: 0.85, borderRadius: 14 } } : {}),
          animated: true,
          label: l.label ?? undefined,
          labelStyle: { fontFamily: "var(--font-mono)", fontSize: 10, fill: "var(--color-muted)" },
          labelBgStyle: { fill: "var(--color-panel)", stroke: "var(--color-ctrl-line)" },
          labelBgPadding: [5, 3] as [number, number],
          labelBgBorderRadius: 4,
          markerEnd: { type: MarkerType.ArrowClosed, color: "#3b5a86", width: 14, height: 14 },
          deletable: false,
          focusable: false,
        };
      });
  }, [graph.links, nodes]);

  const onNodesChange: OnNodesChange<FlowNode> = useCallback(
    (changes) => {
      const next = changes.applyTo(nodes);
      const p: Pos = {};
      for (const c of changes.getByType("position")) {
        const at = next.find((n) => n.id === c.id)?.position ?? c.position;
        if (at) p[c.id] = at;
      }
      if (Object.keys(p).length) setMoved((m) => ({ ...m, ...p }));
    },
    [nodes],
  );

  const chosenNode = graph.nodes.find((n) => n.id === chosen) ?? null;
  const reset = () => {
    setMoved({});
    setSaved({});
    writeSaved(storeKey, {});
    setTimeout(() => void rf.fitView({ duration: 250, padding: 0.03, maxZoom: 1 }), 50);
  };

  return (
    <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_300px]">
      <div className="flex min-w-0 flex-col gap-2">
        <ul aria-label="What each kind does" className="m-0 flex list-none flex-wrap gap-1.5 p-0">
          {KINDS.map((k) => (
            <li key={k.kind} title={k.help} className="pill !bg-panel">
              <span aria-hidden="true" style={{ color: KIND_COLOR[k.kind] }}>
                <KindIcon kind={k.kind} size={14} />
              </span>
              {k.name}
              <span className="text-muted">· {k.help.toLowerCase()}</span>
            </li>
          ))}
        </ul>
        {showInputs && (
        <ul aria-label="Live inputs" className="m-0 flex list-none flex-wrap items-center gap-1.5 p-0">
          <li><Tag>live inputs</Tag></li>
          {sources.length === 0 && <li className="text-[12px] text-muted">No sweep has run yet.</li>}
          {sources.map((s) => (
            <li key={s.id} title={s.note ?? undefined} className={`pill !bg-panel ${s.state === "locked" ? "border-dashed text-muted" : ""}`}>
              <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${s.state === "locked" ? "bg-amber" : "bg-green"}`} />
              {s.label}
              <span className={`font-mono text-[10px] ${s.state === "locked" ? "text-amber" : "text-green"}`}>{s.state === "locked" ? "locked" : `${num(s.items ?? 0)} ${s.state}`}</span>
            </li>
          ))}
        </ul>
        )}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-card-line bg-panel px-3 py-2">
          <span className="tag">drag to pan · pinch or use the buttons to zoom · drag a step to move it</span>
          <div className="flex items-center gap-1.5">
            <button type="button" aria-label="Zoom out" className="btn !min-h-9 bg-bg !px-3" onClick={() => void rf.zoomOut({ duration: 150 })}>−</button>
            <span className="figure w-12 text-center text-[12px]" aria-label="Zoom level">{Math.round(zoom * 100)}%</span>
            <button type="button" aria-label="Zoom in" className="btn !min-h-9 bg-bg !px-3" onClick={() => void rf.zoomIn({ duration: 150 })}>+</button>
            <button type="button" className="btn !min-h-9 bg-bg" onClick={() => void rf.fitView({ duration: 250, padding: 0.03, maxZoom: 1 })}>Fit all</button>
            <button type="button" className="btn !min-h-9 bg-bg" onClick={reset}>Reset</button>
          </div>
        </div>
        <div className="h-[var(--graph-h)] min-w-0 overflow-hidden rounded-xl border border-card-line bg-[#0a1220]">
          <ReactFlow
            className="market-graph"
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            onNodesChange={onNodesChange}
            onNodeDragStop={(_: unknown, n: FlowNode) => writeSaved(storeKey, { ...saved, ...moved, [n.id]: n.position })}
            onNodeClick={(_: unknown, n: FlowNode) => setChosen(n.id)}
            nodesConnectable={false}
            nodesDraggable
            elementsSelectable
            deleteKeyCode={null}
            fitView
            fitViewOptions={{ padding: 0.03, maxZoom: 1 }}
            minZoom={0.5}
            maxZoom={1.6}
            zoomOnScroll={false} // the page must keep scrolling when the pointer is over the graph; zoom with the buttons or a pinch
            preventScrolling={false}
            aria-label="The loop, as a graph"
            proOptions={{ hideAttribution: true }}
          >
            <Background gap={26} size={1} color="#1b2a40" />
          </ReactFlow>
        </div>
        <div role="status" className="rounded-xl border border-card-line bg-panel p-3 text-sm">
          {chosenNode ? (
            <div className="flex flex-col gap-1">
              <p className="font-display text-base font-semibold">
                {chosenNode.title} <span className="tag">· {label(chosenNode.kind === "agent" ? "AI agent" : chosenNode.kind)}</span>
              </p>
              <p className="text-muted">
                Tool: {chosenNode.tool ?? "none needed"} · State: {chosenNode.state}
                {chosenNode.stat ? ` · ${chosenNode.stat}` : ""}
              </p>
              {(chosenNode.state === "locked" || chosenNode.state === "off") && (
                <p className="text-amber">
                  {chosenNode.state === "locked" ? "Locked: " : "Switched off: "}
                  {sources.find((s) => s.id === chosenNode.id)?.note ?? chosenNode.sub ?? "It needs something from you first."}
                </p>
              )}
            </div>
          ) : (
            <p className="text-muted">Click a step to see what it is, its tool and its state.</p>
          )}
        </div>
      </div>

      <aside aria-label="Live backend trace" className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-3 xl:max-h-[calc(var(--graph-h)+16rem)] xl:overflow-y-auto">
        <div className="flex items-baseline justify-between">
          <Tag>live backend trace</Tag>
          <Tag>{trace.length} / 12</Tag>
        </div>
        {trace.length === 0 ? (
          <p className="text-[13px] text-muted">Nothing has run yet. Each finished step appears here.</p>
        ) : (
          <ol className="m-0 flex list-none flex-col gap-2 p-0">
            {trace.map((t, k) => (
              <li key={`${t.at}${k}`} className="grid grid-cols-[44px_1fr] gap-2 rounded-lg border border-card-line bg-card px-2.5 py-2">
                <time dateTime={t.at} className="font-mono text-[11px] text-faint">
                  {new Date(t.at).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}
                </time>
                <div className="min-w-0">
                  <p className="text-[13px] font-medium leading-tight">{t.title}</p>
                  <p className="text-[12px] leading-snug text-muted">{t.text}</p>
                </div>
              </li>
            ))}
          </ol>
        )}
      </aside>
    </div>
  );
}

export default function WorkflowEngine(props: WorkflowProps) {
  const { graph, tag = "workflow engine", title = "Workflow engine", blurb = "Inspect the loop while the backend keeps running." } = props;
  const running = graph.state === "running";
  return (
    <section aria-labelledby="workflow-title" className="flex flex-col gap-4">
      <ChapterHead id="workflow-title" eyebrow={tag} title={title} blurb={blurb}>
        <dl className="m-0 flex gap-2.5">
          {[
            ["nodes", num(graph.nodes.length)],
            ["links", num(graph.links.length)],
            ["backend", graph.state === "complete" ? "complete" : graph.state],
          ].map(([k, v]) => (
            <div key={k} className="flex min-w-[84px] flex-col gap-0.5 rounded-lg border border-card-line bg-panel px-3 py-2">
              <dt className="tag">{k}</dt>
              <dd className="figure m-0 flex items-center gap-2 text-[18px]">
                {k === "backend" && <span aria-hidden="true" className={`h-2 w-2 rounded-full ${running ? "bg-lime motion-safe:animate-pulse" : graph.state === "complete" ? "bg-green" : "bg-faint"}`} />}
                {v}
              </dd>
            </div>
          ))}
        </dl>
      </ChapterHead>
      <ReactFlowProvider>
        <Graph {...props} />
      </ReactFlowProvider>
    </section>
  );
}
