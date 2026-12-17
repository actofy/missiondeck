"use client";

import Link from "next/link";
import { useState } from "react";
import { NO_ID } from "@/lib/act";
import { useAction } from "@/lib/act-client";
import { staleness } from "@/lib/stale";
import ConfirmDialog from "./ConfirmDialog";
import { useEngine } from "@/lib/engine";
import { providerLine } from "@/lib/agent";
import { usd, spentUsd } from "@/lib/format";
import { timerLabel } from "@/lib/posting";
import { useSecond } from "./queue/useRun";

function Dot({ color }: { color: string }) {
  return <span aria-hidden="true" className={`size-2 rounded-full ${color}`} />;
}

export default function StatusStrip() {
  const { data, failed, lastOk } = useEngine();
  const s = data.status;
  const now = useSecond(true);
  const [asking, setAsking] = useState(false);
  const { busy, note, run } = useAction();
  const old = staleness(lastOk, now);
  const flip = async (on: boolean) => {
    if (await run("stop", "stop_all", NO_ID, { on }, () => "")) setAsking(false);
  };
  return (
    <div className="border-b border-line bg-strip">
      <div
        role="status"
        className="flex flex-wrap gap-x-7 gap-y-1.5 px-[var(--page-pad)] py-2 font-mono text-xs uppercase tracking-[0.02em] text-muted"
      >
        <span className="phone-only items-center gap-2" aria-label={old.stale || failed || s?.stop ? "Needs a look" : "All running"}><Dot color={old.stale || failed || s?.stop ? "bg-amber" : "bg-green"} /></span>
        {old.stale && (
          <span role="alert" className="flex items-center gap-2 font-semibold text-amber phone-keep">
            <Dot color="bg-amber" />
            Engine not answering since {old.since}. The numbers below may be old.
          </span>
        )}
        {s ? (
          <div className="phone-hide contents">
            <span className="flex items-center gap-2">
              <Dot color={s.timer.installed && s.posting?.can_post !== false ? "bg-green" : "bg-amber"} />
              {timerLabel(s)}
            </span>
            <span className="flex items-center gap-2">
              <Dot color={s.stop ? "bg-amber" : "bg-green"} />
              Stop switch {s.stop ? "on" : "off"}
              <button type="button" className="btn min-h-8 px-2 py-0 text-xs normal-case" onClick={() => (s.stop ? void flip(false) : setAsking(true))} disabled={!!busy}>
                {s.stop ? "Start again" : "Stop everything"}
              </button>
            </span>
            <Link href="/settings#settings-spend" className="flex flex-wrap items-baseline gap-x-3 gap-y-1 hover:text-ink focus-visible:underline">
              <strong className="font-semibold">AI spend this month {spentUsd(s.spend.spent_usd)}
              {s.spend.cap_usd !== null && ` of ${usd(s.spend.cap_usd)}`}
              </strong>
              {Object.entries(s.spend_by_provider ?? {}).map(([id, p]) => <span key={id} className="normal-case">
                {providerLine(p.name ?? id, p)}
              </span>)}
            </Link>
            <span>
              Missions running {s.missions.running} of {s.missions.limit}
            </span>
          </div>
        ) : (
          <span className="flex items-center gap-2">
            <Dot color={failed ? "bg-amber" : "bg-faint"} />
            {failed ? "Engine not reached" : "Loading"}
          </span>
        )}
      </div>
      {asking && (
        <ConfirmDialog title="Stop everything?" confirmLabel="Stop everything" busy={!!busy} onConfirm={() => void flip(true)} onCancel={() => setAsking(false)}>
          <p>No new step will start, and the steps running now are cut short. Nothing is lost: &ldquo;Start again&rdquo; picks the queue up where it stopped.</p>
          {note && !note.ok && <p role="alert" className="text-amber">{note.text}</p>}
        </ConfirmDialog>
      )}
    </div>
  );
}
