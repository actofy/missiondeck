"use client";

import { useEngine } from "@/lib/engine";
import { usd } from "@/lib/format";
import Link from "next/link";
import { beat } from "@/lib/queue";
import { Ecg } from "./bits";
import { useSecond, useWorker } from "./useRun";

// The engine strip on top of the Queue: worker, running slots, Claude's month, the heartbeat and the stop switch. Read only: nothing here changes the engine.
export default function Strip({ jobHeld }: { jobHeld: string | null }) {
  const st = useEngine().data.status;
  const w = useWorker();
  const tick = useSecond(!!w);
  const age = w && w.heartbeat_s !== null ? w.heartbeat_s + Math.max(0, (tick - w.at) / 1000) : null;
  const fresh = !!w && w.on && age !== null && age < 30;
  const b = beat(age, !!w?.on);
  const running = st?.missions.running ?? null;
  return (
    <section aria-label="The engine" className="strip kpis">
      <div className="kpi">
        <span className="lab">Worker</span>
        <b className={fresh ? "busy" : ""}>{!w ? "…" : fresh ? "On" : w.on ? "Quiet" : "Off"}</b>
        <span className="sub">{!w ? "reading" : !w.on ? "the 15-minute timer runs jobs" : jobHeld ? `holding job ${jobHeld}` : "no job held"}</span>
      </div>
      <div className="kpi">
        <span className="lab">Running</span>
        <b className={running ? "busy" : ""}>{st ? `${running} of ${st.missions.limit}` : "…"}</b>
        <span className="sub">cards at once, at most</span>
      </div>
      <div className="kpi">
        <span className="lab">AI spend this month</span>
        <b className="spendb">{st ? usd(st.spend.spent_usd) : "…"}{st?.spend.cap_usd != null && ` of ${usd(st.spend.cap_usd)}`}</b>
        <Link className="sub" href="/settings#settings-spend">View provider budgets</Link>
      </div>
      <div className="kpi">
        <span className="lab">Heartbeat</span>
        <span className="row" style={{ flexWrap: "nowrap" }}>
          <Ecg live={fresh && b.live} bad={!!w?.on && !fresh} />
          <b>{!w ? "…" : age === null ? "none yet" : age < 3 ? "just now" : `${Math.round(age)} s ago`}</b>
        </span>
        <span className="sub">{fresh ? "the worker is alive" : w?.on ? "the worker has gone quiet" : "the worker is off"}</span>
      </div>
      <div className="kpi">
        <span className="lab">Stop switch</span>
        <b style={st?.stop ? { color: "var(--amber)" } : undefined}>{!st ? "…" : st.stop ? "● On: nothing runs" : "○ Off: runs allowed"}</b>
        <span className="sub">{st?.stop ? "turn it off with “cc stop off” on this Mac" : "“cc stop on” on this Mac stops every run"}</span>
      </div>
    </section>
  );
}
