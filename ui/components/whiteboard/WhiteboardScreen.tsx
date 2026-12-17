"use client";

import Link from "next/link";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent, type PointerEvent as ReactPointerEvent } from "react";
import { useEngine } from "@/lib/engine";
import { compact, spentUsd } from "@/lib/format";
import {
  SOURCE_WORD, TAG, ago, alertsFor, bars, boardFrom, boardHref, boardMode, cellLook, clock, firstRun, fitScale, freshLines, heat, hoursWord, loudest, mood, openFromAttr, openFromHash, openHash,
  promptPath, sameOpen, settle, shownState, tracePath, zoomTo, type AgentState, type BoardId, type BoardMode, type Open, type WbAgent, type WbCardView, type Whiteboard,
} from "@/lib/whiteboard";
import { useRead } from "../queue/pipeline/useRead";
import { Cylinder, Glyph, RoleIcon, Robot } from "./bits";
import { AgentDetail, DayDetail, dayIn } from "./Detail";
import { ActButton, CardActions, CardDetail, ConfirmNow, PartDetail, SourcePanel } from "./Panels";
import { BoardTabs, LaneContext, LaneInputs, LaneOutlet, LanePanelView, LanePauses, LaneStatus, partAt } from "./LaneParts";
import SmallBoard from "./SmallBoard";
import HoverCard from "./HoverCard";
import Wires, { type Wire } from "./Wires";
import "./whiteboard.css";

const BOARD_W = 1500;
const NARROW = "(max-width: 899px)";
const subscribeNarrow = (cb: () => void) => {
  const m = window.matchMedia(NARROW);
  m.addEventListener("change", cb);
  return () => m.removeEventListener("change", cb);
};
const noSubscribe = () => () => {};
const subscribeLocation = (cb: () => void) => {
  window.addEventListener("popstate", cb);
  return () => window.removeEventListener("popstate", cb);
};
const BUBBLE_MS = 6000;
const ENGINE_TOOLS = ["anthropic", "openai", "cartesia", "postiz"]; // what the engine itself calls; a provider seen in spend joins them
const TOOLS_WITH_PANEL = new Set(["anthropic", "openai", "cartesia", "postiz", "elevenlabs"]); // the engine answers a provider panel for these
const FARM_AGENT: Record<string, string> = { clips: "render_clip", pictures: "draw", stitch: "stitch" };

export { partAt };
type PartFn = typeof partAt;
const toolSpend = (wb: Whiteboard, t: string) => {
  const usd = (wb.panels.tokens ?? []).reduce((n, h) => n + (h.by_provider[t] ?? 0), 0);
  return usd > 0 ? `${spentUsd(usd)} in the last 6 hours` : "no spend in the last 6 hours";
};
type View = { kind: "fit" | "width" | "full" } | { kind: "zoom"; scale: number; left: number; top: number; back: "fit" | "width" | "full" };
type Shown = AgentState | "unknown";

export default function WhiteboardScreen() {
  const { app, data, failed, retry, lastOk, onRuns } = useEngine();
  const narrow = useSyncExternalStore(subscribeNarrow, () => window.matchMedia(NARROW).matches, () => false);
  // One whiteboard per lane: the address says which (?board=search). Posting comes with the engine's stream; a lane board is read beside it and
  // read again whenever the stream moves the Posting board (its `at` is in the address, so a move is a new read).
  const board = useSyncExternalStore(subscribeLocation, () => boardFrom(window.location.search), () => "posting" as BoardId);
  const laneRead = useRead<Whiteboard>(board !== "posting" && app ? `/api/engine/whiteboard?app=${encodeURIComponent(app)}&board=${board}&v=${encodeURIComponent(data.whiteboard?.at ?? "")}` : null);
  const lane = board !== "posting" && laneRead.data?.board?.id === board && laneRead.data.app === app ? laneRead.data : undefined;
  const wb = board === "posting" ? data.whiteboard : lane;
  const tabs = (wb ?? data.whiteboard)?.boards;
  // The cards this board draws that wait for the owner. The Queue's own badge counts every lane; an engine without the split falls back to it.
  const turn = wb ? wb.needs_you ?? (board === "posting" && data.queue?.your_turn ? { ...data.queue.your_turn, other_lanes: 0 } : undefined) : undefined;

  // ---- time: the engine's clock, carried forward by the local one -------------------------------------------------
  const [tick, setTick] = useState(() => Date.now());
  const [base, setBase] = useState<{ at: string; local: number } | null>(null);
  if (wb && base?.at !== wb.at) setBase({ at: wb.at, local: tick });
  const now = base ? Date.parse(base.at) + (tick - base.local) : tick;

  // ---- what the board may claim ----------------------------------------------------------------------------------
  const lastOkAge = lastOk === null ? null : (tick - lastOk) / 1000;
  const mode: BoardMode = boardMode({ failed: failed || (board !== "posting" && !!laneRead.error && laneRead.error !== "Not found."), have: !!wb, lastOkAgeS: lastOkAge, workerOn: !!wb?.worker.on, stop: !!wb?.stop });
  const [settled, setSettled] = useState<Record<string, AgentState>>({});
  const pending = useRef<Record<string, { state: AgentState; at: number }>>({});
  const shown = useCallback((a: WbAgent): Shown => shownState(settled[a.id] ?? a.state, mode), [settled, mode]);

  // ---- bubbles and the needs-you ping, checked once a second ----------------------------------------------------
  const [bubbles, setBubbles] = useState<Record<string, { text: string; until: number }>>({});
  const [pingUntil, setPingUntil] = useState(0);
  const latest = useRef<{ wb: Whiteboard | undefined; turn: number }>({ wb: undefined, turn: 0 });
  const seenAlert = useRef<{ turn: number; stuck: Set<string> } | null>(null);
  const seenLog = useRef<Whiteboard["panels"]["signal_log"] | undefined>(undefined);
  const seenTurn = useRef<number | null>(null);
  useEffect(() => {
    latest.current = { wb, turn: turn?.count ?? 0 };
  }, [wb, turn?.count]);
  useEffect(() => {
    const id = setInterval(() => {
      const t = Date.now();
      setTick(t);
      const { wb: w, turn: n } = latest.current;
      if (!w) return;
      setSettled((prev) => settle(prev, w.agents, pending.current, t));
      const log = w.panels.signal_log;
      if (seenLog.current !== log) {
        const fresh = freshLines(seenLog.current, log);
        seenLog.current = log;
        if (fresh.size)
          setBubbles((prev) => {
            const next = { ...prev };
            for (const [agent, text] of fresh) if (!next[agent] || next[agent].until - BUBBLE_MS / 2 < t) next[agent] = { text, until: t + BUBBLE_MS };
            return next;
          });
      }
      setBubbles((prev) => (Object.values(prev).some((b) => b.until < t) ? Object.fromEntries(Object.entries(prev).filter(([, b]) => b.until >= t)) : prev));
      if (seenTurn.current !== null && n > seenTurn.current) setPingUntil(t + 3000);
      seenTurn.current = n;
      // A browser notification only while this tab is in the background, and only after the owner allowed it on a click.
      const msgs = alertsFor(seenAlert.current, n, w.agents);
      seenAlert.current = { turn: n, stuck: new Set(w.agents.filter((a) => a.state === "stuck").map((a) => a.id)) };
      if (msgs.length && document.hidden && "Notification" in window && Notification.permission === "granted") new Notification("Whiteboard", { body: msgs.join(" "), tag: "whiteboard" });
    }, 1000);
    return () => clearInterval(id);
  }, []);
  const ping = pingUntil > tick;

  // The tab title carries what waits for you.
  useEffect(() => {
    const before = document.title;
    const name = board === "posting" ? "Whiteboard" : `Whiteboard · ${wb?.board?.title ?? board}`;
    document.title = turn?.count ? `(${turn.count}) ${name}` : name;
    return () => {
      document.title = before;
    };
  }, [turn?.count, board, wb?.board?.title]);

  // ---- selection: one open part (its panel), one traced card ------------------------------------------------------
  const [hover, setHover] = useState<{ id: string; x: number; y: number } | null>(null);
  const [hoverSrc, setHoverSrc] = useState<{ slug: string; x: number; y: number } | null>(null);
  const [tip, setTip] = useState<{ text: string; x: number; y: number; open: boolean } | null>(null);
  const [open, setOpenState] = useState<Open | null>(null);
  const [trace, setTrace] = useState<string | null>(null);
  const [hoverTrace, setHoverTrace] = useState<string | null>(null);
  // Opening a second part swaps the panel; opening the same one again closes it. The hash keeps it across a reload.
  const setOpen = useCallback((o: Open | null, toggle = false) => {
    setOpenState((cur) => {
      const next = toggle && sameOpen(cur, o) ? null : o;
      const want = openHash(next);
      if (window.location.hash !== want) history.replaceState(null, "", window.location.pathname + window.location.search + want);
      return next;
    });
    setHover(null);
    setHoverSrc(null);
    setTip(null);
  }, []);
  const sel = open?.k === "agent" ? open.id : null;
  const day = open?.k === "day" ? open.day : null;
  const src = open?.k === "source" ? open.slug : null;
  const openDay = useCallback((d: string | null) => setOpen(d ? { k: "day", day: d } : null), [setOpen]);
  useEffect(() => {
    const go = () => setOpenState(openFromHash(window.location.hash));
    const first = setTimeout(go, 0);
    window.addEventListener("hashchange", go);
    return () => {
      clearTimeout(first);
      window.removeEventListener("hashchange", go);
    };
  }, []);
  // A workspace or board switch closes the panels and clears the trace: nothing from the other board stays on screen.
  const [seen, setSeen] = useState({ app, board });
  if (seen.app !== app || seen.board !== board) {
    setSeen({ app, board });
    setOpenState(null);
    setTrace(null);
    setHover(null);
    setTip(null);
    setSettled({});
  }
  const pickBoard = useCallback((id: BoardId) => {
    if (id === boardFrom(window.location.search)) return;
    history.pushState(null, "", boardHref(id));
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, []);

  const agents = useMemo(() => wb?.agents ?? [], [wb]);
  const byId = useMemo(() => Object.fromEntries(agents.map((a) => [a.id, a])), [agents]);
  const names = useMemo(() => Object.fromEntries(agents.map((a) => [a.id, a.name])), [agents]);
  const selAgent = sel ? byId[sel] : undefined;
  const selMission = selAgent ? selAgent.working[0]?.mission_id ?? selAgent.held?.mission_id ?? selAgent.cards[0]?.mission_id ?? selAgent.last?.mission_id ?? null : null;
  const cardId = hoverTrace ?? trace ?? (selAgent ? selMission : null);
  const cardRead = useRead<WbCardView>(cardId && app ? `/api/engine/whiteboard/card/${encodeURIComponent(cardId)}?app=${encodeURIComponent(app)}` : null);
  useEffect(() => onRuns(cardRead.reload), [onRuns, cardRead.reload]);
  const card = cardRead.data && cardRead.data.mission_id === cardId ? cardRead.data : null;
  const tracing = hoverTrace ?? trace;
  const traced = useMemo(() => tracePath(agents, tracing, card), [agents, tracing, card]);
  const traceTitle = tracing ? card?.title ?? agents.flatMap((a) => [...a.working, ...a.cards]).find((c) => c.mission_id === tracing)?.title ?? "this card" : null;

  // ---- fit, zoom, scroll ----------------------------------------------------------------------------------------
  const have = !!wb;
  const viewRef = useRef<HTMLDivElement>(null);
  const boardRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 1200, h: 700, board: 2600 });
  const [view, setView] = useState<View>({ kind: "fit" });
  const [viewBoard, setViewBoard] = useState(board);
  if (viewBoard !== board) {
    setViewBoard(board); // another board opens whole, not zoomed into where the last one was
    setView({ kind: "fit" });
  }
  useLayoutEffect(() => {
    const v = viewRef.current, b = boardRef.current;
    if (!v || !b) return;
    const measure = () => setSize({ w: v.clientWidth, h: v.clientHeight, board: b.offsetHeight });
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(v);
    ro.observe(b);
    return () => ro.disconnect();
  }, [have]);
  const scale = view.kind === "zoom" ? view.scale : view.kind === "full" ? 1 : fitScale(BOARD_W, size.board, size.w, view.kind === "fit" ? size.h : null);
  useEffect(() => {
    const v = viewRef.current;
    if (v && view.kind === "zoom") v.scrollTo({ left: view.left, top: view.top });
  }, [view]);
  const zoomInto = (el: HTMLElement) => {
    const b = boardRef.current;
    if (!b) return;
    let x = 0, y = 0;
    for (let n: HTMLElement | null = el; n && n !== b; n = n.offsetParent as HTMLElement | null) {
      x += n.offsetLeft;
      y += n.offsetTop;
    }
    const z = zoomTo({ x, y, w: el.offsetWidth, h: el.offsetHeight }, size.w, size.h);
    setView({ kind: "zoom", ...z, back: view.kind === "zoom" ? view.back : view.kind });
  };
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || open) return;
      if (view.kind === "zoom") setView({ kind: view.back });
      else if (trace) setTrace(null);
    };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [view, open, trace]);

  // ---- pointer and keyboard on the board ------------------------------------------------------------------------
  const agentAt = (t: EventTarget | null) => (t instanceof HTMLElement ? t.closest<HTMLElement>("[data-agent]") : null);
  const closest = (t: EventTarget | null, sel: string) => (t instanceof HTMLElement ? t.closest<HTMLElement>(sel) : null);
  // Every part says what it is on hover: agents and sources with their own cards, everything else with its data-tip words.
  const onMove = (e: ReactPointerEvent) => {
    if (e.pointerType !== "mouse") return;
    const el = agentAt(e.target);
    setHover(el ? { id: el.dataset.agent!, x: e.clientX, y: e.clientY } : null);
    const s = closest(e.target, "[data-source]");
    setHoverSrc(s && !el ? { slug: s.dataset.source!, x: e.clientX, y: e.clientY } : null);
    const t = !el && !s ? closest(e.target, "[data-tip]") : null;
    setTip(t ? { text: t.dataset.tip!, x: e.clientX, y: e.clientY, open: !!t.closest("[data-open]") } : null);
  };
  // A click opens the part's panel. A click on a panel's title zooms to the panel; Esc goes back.
  const onClick = (e: ReactMouseEvent) => {
    if (closest(e.target, "a,input,label")) return;
    const z = closest(e.target, "[data-zoom]");
    if (z && closest(e.target, ".lab") && !closest(e.target, "[data-open],button")) {
      zoomInto(z);
      return;
    }
    const el = agentAt(e.target);
    const o = el ? ({ k: "agent", id: el.dataset.agent! } as Open) : openFromAttr(closest(e.target, "[data-open]")?.dataset.open);
    if (o) {
      e.stopPropagation();
      setOpen(o, true);
      return;
    }
    const s = closest(e.target, "[data-source]");
    if (s) setOpen({ k: "source", slug: s.dataset.source! }, true);
  };
  const onKey = (e: ReactKeyboardEvent) => {
    const part = closest(e.target, "[data-open]");
    if (part && !agentAt(e.target) && (e.key === "Enter" || e.key === " ") && !(e.target instanceof HTMLButtonElement)) {
      e.preventDefault();
      const o = openFromAttr(part.dataset.open);
      if (o) setOpen(o, true);
      return;
    }
    const el = agentAt(e.target);
    if (!el) return;
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      setOpen({ k: "agent", id: el.dataset.agent! }, true);
      return;
    }
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const rows = [...(boardRef.current?.querySelectorAll<HTMLElement>(".ag[data-agent]") ?? [])];
    rows[(rows.indexOf(el) + step + rows.length) % rows.length]?.focus();
  };

  if (!wb) {
    const missing = board !== "posting" && laneRead.error === "Not found.";
    return (
      <div className="wbx" data-board={board}>
        <Top mode={mode} wb={undefined} working={0} turn={turn?.count ?? 0} ping={false} traceTitle={null} onUntrace={() => {}} view={view} setView={setView} lastOk={lastOk} tick={tick} />
        <BoardTabs tabs={tabs} board={board} onPick={pickBoard} />
        <div className="wb-view wb-empty">
          {missing ? <>This workspace has no {board === "store" ? "App Store" : board === "cpp" ? "CPP" : "Search"} board: that lane is not set up for it. <button onClick={() => pickBoard("posting")}>Open the Posting board</button></>
            : mode === "down" && (failed || laneRead.error) ? <>The engine is not answering. <button onClick={() => { retry(); laneRead.reload(); }}>Try again</button></> : "Reading the board…"}
        </div>
      </div>
    );
  }

  const working = agents.filter((a) => shown(a) === "working").length;
  const small = scale < 0.5;
  const fresh = firstRun(wb);
  const missingKeys = (wb.sources ?? []).filter((s) => s.state === "missing" && s.words?.startsWith("Missing key"));
  const stop = wb.stop;
  const roboMood = (a: WbAgent) => mood(shown(a), stop);
  const cls = (a: WbAgent) => `${shown(a)}${traced.has(a.id) ? " traced" : ""}`;
  const stageState = (ids: string[]): Shown => {
    const s = ids.map((id) => byId[id]).filter(Boolean).map(shown);
    return s.includes("unknown") ? "unknown" : loudest(s as AgentState[]);
  };
  const stageOf: Record<string, Shown> = Object.fromEntries(wb.stages.map((s) => [s.id, stageState(s.agents)]));
  const stageLit = (id: string) => !!tracing && wb.stages.find((s) => s.id === id)!.agents.some((a) => traced.has(a));
  const P = wb.panels;
  const leftIds = lane ? ["l1", ...(lane.rails?.left ?? []).map((_, i) => `l${i + 2}`), `l${(lane.rails?.left.length ?? 0) + 2}`] : ["l1", "l2", "l3", "l4", "l5", "l6", "l7"];
  const rightIds = lane ? [...(lane.rails?.right ?? []).map((_, i) => `r${i + 1}`), `r${(lane.rails?.right.length ?? 0) + 1}`] : ["r1", "r2", "r3", "r4", "r5", "r6", "r7"];
  const wires = buildWires(wb, stageOf, stageLit, !!tracing, leftIds, rightIds);
  // The three panels every board shares: its own signal log, its own edit log, and the worker's lanes.
  const signalLog = (wid: string) => (
    <Panel wid={wid} dark title="Signal log" live={mode === "live"} data={P.signal_log} retry={retry} empty={lane ? "Lines appear when this lane's steps run." : "Lines appear as the agents work."}>
      {(log) => <div className="term">{log.map((l, i) => (
        <div key={`${l.at}${i}`} {...partAt(l.mission_id ? { k: "card", id: l.mission_id } : l.agent ? { k: "agent", id: l.agent } : null, `${l.agent ? names[l.agent] : l.step ?? "engine"} · ${ago(l.at, now)} · ${l.text ?? ""}`)}>
          <span className="k">{l.kind}</span> {l.text}
        </div>
      ))}</div>}
    </Panel>
  );
  const editLog = (wid: string) => (
    <Panel wid={wid} dark title="Edit log" data={P.edit_log} retry={retry} empty={lane ? "Step changes of this lane show here." : "Step changes show here."}>
      {(log) => <div className="term">{log.map((l, i) => (
        <div key={i} className={l.status === "failed" ? "bad" : ""} {...partAt(l.mission_id ? { k: "card", id: l.mission_id } : l.agent ? { k: "agent", id: l.agent } : null, `${l.step} · ${l.status} · ${ago(l.at, now)}`)}>
          {l.agent ? names[l.agent] ?? l.step : l.step} · {l.status} · {ago(l.at, now)}
        </div>
      ))}</div>}
    </Panel>
  );
  const workerLanes = (wid: string) => (
    <Panel wid={wid} title="Worker lanes" data={P.lanes} retry={retry} empty="">
      {(l) => (
        <div className="srv">
          <Lane name="short" n={l.short} on={l.worker_on} part={partAt} />
          <Lane name="long" n={l.long} on={l.worker_on} part={partAt} />
          <div className="r" {...partAt({ k: "part", kind: "engine", key: null }, l.tick_on ? "The timer ticks on time: schedules run" : "The timer is late: scheduled reads and posts wait")}><span>tick</span><div className="leds"><i className={l.tick_on ? "on" : "bad"} /></div><b>{l.tick_on ? "on time" : "late"}</b></div>
          <div className="cap">{l.worker_on ? `worker beat ${l.heartbeat_s ?? "?"}s ago` : "worker off"}</div>
        </div>
      )}
    </Panel>
  );
  // A stage's loudest agent: what its header and tag open.
  const loudestAgent = (ids: string[]) => {
    const st = stageState(ids);
    return ids.find((id) => byId[id] && shown(byId[id]) === st) ?? ids[0] ?? null;
  };
  const stageTip = (ids: string[], st: Shown) => {
    const id = loudestAgent(ids);
    const a = id ? byId[id] : undefined;
    if (!a || st === "unknown") return "Unknown: the engine is not answering";
    return `${TAG[st as AgentState]}: ${a.name}${a.held?.why ? ` · ${a.held.why}` : a.working[0] ? ` · ${a.working[0].title}` : ""}`;
  };

  return (
    <div className={`wbx${view.kind === "zoom" ? " zoomed" : ""}${narrow ? " narrow" : ""}`} data-board={board}>
      <Top mode={mode} wb={wb} working={working} turn={turn?.count ?? 0} ping={ping} traceTitle={traceTitle} onUntrace={() => setTrace(null)} view={view} setView={setView} lastOk={lastOk} tick={tick} />
      <BoardTabs tabs={tabs} board={board} onPick={pickBoard} />
      {fresh && (
        <div className="first-run" role="region" aria-label="Getting started">
          <b>Nothing has run in this workspace yet.</b> Four things get the loop going:
          <ol>
            <li className={missingKeys.length ? "" : "ok"}>{missingKeys.length ? <button onClick={() => setOpen({ k: "source", slug: missingKeys[0].slug })}>Add {missingKeys.length} missing source key{missingKeys.length === 1 ? "" : "s"}</button> : "Every source has its key"}</li>
            <li className={wb.channels?.length ? "ok" : ""}>{wb.channels?.length ? `${wb.channels.length} channels set` : "Set the channels to post to in this app's settings"}</li>
            <li><button onClick={() => setOpen({ k: "part", kind: "provider", key: "anthropic" })}>Check the AI key and budget</button></li>
            <li><Link href="/queue">Make the first card in the Queue →</Link></li>
          </ol>
        </div>
      )}
      {narrow && <SmallBoard wb={wb} mode={mode} turn={turn} shown={shown} onOpen={(o) => setOpen(o)} />}
      <div className="wb-view" ref={viewRef} onPointerLeave={() => { setHover(null); setHoverSrc(null); }}>
        <div className="wb-sizer" style={{ width: BOARD_W * scale, height: size.board * scale }}>
          <div ref={boardRef} className={`board mode-${mode}${tracing ? " tracing" : ""}${small ? " small" : ""}`} style={{ transform: `scale(${scale})` }}
            onPointerMove={onMove} onClick={onClick} onKeyDown={onKey}>
            <Wires board={boardRef} wires={wires} version={`${wb.at}|${size.w}|${traced.size}`} />
            <div className="cols">
              {/* ---------------- left rail ---------------- */}
              {lane ? (
                <div className="rail">
                  {signalLog("l1")}
                  {(lane.rails?.left ?? []).map((p, i) => <LanePanelView key={p.id} wid={`l${i + 2}`} p={p} now={now} />)}
                  {editLog(`l${(lane.rails?.left.length ?? 0) + 2}`)}
                </div>
              ) : (
              <div className="rail">
                {signalLog("l1")}
                <Panel wid="l2" title="market.db" data={P.market} retry={retry} empty="Fills after the first market read.">
                  {(m) => (
                    <div className="dbrow" {...partAt({ k: "part", kind: "market", key: null }, `${m.items} reference videos stored, ${m.decoded} decoded`)}>
                      <Cylinder fill={m.items ? m.decoded / m.items : 0} color="#8b7cf6" />
                      <div className="kvs"><div><b>{compact(m.items)}</b><span>items</span></div><div><b>{compact(m.decoded)}</b><span>decoded</span></div></div>
                    </div>
                  )}
                </Panel>
                <Panel wid="l3" title="Spend / hour · 24 h" data={P.tokens} retry={retry} empty="">
                  {(t) => <Bars values={t.map((h) => h.usd)} labels={t.map((h) => h.hour.slice(11) + "h")} color="#3fae6e" none={t.every((h) => !h.usd) ? `Nothing spent in the last ${t.length} hours.` : null}
                    total={`${spentUsd(t.reduce((n, h) => n + h.usd, 0))} in ${t.length} h · peak ${spentUsd(Math.max(0, ...t.map((h) => h.usd)))}/h`}
                    title={(i) => `${t[i].hour.slice(11)}:00 UTC · ${spentUsd(t[i].usd)}${Object.keys(t[i].by_provider).length ? ` · ${Object.entries(t[i].by_provider).map(([p, v]) => `${p} ${spentUsd(v)}`).join(", ")}` : ""}`}
                    open={(i) => ({ k: "part", kind: "spend", key: t[i].hour })} />}
                </Panel>
                <Panel wid="l4" title="parts.db" data={P.parts} retry={retry} empty="Parts appear once a reel is cut.">
                  {(p) => (
                    <div className="dbrow" {...partAt({ k: "part", kind: "parts", key: null }, `${p.parts} parts stored: ${Object.entries(p.by_kind).map(([k, n]) => `${n} ${k}`).join(", ") || "none yet"}`)}>
                      <Cylinder fill={Math.min(1, p.parts / 200)} color="#c97a52" />
                      <div className="kvs">{Object.entries(p.by_kind).slice(0, 3).map(([k, n]) => <div key={k}><b>{n}</b><span>{k}</span></div>)}{!p.parts && <div className="none">No parts yet.</div>}</div>
                    </div>
                  )}
                </Panel>
                <Panel wid="l5" title="Posting calendar" data={P.calendar} retry={retry} empty="">
                  {(c) => (
                    <>
                      <div className="cal" role="grid" aria-label={`Posts by day, ${c.timezone}`}>
                        {c.days.map((d) => {
                          const look = cellLook(d);
                          const future = d.day > c.today;
                          return (
                            <button key={d.day} data-day={d.day} disabled={look === "none"} aria-pressed={day === d.day}
                              className={`c ${look}${d.day === c.today ? " today" : ""}${future ? " future" : ""}${day === d.day ? " on" : ""}`}
                              data-tip={`${dayIn(d.day)}: ${look === "none" ? "No posts" : `${d.posts} post${d.posts === 1 ? "" : "s"}${d.unconfirmed ? `, ${d.unconfirmed} not confirmed` : ""}${d.failed ? `, ${d.failed} failed` : ""}${d.scheduled ? `, ${d.scheduled} booked` : ""}`}`}
                              onClick={(e) => {
                                e.stopPropagation();
                                openDay(day === d.day ? null : d.day);
                              }}>
                              {d.posts > 1 && <span>{d.posts}</span>}
                            </button>
                          );
                        })}
                      </div>
                      <div className="cap">{c.timezone.split("/").pop()?.replace("_", " ")} time · outline = booked</div>
                    </>
                  )}
                </Panel>
                <Panel wid="l6" title={`Views · ${P.views?.length ?? 14} days`} data={P.views} retry={retry} empty="">
                  {(v) => <Bars values={v.map((d) => d.views ?? 0)} labels={v.map((d) => d.day.slice(8))} color="#3f9a8f" gaps={v.map((d) => d.views === null)} none={v.every((d) => !d.posts) ? `No posts went out in ${v.length} days.` : null}
                    total={viewsLine(v)}
                    title={(i) => `${dayIn(v[i].day)}: ${v[i].views === null ? (v[i].posts ? `${v[i].posts} posts, waiting for numbers` : "No posts") : `${compact(v[i].views!)} views from ${v[i].measured} of ${v[i].posts} posts`}`}
                    open={(i) => (v[i].posts ? { k: "day", day: v[i].day } : null)} />}
                </Panel>
                {editLog("l7")}
              </div>
              )}

              {/* ---------------- centre ---------------- */}
              <div className="mid" data-wid="mid">
                <section className="p" data-wid="sig" data-zoom>
                  <div className="lab">{lane ? "Inputs" : "Live signals"}<Live on={mode === "live"} text={lane ? "this lane" : "every source"} /></div>
                  {lane ? <LaneInputs inputs={lane.inputs ?? null} /> : wb.sources === null ? <Failed retry={retry} /> : wb.sources.length === 0 ? <div className="none">No sources set up.</div> : (
                    <div className="sig">
                      {wb.sources.map((s) => (
                        <button key={s.slug} className={`s ${s.state}${src === s.slug ? " on" : ""}`} data-source={s.slug} aria-label={`${s.slug}: ${SOURCE_WORD[s.state] ?? s.state}`}>
                          <Glyph id={s.slug} title="" />
                          <span>{s.state === "missing" ? (s.words?.startsWith("Missing key") ? "key" : "empty") : s.state === "idle" ? "off" : s.state === "stale" ? "stale" : hoursWord(s.age_hours)}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </section>

                <section className="p pool-p" data-wid="pool" data-zoom>
                  <div className="pool-h">
                    <div className="big"><b>{agents.length}</b> agents · {mode === "live" ? `${working} working` : modeWord(mode)}</div>
                    <span className="lab"><Live on={mode === "live"} text={mode === "live" ? "live" : "not live"} /></span>
                  </div>
                  <div className="pool">
                    {agents.map((a, i) => (
                      <div key={a.id} className={`slot ${cls(a)}`} data-agent={a.id} tabIndex={-1} aria-label={`${a.name}: ${shown(a)}`}>
                        <span className="no">{String(i + 1).padStart(2, "0")}</span><span className="d" />
                        <Robot mood={roboMood(a)} />
                        {bubbles[a.id] && <span className="bub">{bubbles[a.id].text}</span>}
                      </div>
                    ))}
                  </div>
                </section>

                <div className="hub" data-wid="hub" {...partAt({ k: "part", kind: "engine", key: null }, `${wb.running_cards} card${wb.running_cards === 1 ? "" : "s"} open · ${working} agent${working === 1 ? "" : "s"} working`)}><Robot mood={mode === "live" ? (working ? "on" : "ready") : stop ? "paused" : "sleep"} /></div>

                <div className="roles" data-wid="roles">
                  {wb.roles.map((r) => {
                    const st = stageState(r.agents);
                    return (
                      <div key={r.id} className={`role ${st}`} data-agent={r.agents[0]} tabIndex={-1} title={r.agents.map((id) => names[id]).join(", ")}>
                        <Robot mood={mood(st, stop)} />{r.name}
                      </div>
                    );
                  })}
                </div>

                <div className="ctx">
                  {lane ? <LaneContext context={lane.context ?? null} /> : (<>
                  <section className="p" data-wid="ctx-ws" data-zoom>
                    <div className="lab">Workspace · {wb.app}</div>
                    <div className="icons">{(wb.sources ?? []).filter((s) => s.state !== "missing").slice(0, 8).map((s) => <span key={s.slug} data-source={s.slug} tabIndex={0}><Glyph id={s.slug} small /></span>)}</div>
                    <div className="cap">{(wb.sources ?? []).filter((s) => s.state === "live").length} of {(wb.sources ?? []).length} sources fresh</div>
                  </section>
                  <section className="p" data-wid="ctx-ch" data-zoom>
                    <div className="lab">Channels</div>
                    {wb.channels === null ? <Failed retry={retry} /> : (
                      <>
                        <div className="icons">{wb.channels.map((c) => <span key={c.id} {...partAt({ k: "part", kind: "channel", key: c.id }, `${c.id} · posts via ${c.route ?? "postiz"}`)}><Glyph id={c.id} small /></span>)}</div>
                        <div className="cap">{wb.channels.length ? `via ${[...new Set(wb.channels.map((c) => c.route ?? "postiz"))].join(", ")}` : "No channels set"}</div>
                      </>
                    )}
                  </section>
                  <Prompts app={app} part={partAt} />
                  </>)}
                </div>

                <section className="engine" data-wid="engine" data-zoom>
                  <h2>{wb.board?.engine ?? "Posting Engine"}</h2>
                  <div className="icons">{(lane ? lane.tools ?? [] : tools(wb)).map((t) => <span key={t} {...partAt(TOOLS_WITH_PANEL.has(t) ? { k: "part", kind: "provider", key: t } : null, lane ? t : `${t} · ${toolSpend(wb, t)}`)}><Glyph id={t} /></span>)}</div>
                  <div className={`run ${mode === "live" ? "" : "stop"}`} {...partAt({ k: "part", kind: "engine", key: null }, "The worker, the stop switch and the open cards")}>{lane && mode === "live" ? lane.engine_line : engineLine(mode, wb.running_cards, working)}</div>
                  {lane && (lane.actions?.length || lane.link) ? (
                    <div className="eng-acts">
                      {lane.actions?.map((a) => <ActButton key={a.op} action={a} mode={mode} />)}
                      {lane.link && <Link className="lnk" href={lane.link.href}>{lane.link.label} →</Link>}
                    </div>
                  ) : null}
                </section>

                <div className="stages">
                  {wb.stages.map((s) => {
                    const st = stageOf[s.id];
                    const counts = s.agents.reduce((n, id) => n + (byId[id]?.working.length ?? 0), 0);
                    return (
                      <section key={s.id} className={`st ${st}`} data-wid={`st-${s.id}`} data-zoom>
                        <div className="perch"><Robot mood={mood(st, stop)} /></div>
                        <span className={`tag ${st}`} {...partAt(loudestAgent(s.agents) ? { k: "agent", id: loudestAgent(s.agents)! } : null, stageTip(s.agents, st))}>{st === "unknown" ? "—" : TAG[st]}</span>
                        <div className="st-h" {...partAt(loudestAgent(s.agents) ? { k: "agent", id: loudestAgent(s.agents)! } : null, stageTip(s.agents, st))}><h3><span className="n">{String(s.n).padStart(2, "0")} / 06</span>{s.title}</h3><span>{s.agents.length} agents{counts ? ` · ${counts} running` : ""}</span></div>
                        {s.agents.map((id) => {
                          const a = byId[id];
                          if (!a) return null;
                          const w = a.working[0];
                          return (
                            <div key={id} className={`ag ${cls(a)}`} data-agent={id} tabIndex={0} role="button" aria-label={`${a.name}: ${shown(a)}`}>
                              <RoleIcon role={a.role} />
                              <span className="nm">{a.name}<small>{rowNote(a, shown(a), now)}</small></span>
                              {(a.queued > 0 || a.working.length > 1) && <span className="q">{a.working.length > 1 ? `×${a.working.length}` : `+${a.queued}`}</span>}
                              <span className="bar"><i /></span>
                              {w && bubbles[id] && <span className="bub">{bubbles[id].text}</span>}
                            </div>
                          );
                        })}
                      </section>
                    );
                  })}
                </div>

                <div className="outs">
                  <section className={`p appr-p${ping ? " ping" : ""}`} data-wid="appr" data-zoom>
                    <div className="lab">Approval · you tap once{turn?.count ? <small className="amb"><i />{turn.count} waiting</small> : null}</div>
                    <div className="appr">
                      {!turn ? <div className="none">Reading what waits for you…</div> : turn.count === 0 ? <div className="none">Nothing waits for you.</div> : (
                        <>
                          {turn.items.slice(0, 3).map((it) => (
                            <button key={it.id} className="ap" data-trace {...partAt({ k: "card", id: it.id }, `${it.verb}: ${it.why ?? it.title}${it.days_waiting ? ` · waiting ${it.days_waiting} d` : ""}`)}
                              onMouseEnter={() => setHoverTrace(it.id)} onMouseLeave={() => setHoverTrace(null)}>
                              <span>{it.title}<small>{it.need ?? it.verb}{it.days_waiting ? ` · ${it.days_waiting} d` : ""}</small></span>
                            </button>
                          ))}
                          {turn.count > 3 && <Link className="all" href="/queue">All {turn.count} in the Queue →</Link>}
                        </>
                      )}
                      {turn && turn.other_lanes > 0 && <Link className="all" href="/queue">{turn.other_lanes} more wait in other lanes →</Link>}
                    </div>
                  </section>
                  {lane ? <LaneOutlet outlet={lane.outlet ?? null} /> : (
                  <section className="p" data-wid="post" data-zoom>
                    <div className="lab">Auto-post · all handles</div>
                    {wb.channels === null ? <Failed retry={retry} /> : wb.channels.length === 0 ? <div className="none">No channels set up.</div> : (
                      <>
                        <div className="handles">{wb.channels.map((c) => <div key={c.id} className="h" {...partAt({ k: "part", kind: "channel", key: c.id }, `${c.id} · posts via ${c.route ?? "postiz"} · click for its last posts and next slots`)}><Glyph id={c.id} /><span>{c.id}</span><span className="ln" /></div>)}</div>
                        <div className="live" {...partAt({ k: "part", kind: "reels", key: null }, "Every post the platforms confirmed (one reel posts once per channel), and how many have numbers")}><i />{wb.today ? `${wb.today.posts_out} posts · ${wb.today.posts_measured} measured` : "Counts unavailable"}</div>
                      </>
                    )}
                  </section>
                  )}
                </div>

                <div className="closing">
                  {lane ? <><LaneStatus status={lane.status ?? null} /><LanePauses pauses={lane.pauses ?? null} /></> : (<>
                  <section className="p dark shell" data-wid="shell" data-zoom>
                    <div className="dots"><i style={{ background: "#ff5f57" }} /><i style={{ background: "#febc2e" }} /><i style={{ background: "#28c840" }} /></div>
                    <div className="cmd">$ cc status --today</div>
                    {wb.today ? (
                      <>
                        <div className="kv" {...partAt({ k: "agent", id: "write_script" }, `Scripts written in the last ${wb.window_h} h`)}><span>scripts written</span><b>{wb.today.scripts_written}</b></div>
                        <div className="kv" {...partAt({ k: "agent", id: "draw" }, `Pictures drawn in the last ${wb.window_h} h`)}><span>pictures drawn</span><b>{wb.today.pictures_drawn}</b></div>
                        <div className="kv" {...partAt({ k: "agent", id: "check_reel" }, `Reels checked in the last ${wb.window_h} h`)}><span>reels checked</span><b>{wb.today.reels_checked}</b></div>
                        <div className="kv" {...partAt({ k: "part", kind: "reels", key: null }, "All time: posts the platforms confirmed, and how many have numbers")}><span>posts out · measured</span><b>{wb.today.posts_out} · {wb.today.posts_measured}</b></div>
                        <div className="kv" {...partAt({ k: "part", kind: "spend", key: null }, "This month's AI spend against the monthly caps")}><span>spent this month</span><b>{spentUsd(wb.today.spent_month_usd)} of {spentUsd(wb.today.cap_month_usd)}</b></div>
                      </>
                    ) : <Failed retry={retry} />}
                  </section>
                  <section className="p" data-wid="pause" data-zoom>
                    <div className="lab">What pauses the loop</div>
                    <div className="pause">
                      <div className={turn?.count ? "on" : ""} {...partAt(turn?.items[0] ? { k: "card", id: turn.items[0].id } : null, turn?.count ? `True now: ${turn.count} card${turn.count === 1 ? "" : "s"} wait for your yes` : "Not now: nothing waits for you")}><i />You decline or haven&apos;t said yes<small>{turn?.count ?? 0} waiting</small></div>
                      <div className={byId.check_reel?.paused ? "on" : ""} {...partAt({ k: "agent", id: "check_reel" }, byId.check_reel?.paused ? `True now: ${byId.check_reel.held?.why ?? "the checker holds a reel"}` : "Not now: the checker holds nothing")}><i />The checker holds a claim<small>{byId.check_reel?.paused ?? 0} held</small></div>
                      <div className={agents.some((a) => a.held?.kind === "cap") ? "on" : ""} {...partAt({ k: "part", kind: "spend", key: null }, agents.some((a) => a.held?.kind === "cap") ? "True now: a cap holds a step. Raise it from the provider's panel" : "Not now: no cap holds a step")}><i />A spend or posting cap<small>{agents.reduce((n, a) => n + (a.held?.kind === "cap" ? a.held_n : 0), 0)} held</small></div>
                      <div className={stop ? "on" : ""} {...partAt({ k: "part", kind: "engine", key: null }, stop ? "True now: the stop switch is on. Nothing new starts" : "Not now: the stop switch is off")}><i />The stop switch<small>{stop ? "on" : "off"}</small></div>
                    </div>
                  </section>
                  </>)}
                </div>
              </div>

              {/* ---------------- right rail ---------------- */}
              {lane ? (
                <div className="rail">
                  {(lane.rails?.right ?? []).map((p, i) => <LanePanelView key={p.id} wid={`r${i + 1}`} p={p} now={now} />)}
                  {workerLanes(`r${(lane.rails?.right.length ?? 0) + 1}`)}
                </div>
              ) : (
              <div className="rail">
                <Panel wid="r1" title="Pattern heat" data={P.market} retry={retry} empty="">
                  {(m) => <Heat cells={m.heat.map((h) => ({ k: h.day, v: h.decoded }))} tone="vio" none={m.heat.every((h) => !h.decoded) ? "No decodes in 5 weeks." : null} word="reference videos decoded"
                    open={(c) => (c.v ? { k: "part", kind: "decoded", key: c.k } : null)} />}
                </Panel>
                {workerLanes("r2")}
                <Panel wid="r3" title="Render farm" data={P.render_farm} retry={retry} empty="">
                  {(f) => (
                    <div className="srv">
                      {Object.entries(f).map(([k, v]) => (
                        <div key={k} className="r" {...partAt({ k: "agent", id: FARM_AGENT[k] ?? "render_clip" }, `${k}: ${v.running} running, ${v.queued} waiting, ${v.done_24h} done today`)}><span>{k}</span><div className={`meter${v.running && mode === "live" ? " anim" : ""}`}><i /></div><b>{v.running}▸ {v.queued}⧗ {v.done_24h}✓</b></div>
                      ))}
                    </div>
                  )}
                </Panel>
                <Panel wid="r4" title="Render queue" data={P.render_queue} retry={retry} empty="No reels in the making.">
                  {(q) => (
                    <div className="rq">
                      {q.map((r) => (
                        <div key={r.asset_id} className={`r${tracing && tracing === r.mission_id ? " on" : ""}`} data-trace
                          {...partAt(r.mission_id ? { k: "card", id: r.mission_id } : null, `${r.title} · ${r.stage} · ${Math.round(r.progress * 100)}%`)}
                          onMouseEnter={() => r.mission_id && setHoverTrace(r.mission_id)} onMouseLeave={() => setHoverTrace(null)}>
                          <span className="av"><Robot mood={r.stage === "booked" ? "ready" : "on"} /></span>
                          <span className="t" title={r.title}>{r.title}<em>{r.stage}</em><small><i style={{ width: `${Math.round(r.progress * 100)}%` }} /></small></span>
                        </div>
                      ))}
                    </div>
                  )}
                </Panel>
                <Panel wid="r5" title="Memory" data={P.memory} retry={retry} empty="">
                  {(m) => <div className="kvs row" {...partAt({ k: "part", kind: "memory", key: null }, `${m.lessons} lessons, ${m.rules} rules in force, ${m.patterns} patterns`)}><div><b>{m.lessons}</b><span>lessons</span></div><div><b>{m.rules}</b><span>rules</span></div><div><b>{m.patterns}</b><span>patterns</span></div></div>}
                </Panel>
                <Panel wid="r6" title="reels.db" data={P.reels} retry={retry} empty="">
                  {(r) => (
                    <div className="dbrow" {...partAt({ k: "part", kind: "reels", key: null }, reelsLine(r))}>
                      <Cylinder fill={r.reels ? Math.min(1, r.posted / r.reels) : 0} color="#5b5bf0" />
                      <div className="kvs"><div><b>{r.reels}</b><span>reels made</span></div><div><b>{r.posted}</b><span>reels out</span></div>
                        <div><b>{r.posts ?? r.posted}</b><span>posts · {(r.posts ?? r.posted) ? Math.round((r.measured / (r.posts ?? r.posted)) * 100) : 0}% measured</span></div></div>
                    </div>
                  )}
                </Panel>
                <Panel wid="r7" title={`Installs · ${P.installs?.length ?? 14} days`} data={P.installs} retry={retry} empty="">
                  {(v) => <Bars values={v.map((d) => d.installs)} labels={v.map((d) => d.day.slice(8))} color="#c9607a" none={v.every((d) => !d.installs) ? `No installs read in ${v.length} days.` : null}
                    title={(i) => installTip(v[i])} total={installsLine(v)}
                    open={(i) => ({ k: "part", kind: "installs", key: v[i].day })} />}
                </Panel>
              </div>
              )}
            </div>

            {/* ---------------- the office: one desk per agent ---------------- */}
            <div className="office" data-wid="office">
              {stop && <span className="paused-sign">PAUSED · stop switch on</span>}
              {[agents.slice(0, Math.ceil(agents.length / 2)), agents.slice(Math.ceil(agents.length / 2))].map((row, i) => (
                <div key={i} className="shelf">
                  {row.map((a) => (
                    <div key={a.id} className={`desk ${cls(a)}`} data-agent={a.id} tabIndex={-1}>
                      <Robot mood={roboMood(a)} />
                      <span className="mon"><i /><i /><i /></span>
                      <span className="dn">{a.name}</span>
                      {bubbles[a.id] && <span className="bub">{bubbles[a.id].text}</span>}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
      {hover && byId[hover.id] && !sel && <HoverCard agent={byId[hover.id]} shown={shown(byId[hover.id])} stop={stop} now={now} at={hover} />}
      {tip && !open && (
        <div className="tip mini" style={{ left: Math.min(tip.x + 16, window.innerWidth - 300), top: tip.y + 16 }} role="tooltip">
          <div className="tc">{tip.text}</div>
          {tip.open && <div className="tgo">Click to open</div>}
        </div>
      )}
      {selAgent && (
        <AgentDetail agent={selAgent} shown={shown(selAgent)} names={names} stop={stop} now={now} card={card} missionId={cardId}
          cardGone={!!cardId && !!cardRead.error && !card} onTrace={(id) => setTrace(id)} onClose={() => setOpen(null)}
          actions={selMission ? <CardActions id={selMission} mode={mode} /> : null} />
      )}
      {open?.k === "card" && <CardDetail id={open.id} names={names} mode={mode} now={now} onTrace={(id) => setTrace(id)} onOpen={(o) => setOpen(o)} onClose={() => setOpen(null)} />}
      {open?.k === "part" && <PartDetail kind={open.kind} partKey={open.key} mode={mode} onOpen={(o) => setOpen(o)} onClose={() => setOpen(null)} />}
      {hoverSrc && !src && (() => {
        const s = wb.sources?.find((x) => x.slug === hoverSrc.slug);
        return s ? (
          <div className="tip src-tip" style={{ left: Math.min(hoverSrc.x + 16, window.innerWidth - 300), top: hoverSrc.y + 16 }} role="tooltip">
            <div className="th"><Glyph id={s.slug} /><div><div className="tn">{s.slug}</div><div className="tr">live signal</div></div><span className={`ts src-${s.state}`}>{SOURCE_WORD[s.state] ?? s.state}</span></div>
            <div className="tc">{s.words ?? ""}</div>
            <div className="tgo">Click to see what it needs</div>
          </div>
        ) : null;
      })()}
      {src && <SourcePanel slug={src} now={now} mode={mode} onClose={() => setOpen(null)} />}
      {day && !lane && <DayDetail day={day} onClose={() => openDay(null)} onTrace={(id) => setTrace(id)} onCard={(id) => setOpen({ k: "card", id })}
        confirm={<ConfirmNow measure={byId.measure} mode={mode} />} />}
    </div>
  );
}

// ---- the top bar ---------------------------------------------------------------------------------------------------

function Top({ mode, wb, working, turn, ping, traceTitle, onUntrace, view, setView, lastOk, tick }: {
  mode: BoardMode; wb: Whiteboard | undefined; working: number; turn: number; ping: boolean; traceTitle: string | null; onUntrace: () => void;
  view: View; setView: (v: View) => void; lastOk: number | null; tick: number;
}) {
  const at = lastOk ? new Date(lastOk).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : null;
  return (
    <>
      <div className="wb-top">
        <h1>Whiteboard<small>{wb?.board?.sub ?? "posting engine"}</small></h1>
        <span className={`pill ${mode === "live" ? "" : "off"}`}><i />{mode === "live" ? `Live · ${working} working` : modeWord(mode)}</span>
        {turn > 0 && <Link href="/queue" className={`pill you${ping ? " ping" : ""}`}>{turn} need{turn === 1 ? "s" : ""} you</Link>}
        <Notify />
        {traceTitle && <span className="pill trace">Tracing: {traceTitle}<button onClick={onUntrace} aria-label="Stop tracing">×</button></span>}
        <div className="wb-tools" role="group" aria-label="Board size">
          {(["fit", "width", "full"] as const).map((k) => (
            <button key={k} className={view.kind === k || (view.kind === "zoom" && view.back === k) ? "on" : ""} onClick={() => setView({ kind: k })}>{k === "fit" ? "Whole board" : k === "width" ? "Fit width" : "100%"}</button>
          ))}
        </div>
      </div>
      {mode === "down" && <div className="banner down">The engine is not answering{at ? `. Last good read at ${at}` : ""}. What you see is not live.</div>}
      {mode === "reconnecting" && <div className="banner">Reconnecting to the engine… last read {lastOk ? clock((tick - lastOk) / 1000) : "?"} ago.</div>}
      {mode === "worker_off" && <div className="banner">The worker is off{wb?.worker.heartbeat_s ? `: last beat ${clock(wb.worker.heartbeat_s)} ago` : ""}. Nothing runs until it is back.</div>}
      {mode === "stopped" && <div className="banner amber">The stop switch is on. Every agent is held; nothing new starts.</div>}
      <div className="wb-hint">Hover anything to see what it is · click to open it and act · click a panel&apos;s title to zoom, Esc to go back</div>
    </>
  );
}

const modeWord = (m: BoardMode) => ({ live: "Live", down: "Not answering", reconnecting: "Reconnecting", worker_off: "Worker off", stopped: "Stopped" })[m];
const engineLine = (m: BoardMode, n: number, working: number) =>
  m === "live" ? (n ? (working ? `> orchestrating ${n} card${n === 1 ? "" : "s"}` : `> ${n} card${n === 1 ? "" : "s"} open, waiting for the next step`) : "> idle, waiting for work") : m === "stopped" ? "> held by the stop switch" : m === "worker_off" ? "> worker off" : "> not answering";
const tools = (wb: Whiteboard) => [...new Set([...ENGINE_TOOLS, ...(wb.panels.tokens ?? []).flatMap((h) => Object.keys(h.by_provider))])].slice(0, 7);

function rowNote(a: WbAgent, s: Shown, now: number): string {
  if (s === "unknown") return "unknown";
  if (a.working[0] && (s === "working" || s === "stuck")) return `${a.working[0].title} · ${clock((now - Date.parse(a.working[0].started_at ?? "")) / 1000 || 0)}`;
  if (a.held) return a.held.title;
  if (s === "queued") return `${a.queued} waiting`;
  if (a.phase && a.note) return a.note;
  if (a.last) return `${a.last.status === "failed" ? "failed" : "done"} ${ago(a.last.at, now)}`;
  return a.later ? `${a.later} later` : "nothing today";
}

// ---- small parts ---------------------------------------------------------------------------------------------------

function Live({ on, text }: { on: boolean; text: string }) {
  return <small className={on ? "" : "grey"}><i />{text}</small>;
}

function Failed({ retry }: { retry: () => void }) {
  return <div className="none">Couldn&apos;t read this. <button className="retry" onClick={(e) => { e.stopPropagation(); retry(); }}>Retry</button></div>;
}

function Panel<T>({ wid, title, data, retry, empty, dark = false, live, children }: {
  wid: string; title: string; data: T | null; retry: () => void; empty: string; dark?: boolean; live?: boolean; children: (d: T) => ReactNode;
}) {
  const isEmpty = Array.isArray(data) && data.length === 0;
  return (
    <section className={`p${dark ? " dark" : ""}`} data-wid={wid} data-zoom>
      <div className="lab" data-tip={`${title} · click the title to zoom, Esc to go back`}>{title}{live !== undefined && <Live on={live} text={live ? "live" : "paused"} />}</div>
      {data === null ? <Failed retry={retry} /> : isEmpty && empty ? <div className="none">{empty}</div> : children(data)}
    </section>
  );
}

type ViewDay = { day: string; posts: number; measured: number; views: number | null };
type InstallDay = { day: string; installs: number; downloads?: number | null; first_opens?: number | null; source?: string | null };
type ReelCounts = { reels: number; posted: number; posts?: number; measured: number };

/** "1.2K views from 3 of 4 posts" over the window, plus how many posts still wait for numbers. */
function viewsLine(v: ViewDay[]): string {
  const posts = v.reduce((n, d) => n + d.posts, 0), measured = v.reduce((n, d) => n + d.measured, 0), views = v.reduce((n, d) => n + (d.views ?? 0), 0);
  if (!posts) return "";
  return `${compact(views)} views from ${measured} of ${posts} post${posts === 1 ? "" : "s"}${measured ? ` · ${compact(Math.round(views / measured))} a post` : ""}`;
}

/** The window's installs: Apple's downloads where it has reported, PostHog first opens for the days it has not reached yet. */
function installsLine(v: InstallDay[]): string {
  const total = v.reduce((n, d) => n + d.installs, 0);
  const late = v.filter((d) => d.source === "posthog").length;
  return `${total} in ${v.length} days${late ? ` · last ${late} d from first opens, App Store not in yet` : ""}`;
}

function installTip(d: InstallDay): string {
  const parts = [d.downloads != null ? `${d.downloads} App Store downloads` : "App Store not in yet", d.first_opens != null ? `${d.first_opens} first opens (PostHog)` : null].filter(Boolean);
  return `${dayIn(d.day)}: ${d.installs} installs · ${parts.join(" · ")}`;
}

function reelsLine(r: ReelCounts): string {
  const posts = r.posts ?? r.posted;
  return `${r.reels} reels made, ${r.posted} went out as ${posts} posts (one per channel), ${r.measured} posts have numbers, ${posts - r.measured} wait`;
}

function Bars({ values, labels, color, gaps, none, title, open, total }: {
  values: number[]; labels: string[]; color: string; gaps?: boolean[]; none: string | null; title: (i: number) => string; open?: (i: number) => Open | null; total?: string;
}) {
  const h = bars(values);
  const every = Math.max(1, Math.ceil(labels.length / 7)); // at most 7 labels; the newest bar always keeps its own
  return (
    <>
      <div className="chart">{h.map((v, i) => (
        <i key={i} className={gaps?.[i] ? "gap" : ""} style={{ height: `${Math.max(v, 2)}%`, background: gaps?.[i] ? "transparent" : color }} {...partAt(open?.(i) ?? null, title(i))} />
      ))}</div>
      <div className="chart-x">{labels.map((l, i) => <span key={i}>{(labels.length - 1 - i) % every === 0 ? l : ""}</span>)}</div>
      {none ? <div className="none">{none}</div> : total && <div className="cap">{total}</div>}
    </>
  );
}

function Heat({ cells, tone, none, word, open }: { cells: { k: string; v: number }[]; tone: string; none: string | null; word: string; open?: (c: { k: string; v: number }) => Open | null }) {
  const top = Math.max(0, ...cells.map((c) => c.v));
  return (
    <>
      <div className={`heat ${tone}`}>{cells.map((c) => <i key={c.k} className={`l${heat(c.v, top)}`} {...partAt(open?.(c) ?? null, `${dayIn(c.k)}: ${c.v} ${word}`)} />)}</div>
      {none && <div className="none">{none}</div>}
    </>
  );
}

function Lane({ name, n, on, part }: { name: string; n: number; on: boolean; part: PartFn }) {
  return (
    <div className="r" {...part({ k: "part", kind: "lane", key: name }, on ? `${name} lane: ${n} running. Click for what runs and waits` : `${name} lane: the worker is off`)}>
      <span>{name}</span>
      <div className="leds">{[0, 1, 2].map((i) => <i key={i} className={on && i < n ? "on" : ""} />)}</div>
      <b>{on ? `${n} running` : "off"}</b>
    </div>
  );
}

function Prompts({ app, part }: { app: string; part: PartFn }) {
  const { data, error } = useRead<{ items: { name: string }[] }>(app ? `/api/engine/prompts?app=${encodeURIComponent(app)}` : null);
  const items = data?.items ?? [];
  return (
    <section className="p dark" data-wid="ctx-pr" data-zoom>
      <div className="lab">Prompts · {data ? `${items.length} files` : "…"}</div>
      {error ? <div className="none">Couldn&apos;t read the prompts.</div> : (
        <div className="paths" {...part(null, `${items.length} prompt files the agents read. Edit them on the Prompts screen`)}>
          {items.slice(0, 8).map((p) => promptPath(p.name)).join(" ")}{items.length > 8 && <span className="more"> +{items.length - 8} more</span>}
          {" "}<Link className="more" href="/prompts">Open Prompts →</Link>
        </div>
      )}
    </section>
  );
}

// ---- the wires between the panels ----------------------------------------------------------------------------------

function buildWires(wb: Whiteboard, stageOf: Record<string, Shown>, lit: (id: string) => boolean, tracing: boolean, left: string[], right: string[]): Wire[] {
  const [a, b, c, d, e, f] = wb.stages.map((s) => s.id);
  const hot = (id: string) => stageOf[id] === "working";
  const col = (id: string): Wire["color"] => (stageOf[id] === "stuck" || stageOf[id] === "needs_you" ? "amb" : stageOf[id] === "done" ? "grn" : "ink");
  const w: Wire[] = [
    { from: "sig", to: "pool" },
    { from: "pool", to: "hub" },
    { from: "hub", to: "roles" },
    { from: "roles", to: "ctx-ch" },
    { from: "ctx-ws", to: "engine", tx: 0.2 },
    { from: "ctx-ch", to: "engine" },
    { from: "ctx-pr", to: "engine", tx: 0.8 },
    { from: "engine", to: `st-${a}`, fx: 0.25, hot: hot(a), color: col(a), lit: tracing && lit(a) },
    { from: "engine", to: `st-${b}`, hot: hot(b), color: col(b), lit: tracing && lit(b) },
    { from: "engine", to: `st-${c}`, fx: 0.75, hot: hot(c), color: col(c), lit: tracing && lit(c) },
    { from: `st-${a}`, to: `st-${d}`, hot: hot(d), color: col(d), lit: tracing && lit(a) && lit(d) },
    { from: `st-${b}`, to: `st-${e}`, hot: hot(e), color: col(e), lit: tracing && lit(b) && lit(e) },
    { from: `st-${c}`, to: `st-${f}`, hot: hot(f), color: col(f), lit: tracing && lit(c) && lit(f) },
    { from: `st-${d}`, to: "appr", tx: 0.3, lit: tracing && lit(d) },
    { from: `st-${e}`, to: "appr", tx: 0.7, lit: tracing && lit(e) },
    { from: `st-${f}`, to: "post", lit: tracing && lit(f), hot: hot(f) },
    { from: "appr", to: "shell" },
    { from: "post", to: "pause" },
  ];
  for (const id of left) w.push({ from: id, kind: "side", toX: "mid-l", color: "soft" });
  for (const id of right) w.push({ from: id, kind: "side", toX: "mid-r", color: "soft" });
  return w;
}

// Ask for browser notifications on a click, never on load. Once allowed, a background tab says when a card newly needs you or an agent gets stuck.
function Notify() {
  const [, bump] = useState(0);
  const perm = useSyncExternalStore(noSubscribe, () => ("Notification" in window ? Notification.permission : "unsupported"), () => "unsupported");
  if (perm === "unsupported" || perm === "denied") return null;
  if (perm === "granted") return <span className="pill soft" data-tip="This tab tells you when a card needs you or an agent is stuck, while you are on another tab">Alerts on</span>;
  return <button className="pill soft" onClick={() => Notification.requestPermission().then(() => bump((n) => n + 1))}>Alert me</button>;
}
