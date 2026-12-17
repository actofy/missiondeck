"use client";

import { STATE_WORD, TAG, type AgentState, type BoardMode, type Open, type WbAgent, type Whiteboard } from "@/lib/whiteboard";
import { Robot } from "./bits";

type Shown = AgentState | "unknown";
type Turn = { count: number; items: { id: string; title: string; need?: string | null; verb: string }[] } | undefined;

// Under 900 px the board is a list: what needs you first, then the six stages with their agents. Every row opens the same panel the board does.
export default function SmallBoard({ wb, mode, turn, shown, onOpen }: { wb: Whiteboard; mode: BoardMode; turn: Turn; shown: (a: WbAgent) => Shown; onOpen: (o: Open) => void }) {
  const byId = Object.fromEntries(wb.agents.map((a) => [a.id, a]));
  const loud = wb.agents.filter((a) => ["stuck", "needs_you", "failed", "held"].includes(shown(a)));
  return (
    <div className="wb-list">
      {mode !== "live" && <div className="none">The board is not live. What you see is the last read.</div>}
      <section>
        <h3>Needs you{turn?.count ? ` · ${turn.count}` : ""}</h3>
        {!turn ? <div className="none">Reading…</div> : turn.count === 0 ? <div className="none">Nothing waits for you.</div> : (
          <ul>{turn.items.map((it) => <li key={it.id}><button onClick={() => onOpen({ k: "card", id: it.id })}><b>{it.title}</b><small>{it.need ?? it.verb}</small></button></li>)}</ul>
        )}
      </section>
      {loud.length > 0 && (
        <section>
          <h3>Look at these</h3>
          <ul>{loud.map((a) => <li key={a.id} className={shown(a)}><button onClick={() => onOpen({ k: "agent", id: a.id })}><b>{a.name}</b><small>{STATE_WORD[shown(a) as AgentState]}{a.held?.why ? ` · ${a.held.why}` : ""}</small></button></li>)}</ul>
        </section>
      )}
      {wb.stages.map((s) => (
        <section key={s.id}>
          <h3>{String(s.n).padStart(2, "0")} · {s.title}</h3>
          <ul>
            {s.agents.map((id) => {
              const a = byId[id];
              if (!a) return null;
              const st = shown(a);
              return (
                <li key={id} className={st}>
                  <button onClick={() => onOpen({ k: "agent", id })}>
                    <span className="rb"><Robot mood={st === "working" ? "on" : st === "idle" ? "sleep" : "ready"} /></span>
                    <b>{a.name}</b>
                    <small>{st === "unknown" ? "Unknown" : TAG[st]}{a.working[0] ? ` · ${a.working[0].title}` : ""}</small>
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
