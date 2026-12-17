"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { spentUsd } from "@/lib/format";
import { PAUSE_WORD, STATE_WORD, ago, clock, mood, since, type AgentState, type WbAgent } from "@/lib/whiteboard";
import { Robot } from "./bits";

export const stateWord = (s: AgentState | "unknown") => (s === "unknown" ? "Unknown" : STATE_WORD[s]);

// What one agent is doing, beside the pointer. Read only; a click opens the detail panel with the same and more.
export default function HoverCard({ agent, shown, stop, now, at }: { agent: WbAgent; shown: AgentState | "unknown"; stop: boolean; now: number; at: { x: number; y: number } }) {
  const ref = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState(at);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const w = el.offsetWidth, h = el.offsetHeight;
    let x = at.x + 16, y = at.y + 16;
    if (x + w > window.innerWidth - 8) x = Math.max(8, at.x - w - 16);
    if (y + h > window.innerHeight - 8) y = Math.max(8, at.y - h - 16);
    setPos({ x, y });
  }, [at, agent]);
  return (
    <div ref={ref} className="tip" style={{ left: pos.x, top: pos.y }} role="tooltip">
      <div className="th">
        <Robot mood={mood(shown, stop)} />
        <div><div className="tn">{agent.name}</div><div className="tr">{agent.phase ? "a phase of the lane's run" : agent.steps.join(" · ")}</div></div>
        <span className={`ts ${shown}`}>{stateWord(shown)}</span>
      </div>
      <AgentNow agent={agent} shown={shown} now={now} />
      <div className="tf">
        <span><b>{agent.queued}</b> queued{agent.later ? ` · ${agent.later} later` : ""}</span>
        <span><b>{agent.done_24h}</b> done</span>
        {agent.failed_24h > 0 && <span className="bad"><b>{agent.failed_24h}</b> failed</span>}
        <span className="u">{spentUsd(agent.spent_24h_usd)}</span>
      </div>
      <div className="tgo">Click for the full log</div>
    </div>
  );
}

// The agent's "now", shared by the hover card and the detail panel.
export function AgentNow({ agent, shown, now }: { agent: WbAgent; shown: AgentState | "unknown"; now: number }) {
  const work = agent.working[0];
  if (shown === "unknown") return <div className="tlog">The engine is not answering, so what this agent is doing now is unknown.</div>;
  if (work)
    return (
      <>
        <div className="tl">{agent.state === "stuck" ? "Stuck on" : shown === "working" ? "Working on" : "Was working on"}</div>
        <div className="tc" title={work.title}>{work.title}</div>
        <span className="tstep">{work.step} · for {clock(since(work.started_at, now))}{work.heartbeat_s !== null ? ` · last beat ${work.heartbeat_s}s ago` : ""}</span>
        <div className={`tlog ${shown === "working" ? "live" : ""}`}>{work.line ? <><span className="k">{work.line.kind}</span> {work.line.text}</> : "Starting…"}</div>
        {shown === "working" && <div className="tbar"><i /></div>}
        {agent.state === "stuck" && <div className="twhy bad">No heartbeat for over 2 minutes while the worker is up. Look at the card in the Queue.</div>}
        {agent.working.length > 1 && <div className="tmore">and {agent.working.length - 1} more at once</div>}
      </>
    );
  if (agent.held)
    return (
      <>
        <div className="tl">{PAUSE_WORD[agent.held.kind]}</div>
        <div className="tc" title={agent.held.title}>{agent.held.title}</div>
        {agent.held.why && <div className={`twhy ${agent.held.kind === "cap" || agent.held.kind === "stop" ? "held" : ""}`}>{agent.held.why}</div>}
      </>
    );
  if (agent.last)
    return (
      <>
        <div className="tl">Last {agent.last.status === "failed" ? "failed" : "finished"} · {ago(agent.last.at, now)}</div>
        <div className="tc" title={agent.last.title}>{agent.last.title}</div>
        {agent.phase && agent.note && <div className="tlog">{agent.note}</div>}
      </>
    );
  if (agent.queued || agent.later) return <div className="tlog">{agent.queued} waiting to start{agent.later ? `, ${agent.later} booked for later` : ""}.</div>;
  if (agent.phase && agent.note) return <div className="tlog">{agent.note}. Not run in the last day.</div>;
  return <div className="tlog">Nothing has reached this step in the last day.</div>;
}
