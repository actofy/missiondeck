"use client";

import { useState } from "react";
import { act, plainError } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { day } from "@/lib/format";
import { criticNote, label } from "@/lib/words";
import { failKind } from "@/lib/market";
import { EngineDown } from "./engine/parts";

type Outcome = { title: string; kind: "card" | "held" | "full" | "error"; text: string; critic?: string };

const KIND = { card: "border-green", held: "border-amber", full: "border-amber", error: "border-amber" } as const;

function OutcomeNote({ o }: { o: Outcome }) {
  return (
    <p role="status" className={`rounded-lg border bg-bg p-3 text-sm ${KIND[o.kind]}`}>
      {o.kind === "card" ? (
        <>
          <b>Became a card.</b> It is checked like any other and waits for your answer under <a href="#waiting">Waiting on you</a>.{o.critic}
        </>
      ) : (
        <>
          <b>{o.kind === "full" ? "The lane is full." : o.kind === "held" ? "Held back." : "Not done."}</b> {o.text}
        </>
      )}
    </p>
  );
}

// The ideas themselves, without the page title: the Queue shows them as its first column.
export function IdeasPart() {
  const { data, failed, refresh } = useEngine();
  const [busy, setBusy] = useState<string | null>(null);
  const [outcomes, setOutcomes] = useState<Record<string, Outcome>>({});
  const ideas = data.ideas;
  const shown = new Set(ideas?.lanes.flatMap((l) => l.ideas.map((i) => i.id)));

  const promote = async (id: string, title: string) => {
    setBusy(id);
    // act() directly, not useAction: the screen needs r.status to tell a 409 "full" from "held".
    const r = await act("promote", id);
    const outcome: Outcome = r.ok
      ? { title, kind: "card", text: "", critic: criticNote(r.data) }
      : { title, kind: failKind(r.status, r.message), text: plainError(r) };
    setOutcomes((o) => ({ ...o, [id]: outcome }));
    setBusy(null);
    await refresh();
  };

  const gone = Object.entries(outcomes).filter(([id]) => !shown.has(id));

  return (
    <>
      {!ideas ? (
        !failed && <p role="status" className="span-all animate-pulse text-muted">Loading the ideas…</p>
      ) : (
        <>
          <p className="span-all reading text-muted">
            {ideas.stored} stored. Room for {ideas.free_total} more of {ideas.total_limit}, at most {ideas.per_lane_limit} in a lane.
          </p>
          {gone.length > 0 && (
            <section aria-label="Just now" className="card span-all gap-3 p-5">
              <h2 className="label">Just now</h2>
              {gone.map(([id, o]) => (
                <div key={id} className="flex flex-col gap-1.5">
                  <span className="font-medium">{o.title}</span>
                  <OutcomeNote o={o} />
                </div>
              ))}
            </section>
          )}
          {ideas.lanes.length === 0 && <p className="card span-all p-5 text-muted">No ideas right now. The morning run adds them.</p>}
          {ideas.lanes.map((l) => (
            <section key={l.lane} aria-labelledby={`lane-${l.lane}`} className="card gap-3 p-5">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 id={`lane-${l.lane}`} className="heading">{label(l.lane)}</h2>
                <span className="text-sm text-muted">{l.free} of {ideas.per_lane_limit} slots free</span>
              </div>
              {l.ideas.length === 0 ? (
                <p className="text-muted">No ideas in this lane.</p>
              ) : (
                <ul className="cards m-0 list-none gap-3 p-0 [--card-min:20rem]">
                  {l.ideas.map((i) => (
                    <li key={i.id} className="flex flex-col gap-2 rounded-lg border border-card-line bg-bg p-3">
                      <div>
                        <p className="font-medium">{i.title}</p>
                        {i.why && <p className="text-muted">{i.why}</p>}
                        <p className="mt-1 text-sm text-muted">
                          {i.theme && `${label(i.theme)} · `}Kept until {day(i.expires_at)}
                        </p>
                      </div>
                      <div>
                        <button type="button" className="btn bg-bg" disabled={busy !== null} aria-describedby="promote-note" onClick={() => void promote(i.id, i.title)}>
                          {busy === i.id ? "Checking it…" : "Make this a card"}
                        </button>
                      </div>
                      {outcomes[i.id] && <OutcomeNote o={outcomes[i.id]} />}
                    </li>
                  ))}
                </ul>
              )}
            </section>
          ))}
          <p id="promote-note" className="span-all reading text-sm text-muted">Making a card asks the critic to review it, which uses a little of the monthly model budget.</p>
        </>
      )}
    </>
  );
}

export default function IdeasScreen() {
  const { data, failed } = useEngine();
  return (
    <>
      <div className="span-all flex flex-col gap-1.5">
        <h1 className="font-display text-[34px] font-semibold leading-[1.15] tracking-[-0.01em]">Ideas</h1>
        <p className="reading text-base text-muted">These need no answer. Make one a card and it is checked like any other.</p>
      </div>

      {failed && <EngineDown have={!!data.ideas} />}

      <IdeasPart />
    </>
  );
}
