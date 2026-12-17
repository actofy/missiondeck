"use client";

import { historyHash } from "@/lib/tabs";
import { useRef, useState, type KeyboardEvent } from "react";
import type { Placed } from "@/lib/queue";
import { beat, columnFor, phasePill } from "@/lib/queue";
import { useEngine } from "@/lib/engine";
import { label } from "@/lib/words";
import TaskBriefView from "./TaskBriefView";
import PublishChangesView from "./PublishChanges";
import LearnView from "./LearnView";
import DecisionWork from "./DecisionWork";
import PlanView from "./PlanView";
import RunLive from "./RunLive";
import { TemplateChip } from "./bits";
import { headlineOf, needLine, turnTab } from "./text";

export { headlineOf, needLine };

type Tab = "plan" | "live" | "learn";

export default function Panel({ placed, onDone }: { placed: Placed; onDone: (t: string) => void }) {
  const app = useEngine().data.flow?.app;
  const [choice, choose] = useState<{bucket: Placed["bucket"]; tab: Tab} | null>(null);
  const tab = choice?.bucket === placed.bucket ? choice.tab : turnTab(placed) ?? (placed.bucket === "waiting" ? "plan" : "live");
  const setTab = (value: Tab) => choose({bucket: placed.bucket, tab:value});
  const { card } = placed;
  const mine = turnTab(placed);
  const working = placed.phase === "running" || placed.phase === "stalled";
  const pill = phasePill(placed.phase, { silent: working && !beat(card.heartbeat_s, true).live && card.heartbeat_s != null && card.heartbeat_s > 120, release: placed.need === "release", col: columnFor(placed) });
  const tabs: [Tab, string][] = [["plan", card.steps.length === 0 && card.question ? "Question" : "Plan"], ["live", "Live"], ["learn", "Learn"]];
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const key = (e: KeyboardEvent, i: number) => {
    const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const next = tabs[(i + d + tabs.length) % tabs.length][0];
    setTab(next);
    refs.current[next]?.focus();
  };
  return (
    <aside aria-label="The selected card" className="panel">
      <div className="p-head">
        <div className="p-eye">
          <span className="lane">{label(card.lane)}</span>
          <TemplateChip card={card} />
          <span className={`qpill ${pill.cls}`}>{pill.text}</span>
        </div>
        <h2>{card.brief?.title ?? card.title}</h2>
        {card.brief && <TaskBriefView brief={card.brief} />}
        {card.publish_changes && <PublishChangesView changes={card.publish_changes} />}
        {card.source_question && card.source_question !== (card.brief?.question || card.title) &&
          <details><summary>Original decision</summary><p>{card.source_question}</p></details>}
        <a className="text-sm" href={historyHash(card.id)}>View task history</a>
        {columnFor(placed) === "answered" && app && <DecisionWork id={card.id} app={app} historical onDone={onDone} />}
      </div>
      <div role="tablist" aria-label="Card views" className="tabs">
        {tabs.map(([id, name], i) => (
          <button key={id} ref={(el) => { refs.current[id] = el; }} type="button" role="tab" id={`tab-${id}`} className="tab" aria-selected={tab === id} aria-controls="panel-body" tabIndex={tab === id ? 0 : -1} onClick={() => setTab(id)} onKeyDown={(e) => key(e, i)}>
            {name}{mine === id && <span className="yt">your turn</span>}
          </button>
        ))}
      </div>
      <div id="panel-body" role="tabpanel" aria-labelledby={`tab-${tab}`}>
        {tab === "plan" && <PlanView key={`${card.id}:${card.signature}`} placed={placed} onDone={onDone} />}
        {tab === "live" && <RunLive key={card.id} placed={placed} onDone={onDone} goPlan={() => setTab("plan")} />}
        {tab === "learn" && <LearnView key={card.id} placed={placed} />}
      </div>
    </aside>
  );
}
