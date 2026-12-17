"use client";

import Link from "next/link";
import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { NO_ID } from "@/lib/act";
import { useEngine } from "@/lib/engine";
import { plural } from "@/lib/format";
import { cardLink } from "@/lib/tabs";

export default function ScoutScreen() {
  const { app: chosen, data, failed, retry } = useEngine();
  const view = data.outreach;
  const app = chosen || view?.app || data.flow?.app || "";
  const [offer, setOffer] = useState("");
  const [who, setWho] = useState("");
  const [ask, setAsk] = useState("");
  const { busy, note, run } = useAction();
  const brief = view?.brief;
  const filled = Boolean(brief?.offer && brief.who && brief.ask);
  // Notes the engine could not confirm: a note in "sending" was either sent or not, and only the owner can tell.
  const sending = [...(view?.sending ?? []), ...(view?.calls ?? []).filter((c) => c.status === "sending")];

  const release = (id: string) => run(id, "outreach_release", id, { app }, () => "Approved for delivery. Follow this task in the Queue.");
  const save = () => run("brief", "outreach_brief", NO_ID, { app, offer: offer || brief?.offer || "", who: who || brief?.who || "", ask: ask || brief?.ask || "" }, () => "Brief saved.");
  const scout = () => run("run", "outreach_run", NO_ID, { app }, (d) => `Scout finished. ${plural(Array.isArray(d.ideas) ? d.ideas.length : 0, "new idea")} saved.`);
  const push = (id: string) => run(id, "outreach_push", id, { app }, () => "It is in the Queue, waiting for a yes.");
  const log = (id: string, outcome: string) => run(id, "outreach_log", id, { app, outcome }, () => "Recorded.");
  const delivery = (id: string, sent: boolean) => run(id, "mark_sent", id, { app, sent }, () => (sent ? "Marked as sent." : "Marked as not sent. It can go out again."));

  if (view && view.kind !== "outreach" && data.flow?.kind !== "outreach") {
    return <p className="text-muted">Scout is for an outreach app. Add one from the app menu, or open Today on a store app.</p>;
  }

  if (!view) return <p role="status">{failed ? <>Scout could not be read. <button onClick={retry}>Try again</button></> : "Loading Scout…"}</p>;
  return (
    <div className="span-all flex flex-col gap-6">
      <div className="ops-hero"><span className="eyebrow">Outreach operations / {app}</span>
        <h1 className="font-display text-[34px] font-semibold leading-[1.15]">Scout</h1>
        <p className="reading text-base text-muted">{filled ? "Scout markets, review the evidence, and approve each series in the Queue." : "Start with your offer, audience and ask. A saved brief lets Scout find markets to review."}</p>
        <Link href="/prompts?area=scout" className="hero-link">Inspect Scout prompts ↗</Link>
        <div className="ops-metrics">{[["Market ideas", view.ideas.length], ["Emails to review", view.held?.length], ["People who replied", view.replied], ["Meetings logged", view.outcomes?.meeting ?? 0]].map(([k,v]) => <div key={k}><span>{k}</span><strong>{v ?? "—"}</strong></div>)}</div>
      </div>
      {note && <p role="status" className="rounded-xl border border-card-line bg-panel p-4">{note.text}</p>}

      <section className="card gap-3 p-6">
        <h2 className="heading">The brief</h2>
        <p className="text-sm text-muted">{filled ? `${brief?.offer} Reaching ${brief?.who}. Ask: ${brief?.ask}` : "Scout stays off until these three lines are saved."}</p>
        <label className="text-sm">Offer<textarea className="mt-1 w-full rounded-md border border-ctrl-line bg-bg px-2 py-1" rows={2} value={offer} placeholder={brief?.offer || "What you are offering"} onChange={(e) => setOffer(e.target.value)} /></label>
        <label className="text-sm">Who you reach<input className="mt-1 w-full rounded-md border border-ctrl-line bg-bg px-2 py-1" value={who} placeholder={brief?.who || "Who would pay, or who should hear you"} onChange={(e) => setWho(e.target.value)} /></label>
        <label className="text-sm">The ask<input className="mt-1 w-full rounded-md border border-ctrl-line bg-bg px-2 py-1" value={ask} placeholder={brief?.ask || "Will they pay, or will they take a conversation"} onChange={(e) => setAsk(e.target.value)} /></label>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn bg-bg" disabled={!!busy} onClick={() => void save()}>{busy === "brief" ? "Saving…" : "Save brief"}</button>
          <button type="button" className="btn bg-accent text-bg" disabled={!filled || !!busy} onClick={() => void scout()}>{busy === "run" ? "Scouting…" : "Scout"}</button>
        </div>
        {view?.playbook && (
          <p className="text-sm text-muted">
            Series: {view.playbook.steps.map((s) => `day ${s.day} ${s.channel}`).join(", ")}. Sends at {view.playbook.hour}:00. Up to {view.playbook.max_people} people on one card.
          </p>
        )}
      </section>

      <section className="card gap-3 p-6">
        <h2 className="heading">Ideas</h2>
        {(view?.ideas ?? []).length === 0 ? <p className="text-muted">No ideas yet.</p> : (
          <ul className="m-0 flex list-none flex-col gap-4 p-0">
            {view?.ideas.map((idea) => (
              <li key={idea.id} className="border-t border-line pt-3 first:border-0 first:pt-0">
                <p className="font-medium">{idea.market}</p>
                <p className="text-sm text-muted">{idea.who}. {idea.why}</p>
                <p className="text-sm">Evidence: {idea.evidence}</p>
                <p className="text-sm"><a href={idea.source_url}>{idea.source_url}</a></p>
                {idea.status === "new" ? (
                  <button type="button" className="btn mt-2 bg-bg" disabled={!!busy} onClick={() => void push(idea.id)}>{busy === idea.id ? "Writing the series…" : "Push to queue"}</button>
                ) : (
                  <Link href={idea.mission_id ? cardLink(idea.mission_id) : "/queue#history"}>Follow this series in the Queue →</Link>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="card gap-3 p-6">
        <h2 id="emails" className="heading">Emails awaiting approval</h2>
        {!view.held?.length && <p className="text-muted">No emails need review.</p>}
        {view.held?.map((t) => <details key={t.id} className="quiet-box"><summary>{t.name} · {t.subject}</summary>
          <p>To {t.email}</p><p className="prompt-body">{t.body}</p><Link href={cardLink(t.mission_id)}>Review series</Link>
          <button className="btn mt-2" disabled={!!busy} onClick={() => void release(t.id)}>Approve this email for delivery</button></details>)}
      </section>
      {sending.length > 0 && (
        <section className="card gap-3 p-6">
          <h2 id="sending" className="heading">Was it sent?</h2>
          <p className="text-sm text-muted">The engine could not confirm these. Check your sent mail or your call log, then say what happened.</p>
          <ul className="m-0 flex list-none flex-col gap-3 p-0">
            {sending.map((t) => (
              <li key={t.id} className="border-t border-line pt-3 first:border-0 first:pt-0">
                <p className="font-medium">{t.name}{"subject" in t && t.subject ? ` · ${t.subject}` : ""}</p>
                <div className="mt-2 flex flex-wrap gap-2">
                  <button type="button" className="btn bg-bg" disabled={!!busy} onClick={() => void delivery(t.id, true)}>It was sent</button>
                  <button type="button" className="btn bg-bg" disabled={!!busy} onClick={() => void delivery(t.id, false)}>It wasn&apos;t sent</button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
      <section className="card gap-3 p-6">
        <h2 id="calls" className="heading">Calls waiting</h2>
        {(view?.calls ?? []).filter((c) => c.status === "ready").length === 0 ? <p className="text-muted">No call brief is waiting.</p> : (
          <ul className="m-0 flex list-none flex-col gap-4 p-0">
            {view?.calls.filter((c) => c.status === "ready").map((c) => (
              <li key={c.id} className="border-t border-line pt-3">
                <p className="font-medium">{c.name}</p>
                <p className="text-sm text-muted">{c.why}</p>
                <p className="whitespace-pre-wrap text-sm">{c.body}</p>
                <div className="mt-2 flex flex-wrap gap-2">
                  {(["reached", "voicemail", "meeting", "would_pay", "would_not", "not_interested"] as const).map((outcome) => (
                    <button key={outcome} type="button" className="btn bg-bg" disabled={!!busy} onClick={() => void log(c.id, outcome)}>{outcome.replace("_", " ")}</button>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
