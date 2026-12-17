"use client";

import Link from "next/link";
import { useCallback, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { act } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { num } from "@/lib/format";
import { openFragment, useHashScroll } from "@/lib/hash";
import { ACTIVE_COLS, OUTCOME_COLS, boardStageForHash, COLS, IDEAS_STAGE, findCard, group, narrow, sourceCounts, type BoardStage } from "@/lib/queue";
import { isDecision } from "@/lib/words";
import { IdeasPart } from "./IdeasScreen";
import "./queue/design.css";
import ContentOps from "./queue/ContentOps";
import HistoryView from "./queue/HistoryView";
import Panel from "./queue/Panel";
import StageScrollButtons from "./queue/StageScrollButtons";
import Strip from "./queue/Strip";
import TaskDrawer from "./queue/TaskDrawer";
import TemplatesView from "./queue/TemplatesView";
import Tile, { PinIcon } from "./queue/Tile";
import { stageLink, useQueueRoute } from "./queue/useQueueRoute";

type Stage = (typeof COLS)[number] | typeof IDEAS_STAGE;

function Column({ stage, count, children }: { stage: Stage; count?: number; children: ReactNode }) {
  const id = stage.id === "you" ? "waiting" : stage.id;
  return (
    <section id={id} aria-labelledby={`${id}-h`} className="col" data-stage={stage.id}>
      <header className="col-h">
        <div className="row">
          <span className="col-dot" aria-hidden="true" />
          <h2 id={`${id}-h`}>{stage.title}</h2>
          {count !== undefined && <span className="count">{num(count)}</span>}
        </div>
        <p>{stage.description}</p>
      </header>
      <div className="col-body">{children}</div>
    </section>
  );
}

const Empty = ({ children }: { children: ReactNode }) => <p className="col-empty">{children}</p>;

const VIEW_NAMES = { cards: "Board", templates: "Templates", history: "History" } as const;
const FILTER_KEY = "cc.queue.filter"; // { source, pinned }: the board's filter, kept in this browser across visits
const FILTER_EVENT = "cc-queue-filter";
let unsaved = ""; // where the filter lives when this browser keeps nothing (private mode)
const readFilter = () => { try { return localStorage.getItem(FILTER_KEY) ?? unsaved; } catch { return unsaved; } };
const onFilter = (fn: () => void) => {
  window.addEventListener(FILTER_EVENT, fn);
  window.addEventListener("storage", fn);
  return () => { window.removeEventListener(FILTER_EVENT, fn); window.removeEventListener("storage", fn); };
};
function parseFilter(raw: string): { source: string | null; pinned: boolean } {
  try {
    const f = JSON.parse(raw || "{}");
    return { source: typeof f.source === "string" && f.source ? f.source : null, pinned: f.pinned === true };
  } catch { return { source: null, pinned: false }; } // a bad saved filter is the same as none
}

// The board's filter and pins. A pin shows at once and is read back from the engine after it is saved; a pin that fails is undone and says why.
function useBoardView() {
  const { app, refresh } = useEngine();
  const raw = useSyncExternalStore(onFilter, readFilter, () => "");
  const { source, pinned: pinnedOnly } = useMemo(() => parseFilter(raw), [raw]);
  const [pins, setPins] = useState<Record<string, string | null>>({});
  const [pinError, setPinError] = useState<string | null>(null);
  const keep = (next: { source: string | null; pinned: boolean }) => {
    unsaved = JSON.stringify(next);
    try { localStorage.setItem(FILTER_KEY, unsaved); } catch { /* private mode: the filter lasts this visit */ }
    window.dispatchEvent(new Event(FILTER_EVENT));
  };
  const pin = useCallback(async (id: string, on: boolean) => {
    setPinError(null);
    setPins((p) => ({ ...p, [id]: on ? new Date().toISOString() : null }));
    const r = await act("pin", id, { app, on });
    if (!r.ok) setPinError(`The card could not be ${on ? "pinned" : "unpinned"}. ${r.plain}`);
    await refresh();
    setPins((p) => Object.fromEntries(Object.entries(p).filter(([k]) => k !== id)));
  }, [app, refresh]);
  return { source, pinnedOnly, pins, pinError, clearPinError: () => setPinError(null),
    setSource: (s: string | null) => keep({ source: s, pinned: pinnedOnly }), setPinnedOnly: (on: boolean) => keep({ source, pinned: on }), clear: () => keep({ source: null, pinned: false }), pin };
}

export default function QueueScreen() {
  const { data, failed, retry } = useEngine();
  const [notice, setNotice] = useState<string | null>(null);
  const q = data.queue;
  const outreach = data.flow?.kind === "outreach";
  useHashScroll(!!q);
  const loading = q ? null : failed ? <></> : <p role="status" className="animate-pulse text-muted">Loading the queue…</p>;

  const { stage, route, sel, resources, setResources, show, select, closeTask } = useQueueRoute();
  const [diagnostics, setDiagnostics] = useState(false);
  const view = useBoardView();
  const sources = useMemo(() => (q ? sourceCounts(q) : []), [q]);
  const total = (list: { count: number }[]) => list.reduce((n, s) => n + s.count, 0);
  const pinnedCount = useMemo(() => (q ? total(sourceCounts(narrow(q, { pins: view.pins, pinnedOnly: true }))) : 0), [q, view.pins]);
  const shown = useMemo(() => (q ? narrow(q, { source: view.source, pinnedOnly: view.pinnedOnly, pins: view.pins }) : undefined), [q, view.source, view.pinnedOnly, view.pins]);
  const filtered = !!view.source || view.pinnedOnly;
  const { cols, aside } = useMemo(() => (shown ? group(shown, isDecision) : { cols: null, aside: [] }), [shown]);
  const picked = findCard(q, sel);
  const archived = Boolean(q && sel && !picked);
  const hasInspector = Boolean(picked || archived);
  const board = useRef<HTMLDivElement>(null);
  const shownIdeas = outreach
    ? data.outreach?.ideas.filter(i => i.status === "new").map(i => ({id: i.id, title: i.market}))
    : data.ideas?.lanes.flatMap(l => l.ideas);
  const workerOn = q?.worker?.on;
  const emptyFiltered = view.pinnedOnly ? (view.source ? `No pinned cards from ${view.source} here.` : "No pinned cards here.") : `Nothing from ${view.source} here.`;
  const countOf = (key: Exclude<BoardStage, "all">) => key === "ideas" ? shownIdeas?.length : cols ? cols[key].length : undefined;
  const inTpl = route.view === "templates";
  const cards = route.view === "cards";
  const option = ({id, title}: Stage) => {
    const count = countOf(id);
    return <option key={id} value={id}>{title}{count !== undefined && ` (${num(count)})`}</option>;
  };
  const feedback = notice && (
    <div role="status" className="turn ok">
      <p>{notice}</p>
      <button type="button" className="qbtn" onClick={() => setNotice(null)}>Dismiss</button>
    </div>
  );

  return (
    <>
      <header className="view-head span-all"><div><h1>Queue</h1>
        <p>{inTpl ? "What each card runs: your own templates, the blocks they are built from, and the built-in flows."
          : cards ? "Follow each task from approval through execution and results." : "Every recorded task and its outcome."}</p></div>
        <div className="view-tabs" role="group" aria-label="Queue views">
          {(["cards", "templates", "history"] as const).map((v) => <button key={v} type="button" aria-pressed={route.view === v} onClick={() => show(v)}>{VIEW_NAMES[v]}</button>)}
        </div>
      </header>

      {inTpl && <TemplatesView route={route} />}

      {route.view === "history" && <HistoryView selected={route.card} />}
      {cards && <>
      <div className="qx span-all" style={{ display: "grid", gap: 14, minWidth: 0 }}>
        <div className="queue-toolbar">
          <div className="board-heading">
            <h2>Workflow stages</h2>
            <select aria-label="Filter by stage" value={stage} onChange={e => openFragment(stageLink(boardStageForHash(e.target.value)))}>
              <option value="all">Active stages</option>
              <optgroup label="Active work">{ACTIVE_COLS.map(option)}</optgroup>
              <optgroup label="Ideas and recent outcomes">{[IDEAS_STAGE, ...OUTCOME_COLS].map(option)}</optgroup>
            </select>
            <div className="board-filters" role="group" aria-label="Filter cards">
              <label className="qfilter" data-on={view.source ? "" : undefined}>
                <span>From</span>
                <select value={view.source ?? ""} onChange={(e) => view.setSource(e.target.value || null)} aria-label="Show cards from">
                  <option value="">All sources{q && ` (${num(total(sources))})`}</option>
                  {sources.map((s) => <option key={s.name} value={s.name}>{s.name} ({num(s.count)})</option>)}
                  {view.source && !sources.some((s) => s.name === view.source) && <option value={view.source}>{view.source} (0)</option>}
                </select>
              </label>
              <button type="button" className="qtoggle" aria-pressed={view.pinnedOnly} onClick={() => view.setPinnedOnly(!view.pinnedOnly)}
                title={view.pinnedOnly ? "Show every card" : "Show only the cards you pinned"}>
                <PinIcon on={view.pinnedOnly} /> Pinned <span className="count">{num(pinnedCount)}</span>
              </button>
              {filtered && <button type="button" className="qclear" onClick={view.clear}>Clear filters</button>}
            </div>
          </div>
          <div className="board-tools">
            <button type="button" aria-expanded={diagnostics} onClick={() => setDiagnostics(!diagnostics)}>Worker {q?.worker ? (workerOn ? "online" : "offline") : "…"} <span aria-hidden="true">{diagnostics ? "▴" : "▾"}</span></button>
            {stage === "all" && <StageScrollButtons board={board} />}
          </div>
        </div>
        {diagnostics && <Strip jobHeld={q?.worker?.job_id ?? null} />}

        {!hasInspector && feedback}
        {view.pinError && (
          <div role="alert" className="turn">
            <p>{view.pinError}</p>
            <button type="button" className="qbtn" onClick={view.clearPinError}>Dismiss</button>
          </div>
        )}
        {failed && (
          <div role="alert" className="turn">
            <p><b>{q ? "The engine is not answering, so this may be out of date." : "The engine cannot be reached. Start it, then try again."}</b></p>
            <div className="row"><button type="button" onClick={retry} className="qbtn">Try again</button></div>
          </div>
        )}
        {data.status?.timer.installed === false && q && !workerOn && (q.running.length > 0 || q.paused.length > 0) && (
          <p role="status" className="turn">The timer is off, so nothing runs by itself. Cards you said yes to wait here until it is on.</p>
        )}

        <div ref={board} id="queue-stages" className={stage === "all" ? "stage-board" : "focus-list"}
          role="region" aria-label="Tasks by workflow stage" tabIndex={stage === "all" ? 0 : undefined}>
          {(stage === "all" ? ACTIVE_COLS : COLS.filter(c => c.id === stage)).map((col) => {
            const list = cols ? cols[col.id] : [];
            return (
              <Column key={col.id} stage={col} count={cols ? list.length : undefined}>
                {loading ?? (
                  <>
                    {list.length === 0 ? <Empty>{filtered ? emptyFiltered : col.empty} {!filtered && outreach && !data.outreach?.ready && col.id === "you" && <Link href="/scout">Start with your outreach brief.</Link>}</Empty> :
                      list.map((p) => <Tile key={p.card.id} card={p.card} selected={p.card.id === sel} onSelect={select} onPin={view.pin} />)}
                    {col.id === "you" && aside.length > 0 && (
                      <details id="set-aside" style={{ scrollMarginTop: "6rem" }}>
                        <summary>Set aside ({num(aside.length)})</summary>
                        <p className="os">Later on a card puts it here until the next day. Bring it back moves it up again.</p>
                        <div style={{ display: "grid", gap: 7, marginTop: 8 }}>
                          {aside.map((p) => <Tile key={`${p.card.id}:${p.card.signature}`} card={p.card} selected={p.card.id === sel} onSelect={select} onPin={view.pin} />)}
                        </div>
                      </details>
                    )}
                  </>
                )}
              </Column>
            );
          })}
          {stage === "ideas" && <Column stage={IDEAS_STAGE} count={countOf("ideas")}>
            {outreach ? <div className="quiet-box">
              {shownIdeas?.length ? shownIdeas.map(i => <p key={i.id}>{i.title}</p>) : <Empty>{shownIdeas ? IDEAS_STAGE.empty : "Reading ideas…"}</Empty>}
              <Link href="/scout">Review ideas in Scout →</Link>
            </div> : <IdeasPart />}
          </Column>}
        </div>

        {stage === "all" && <nav className="meta-line" aria-label="Ideas and recent outcomes">
          {[IDEAS_STAGE,...OUTCOME_COLS].map(s=><a key={s.id} href={stageLink(s.id)}>{s.title} {countOf(s.id) ?? "…"}</a>)}
        </nav>}

        {hasInspector && (
          <TaskDrawer onDismiss={closeTask}>
            {feedback}
            {picked ? <Panel key={picked.card.id} placed={picked} onDone={setNotice} /> : <HistoryView key={sel} selected={sel} />}
          </TaskDrawer>
        )}
      </div>

      {!outreach && <ContentOps open={resources} onToggle={() => setResources(!resources)} />}
      </>}
    </>
  );
}
