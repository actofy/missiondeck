"use client";

import "@xyflow/react/dist/style.css";
import { Background, BaseEdge, Controls, EdgeLabelRenderer, getBezierPath, Handle, Panel, Position, ReactFlow, ReactFlowProvider, useReactFlow,
  type Edge, type EdgeProps, type Node, type NodeProps, type OnNodesChange } from "@xyflow/react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type CSSProperties, type DragEvent, type ReactNode } from "react";
import type { Draft } from "@/lib/flowdraft";
import type { NodeRun } from "@/lib/flowtest";
import { bestPer, END, NODE, place, START, type FlowGraph, type Route, type StepFacts, type XY } from "@/lib/flowgraph";
import { DATA_WORDS, ITEM } from "@/lib/pipeline";
import { DRAG_TYPE, Glyph, hueOf, NEUTRAL } from "./theme";

const SAND = "#e3c58f"; // what the flow is given: the brief, a part's inputs
const OUT = 14; // how far past its step a routed wire runs before it turns down into the channel
const ORIGIN: [number, number] = [0, 0.5]; // a node's position is its left edge and its middle, so one line runs through a row of nodes
const CLEAR = { top: 62, bottom: 56, x: 30 }; // the room the canvas's own buttons take, kept free of nodes
const FIT = { padding: { top: `${CLEAR.top}px`, bottom: `${CLEAR.bottom}px`, x: `${CLEAR.x}px` } as const, maxZoom: 1 };
const word = (d: string) => DATA_WORDS[d] ?? d;

type Badge = { text: string; tone?: "block" | "warn" };
type StepData = { n: number; title: string; doer: string; kind: string; hue: string; reads: string; makes: string | null; badges: Badge[]; problems: number };
type EdgeNodeData = { title: string; sub: string; hue: string; kind: string };
type StepNodeT = Node<StepData, "step">;
type StartNodeT = Node<EdgeNodeData, "start">;
type EndNodeT = Node<EdgeNodeData, "end">;
type AnyNode = StepNodeT | StartNodeT | EndNodeT;
type WireData = { label: string; hue: string; optional: boolean; route: Route; lit: boolean | null }; // lit: it touches the chosen step (null when none is chosen)
type WireEdge = Edge<WireData, "wire">;
type Pos = Record<string, XY>;

const hue = (h: string) => ({ "--hue": h }) as CSSProperties;
// Each step's state in the test, by its place in the flow. A context, not node data: a new node object each second would be hidden by the canvas
// until it measured the node again.
const Runs = createContext<(NodeRun | null)[] | undefined>(undefined);

// One step: who does it, what it reads and what it makes. Its wires come in on the left and leave on the right.
function StepNode({ data, selected }: NodeProps<StepNodeT>) {
  const run = useContext(Runs)?.[data.n - 1] ?? null;
  return (
    <div className={`st-node${selected ? " sel" : ""}${data.problems ? " bad" : ""}${run ? ` run-${run.state}` : ""}`} style={hue(data.hue)}>
      <Handle id="l" type="target" position={Position.Left} />
      <div className="st-node-h">
        <span className="st-ico"><Glyph kind={data.kind} size={18} /></span>
        <div>
          <p className="st-node-t" title={data.title}>{data.title}</p>
          <p className="st-node-s">{data.doer}</p>
        </div>
        <span className="st-node-n">{String(data.n).padStart(2, "0")}</span>
      </div>
      {data.badges.length > 0 && (
        <div className="st-badges">{data.badges.map((b) => <span key={b.text} className={`st-badge${b.tone ? ` ${b.tone}` : ""}`}>{b.text}</span>)}</div>
      )}
      <div className="st-node-io">
        <span className="in" title={data.reads}>{data.reads}</span>
        <span className="out">{data.makes ? `→ ${data.makes}` : "→ ?"}</span>
      </div>
      {run && <p className="st-node-run"><span className="dot" aria-hidden="true" />Test: {run.text}</p>}
      {data.problems > 0 && <span className="st-bang" aria-hidden="true">!</span>}
      <Handle id="r" type="source" position={Position.Right} />
    </div>
  );
}

// Where the flow starts (what it is given) and where it ends (what leaves it).
function EdgeNode({ data, type }: NodeProps<StartNodeT | EndNodeT>) {
  return (
    <div className={`st-node ${type}`} style={hue(data.hue)}>
      {type === "end" && <Handle id="l" type="target" position={Position.Left} />}
      <div className="st-node-h">
        <span className="st-ico"><Glyph kind={data.kind} size={18} /></span>
        <div>
          <p className="st-node-t" title={data.title}>{data.title}</p>
          <p className="st-node-s">{data.sub}</p>
        </div>
      </div>
      {type === "start" && <Handle id="r" type="source" position={Position.Right} />}
    </div>
  );
}

// A line through these points with its corners rounded.
function rounded(pts: [number, number][], radius: number): string {
  let d = `M ${pts[0][0]},${pts[0][1]}`;
  for (let i = 1; i < pts.length - 1; i++) {
    const [px, py] = pts[i - 1];
    const [x, y] = pts[i];
    const [nx, ny] = pts[i + 1];
    const before = Math.hypot(x - px, y - py);
    const after = Math.hypot(nx - x, ny - y);
    const r = Math.min(radius, before / 2, after / 2);
    if (r < 0.5) { d += ` L ${x},${y}`; continue; }
    d += ` L ${x - ((x - px) / before) * r},${y - ((y - py) / before) * r} Q ${x},${y} ${x + ((nx - x) / after) * r},${y + ((ny - y) / after) * r}`;
  }
  const [ex, ey] = pts[pts.length - 1];
  return `${d} L ${ex},${ey}`;
}

// A wire that is not a curve between neighbours: out of its step, down into the channel under its band, along it (and round the left side when
// its target is more than one band down), and into its target from the gap before it. Its name sits on the first run along the channel.
function routed(sx: number, sy: number, tx: number, ty: number, r: NonNullable<Route>): [string, number, number] {
  const a = sx + OUT;
  const z = tx - r.inset;
  const round = r.x !== null && r.y2 !== null ? [[r.x, r.y], [r.x, r.y2], [z, r.y2]] as [number, number][] : [[z, r.y]] as [number, number][];
  return [rounded([[sx, sy], [a, sy], [a, r.y], ...round, [z, ty], [tx, ty]], 10), (a + round[0][0]) / 2, r.y];
}

// A wire, in the colour of the step that made what it carries, named by it. Light runs along it the way the data goes.
function Wire({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data }: EdgeProps<WireEdge>) {
  const route = data?.route ?? null;
  const [path, x, y] = route ? routed(sourceX, sourceY, targetX, targetY, route) : getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  const color = data?.hue ?? NEUTRAL;
  const state = data?.lit == null ? "" : data.lit ? " lit" : " dim";
  return (
    <>
      <BaseEdge path={path} className={`st-wire${data?.optional ? " opt" : ""}${state}`} style={{ stroke: color }} interactionWidth={0} />
      <path d={path} className={`st-wire-flow${state}`} style={{ stroke: color }} />
      {data?.label && (
        <EdgeLabelRenderer>
          <span className={`st-wire-label${data.optional ? " opt" : ""}${state}`} style={{ ...hue(color), transform: `translate(-50%,-50%) translate(${x}px,${y}px)` }}>
            {data.label}{data.optional ? " · when there" : ""}
          </span>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const nodeTypes = { step: StepNode, start: EdgeNode, end: EdgeNode };
const edgeTypes = { wire: Wire };

type Props = {
  draft: Draft;
  graph: FlowGraph;
  facts: StepFacts[];
  groups: string[];
  selected: string | null; // the chosen step's key
  onSelect: (key: string | null) => void;
  onRemove: (key: string) => void;
  onDropItem: (name: string) => string | null; // a library item dropped here: adds the step and answers its key
  onAdd: () => void; // "Add a step": opens the library
  empty?: ReactNode; // shown in the middle of a canvas with no steps
  toast?: ReactNode; // one line over the canvas: what the last save said
  runs?: (NodeRun | null)[]; // each step's state in the test running now or last, by its place in the flow
};

function Graph({ draft, graph, facts, groups, selected, onSelect, onRemove, onDropItem, onAdd, empty, toast, runs }: Props) {
  const rf = useReactFlow<AnyNode, WireEdge>();
  const stage = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState<{ w: number; h: number } | null>(null); // the canvas's size: it decides how many columns a band holds
  const [moved, setMoved] = useState<Pos>({}); // where the owner dragged a node to; "Tidy up" forgets it
  const [over, setOver] = useState(false);
  const dropped = useRef(false);
  const { flow, keys } = draft;
  const reel = (flow.kind ?? "reel") === "reel";

  useEffect(() => {
    const el = stage.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => {
      const { width: w, height: h } = e.contentRect;
      setRoom((r) => (r && Math.abs(r.w - w) < 32 && Math.abs(r.h - h) < 32 ? r : { w, h }));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const per = useMemo(() => (room ? bestPer(graph, room.w - CLEAR.x * 2, room.h - CLEAR.top - CLEAR.bottom) : 99), [graph, room]);
  const at = useMemo(() => place(graph, per), [graph, per]);

  const nodes: AnyNode[] = useMemo(() => {
    if (!flow.steps.length) return []; // an empty canvas shows its start card, not a lone start node
    const pos = (id: string, base: XY) => moved[id] ?? base;
    const base = { connectable: false, selectable: true } as const;
    const start: StartNodeT = {
      id: START, type: "start", position: pos(START, at.start), ...base, deletable: false, selectable: false, ariaLabel: reel ? "Start: the card's brief" : "Start: what the part is given",
      data: reel ? { title: "Brief", sub: "what the card asks for", hue: SAND, kind: "start" }
        : { title: "Inputs", sub: graph.check.inputs.map(word).join(", ") || "what its steps ask for", hue: SAND, kind: "start" },
    };
    const steps: StepNodeT[] = flow.steps.map((s, i) => {
      const f = facts[i];
      const b = f.block;
      const n = f.resolved?.candidates ?? s.candidates ?? 1;
      const repeat = graph.check.repeats[i];
      const problems = graph.check.problems.filter((p) => p.at === i).length;
      const makes = graph.check.outs[i] ?? f.unit?.makes ?? f.part?.makes ?? null;
      const badges: Badge[] = [
        ...(b ? [{ text: `block v${b.version}`, tone: "block" as const }] : []),
        ...(b && b.version < b.newest ? [{ text: `v${b.newest} is out`, tone: "warn" as const }] : []),
        ...(n > 1 ? [{ text: `best of ${n}` }] : []),
        ...(repeat ? [{ text: `each ${ITEM[repeat] ?? repeat}` }] : []),
        ...(f.changed ? [{ text: `${f.changed} changed` }] : []),
        ...(f.unit?.prompt ? [{ text: "prompt" }] : []),
      ];
      const reads = [...new Set([...(graph.check.needs[i] ?? []), ...graph.wires.filter((w) => w.to === i).flatMap((w) => w.data)])].map(word).join(" · ") || "reads nothing";
      return {
        id: keys[i], type: "step", position: pos(keys[i], at.steps[i]), ...base, deletable: true, selected: keys[i] === selected,
        ariaLabel: `Step ${i + 1}: ${f.title}, ${f.doer}${makes ? `, makes ${word(makes)}` : ""}${problems ? `, ${problems} problem${problems === 1 ? "" : "s"}` : ""}`,
        data: { n: i + 1, title: f.title, doer: f.doer, kind: f.kind, hue: hueOf(f.group, groups), reads, makes: makes ? word(makes) : null, badges, problems },
      };
    });
    const e = graph.end;
    const end: EndNodeT[] = e && at.end ? [{
      id: END, type: "end", position: pos(END, at.end), ...base, deletable: false, selectable: false, ariaLabel: "End of the flow",
      data: reel ? { title: flow.book ? "Booked and measured" : "Checked reel", sub: flow.book ? "on the card's channels" : "review only, nothing booked", hue: hueOf(facts[e.from]?.group, groups), kind: "end" }
        : { title: `Hands back ${word(e.data).toLowerCase()}`, sub: "to the template that uses it", hue: hueOf(facts[e.from]?.group, groups), kind: "end" },
    }] : [];
    return [start, ...steps, ...end];
  }, [graph, at, facts, groups, flow, keys, moved, selected, reel]);

  // A wire between two nodes that sit where the layout put them runs the way the layout planned; drag either end away and it is a plain curve.
  // A curve between neighbours needs no name: the step it leaves says what it makes. A wire that runs through a channel is named where it
  // starts along it, once for all the wires that carry the same thing out of the same step.
  const edges: WireEdge[] = useMemo(() => {
    const named = new Set<string>();
    return graph.wires.map((w, i) => {
      const from = w.from === START ? START : keys[w.from];
      const to = w.to === END ? END : keys[w.to];
      const route = moved[from] || moved[to] ? null : at.routes[i];
      const what = w.data.map(word).join(" + ");
      const first = route !== null && !named.has(`${from}:${what}`);
      if (first) named.add(`${from}:${what}`);
      return {
        id: `${from}>${to}:${w.data.join("+")}`, source: from, target: to, sourceHandle: "r", targetHandle: "l", type: "wire" as const, deletable: false, focusable: false, selectable: false,
        ariaLabel: `${what} from ${from === START ? "the start" : facts[w.from as number]?.title} to ${to === END ? "the end" : facts[w.to as number]?.title}`,
        data: { label: first ? what : "", hue: w.from === START ? SAND : hueOf(facts[w.from]?.group, groups), optional: w.optional, route,
          lit: selected && keys.includes(selected) ? from === selected || to === selected : null },
      };
    });
  }, [graph, at, facts, groups, keys, moved, selected]);

  const onNodesChange: OnNodesChange<AnyNode> = useCallback((changes) => {
    const next = changes.applyTo(nodes);
    const p: Pos = {};
    for (const c of changes.getByType("position")) {
      const at = next.find((n) => n.id === c.id)?.position ?? c.position;
      if (at) p[c.id] = at;
    }
    if (Object.keys(p).length) setMoved((m) => ({ ...m, ...p }));
    const picked = changes.getByType("select").filter((c) => c.selected).at(-1); // the keyboard chooses a node this way
    if (picked) onSelect(picked.id);
  }, [nodes, onSelect]);

  // Show the whole flow again when steps come or go; a step dropped at a place stays where it was dropped.
  const shape = keys.join(",");
  useEffect(() => {
    if (dropped.current) { dropped.current = false; return; }
    const t = setTimeout(() => void rf.fitView({ ...FIT, duration: 260 }), 70);
    return () => clearTimeout(t);
  }, [shape, per, rf]);

  const tidy = () => {
    setMoved({});
    setTimeout(() => void rf.fitView({ ...FIT, duration: 260 }), 70);
  };
  const carries = (e: DragEvent) => e.dataTransfer.types.includes(DRAG_TYPE);
  const onDrop = (e: DragEvent) => {
    setOver(false);
    const name = e.dataTransfer.getData(DRAG_TYPE);
    if (!name) return;
    e.preventDefault();
    const point = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
    const key = onDropItem(name);
    if (!key) return;
    dropped.current = true;
    setMoved((m) => ({ ...m, [key]: { x: point.x - NODE / 2, y: point.y } }));
  };

  return (
    <div ref={stage} className={`st-stage${over ? " over" : ""}`} onDragOver={(e) => { if (carries(e)) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; setOver(true); } }}
      onDragLeave={() => setOver(false)} onDrop={onDrop}>
      <Runs.Provider value={runs}>
      <ReactFlow
        className="st-flow"
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        nodeOrigin={ORIGIN}
        onNodesChange={onNodesChange}
        onNodeClick={(_: unknown, n: AnyNode) => onSelect(n.type === "step" ? n.id : null)}
        onPaneClick={() => onSelect(null)}
        onNodesDelete={(gone: AnyNode[]) => gone.forEach((n) => n.type === "step" && onRemove(n.id))}
        nodesConnectable={false}
        nodesDraggable
        elementsSelectable
        deleteKeyCode={["Backspace", "Delete"]}
        fitView
        fitViewOptions={FIT}
        minZoom={0.3}
        maxZoom={1.6}
        zoomOnScroll={false} // the page keeps scrolling when the pointer is over the canvas; zoom with the buttons or a pinch
        preventScrolling={false}
        aria-label="The flow, as a graph of its steps"
        proOptions={{ hideAttribution: true }}
      >
        <Background gap={22} size={1.3} color="rgba(110,168,255,.17)" />
        <Controls showInteractive={false} position="bottom-left" orientation="horizontal" fitViewOptions={FIT} />
        <Panel position="top-left" className="st-tools">
          <button type="button" className="qbtn primary" onClick={onAdd}><Glyph kind="plus" size={14} /> Add a step</button>
          <button type="button" className="qbtn" onClick={tidy} disabled={!Object.keys(moved).length} title="Put every node back in its place"><Glyph kind="tidy" size={14} /> Tidy up</button>
        </Panel>
        {flow.steps.length > 0 && (
          <Panel position="bottom-right" className="st-hint">Wired for you: each step is joined to the step that makes what it reads.</Panel>
        )}
      </ReactFlow>
      </Runs.Provider>
      {empty && <div className="st-empty">{empty}</div>}
      {toast && <div className="st-toasts">{toast}</div>}
      {over && <div className="st-drop" aria-hidden="true">Drop it to add it as the next step</div>}
    </div>
  );
}

// The flow on a canvas: nodes to drag, wires that follow the data, and the library's blocks dropped straight onto it.
export default function FlowCanvas(props: Props) {
  return (
    <ReactFlowProvider>
      <Graph {...props} />
    </ReactFlowProvider>
  );
}
