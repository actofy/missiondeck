"use client";

import { useAction } from "@/lib/act-client";
import { label } from "@/lib/words";
import { StatusLine } from "./engine/parts";
import type { HeldCard } from "@/lib/types";

// Cards the critic scored under the pass mark this week. "Send it to me anyway" moves one to Waiting on you; it still needs his yes.
export default function HeldByCritic({ held, app }: { held: HeldCard[]; app: string }) {
  const { busy, note, run } = useAction();
  if (held.length === 0) return null;
  const send = (id: string) => run(id, "held_send", id, { app }, () => "Sent. It is in Waiting on you, and still needs your yes.");
  return (
    <section id="held" className="card span-all gap-3 p-6">
      <h2 className="heading">Held by the critic ({held.length})</h2>
      <p className="text-muted">These scored under {held[0].pass_mark} and never reached the Queue.</p>
      <ul className="m-0 flex list-none flex-col gap-3 p-0">
        {held.map((c) => (
          <li key={c.id} className="flex flex-col gap-1 border-t border-line pt-3 first:border-0 first:pt-0">
            <div className="flex flex-wrap items-baseline justify-between gap-2"><strong>{c.title}</strong><span className="text-[13px] text-muted">{label(c.lane)} · score {c.score} of {c.pass_mark}</span></div>
            {c.reasons.length > 0 && <ul className="m-0 list-disc pl-5 text-[14px] text-muted">{c.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}
            <button type="button" className="btn w-fit bg-bg" disabled={!app || busy === c.id} onClick={() => void send(c.id)}>{busy === c.id ? "Sending…" : "Send it to me anyway"}</button>
          </li>
        ))}
      </ul>
      <StatusLine note={note} />
    </section>
  );
}
