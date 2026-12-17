"use client";

import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { act, useAction } from "@/lib/act-client";
import { usd, when } from "@/lib/format";
import { useZone } from "@/lib/engine";
import { criticNote, label } from "@/lib/words";

// One way from any place on the Market to the Queue: a gap cell, a pattern or one decoded market reel. Every place makes the same card, one new
// reel with the Images + voice template and no book: the source is decoded, a script on a subject of its own is written in its shape, a new
// picture is drawn for every scene, the narration is read, and the reel is booked on the chosen channels at the first free slot from the chosen day. Opening the panel
// only prices it (nothing is stored); "Send to the Queue" makes the card, which waits for the owner's yes like every card.
export type MakeKind = "gap" | "pattern" | "reel";

type Preview = {
  source: { label: string; why: string; hook: string | null; format: string };
  book: string | null; topic: string; channels: string[]; all_channels: string[]; post_from: string; first_slot: string | null; timezone: string;
  pictures: { provider: string; model: string | null }; makes: string[]; buys: { provider: string; what: string; unit_price: string; max_usd: number }[];
  max_usd: number; claude_max_usd: number | null;
};

const asPreview = (d: Record<string, unknown>): Preview | null =>
  Array.isArray(d.channels) && Array.isArray(d.all_channels) && typeof d.post_from === "string" ? (d as unknown as Preview) : null;

export default function MakeReel({ app, kind, refId, what, compact = false, startOpen = false, onClose }: {
  app: string; kind: MakeKind; refId: string; what: string; compact?: boolean; startOpen?: boolean; onClose?: () => void;
}) {
  const zone = useZone();
  const id = useId();
  const [open, setOpen] = useState(startOpen);
  const [channels, setChannels] = useState<string[] | null>(null);
  const [day, setDay] = useState<string | null>(null);
  const [got, setGot] = useState<{ key: string; preview: Preview | null; trouble: string | null } | null>(null);
  const [made, setMade] = useState<{ id: string; title: string; slot: string | null; critic: string } | null>(null);
  const { busy, note, run } = useAction();
  const key = JSON.stringify([app, kind, refId, channels, day]);
  const pricing = open && !made && got?.key !== key;
  const preview = got?.preview ?? null; // the last price stays on screen while a changed choice is priced again
  const trouble = got?.key === key ? got.trouble : null;

  useEffect(() => { // prices the reel when the panel opens and again after each change of channels or day; nothing is stored
    if (!open || made) return;
    let live = true;
    void act("market_make", "-", { app, kind, ref: refId, preview: true, ...(channels ? { channels } : {}), ...(day ? { post_from: day } : {}) }).then((r) => {
      if (!live) return;
      const p = r.ok ? asPreview(r.data) : null;
      setGot({ key, preview: p, trouble: p ? null : !r.ok ? r.plain : typeof r.data.reason === "string" ? r.data.reason : "The engine could not price this reel." });
    });
    return () => { live = false; };
  }, [open, made, app, kind, refId, channels, day, key]);

  const send = () =>
    run("send", "market_make", "-", { app, kind, ref: refId, channels: preview?.channels, post_from: preview?.post_from }, (d) => {
      if (d.ok === false || typeof d.id !== "string") return typeof d.reason === "string" ? d.reason : "No card was made.";
      setMade({ id: d.id, title: typeof d.title === "string" ? d.title : "the card", slot: typeof d.first_slot === "string" ? d.first_slot : null, critic: criticNote(d) });
      return "";
    });

  const toggle = (c: string) => {
    const now = channels ?? preview?.channels ?? [];
    const next = now.includes(c) ? now.filter((x) => x !== c) : [...now, c];
    if (next.length) setChannels(next);
  };

  if (!open)
    return (
      <button type="button" className={`btn w-fit ${compact ? "!min-h-9 bg-bg text-[12px]" : "btn-primary"}`} disabled={!app} onClick={() => setOpen(true)}>
        Make a new reel from this<span className="sr-only"> ({what})</span>
      </button>
    );

  const chosen = channels ?? preview?.channels ?? [];
  return (
    <section id={`make-${kind}`} aria-labelledby={`${id}-h`} className="flex min-w-0 flex-col gap-3 rounded-lg border border-card-line bg-bg p-3 text-sm">
      <div className="flex items-baseline justify-between gap-2">
        <h4 id={`${id}-h`} className="font-display text-base font-semibold">A new reel from {what}</h4>
        <button type="button" className="text-muted underline" onClick={() => { setOpen(false); setMade(null); onClose?.(); }}>Close</button>
      </div>

      {made ? (
        <div role="status" className="flex flex-col gap-1 rounded-lg border border-green p-3">
          <p>Sent to the Queue: <Link href={`/queue#${made.id}`}>{made.title}</Link>. It waits for your yes; nothing is drawn, said or posted before it.</p>
          {made.slot && <p className="text-muted">After your yes it is booked for {when(made.slot, zone)}, or the next free slot then.</p>}
          {made.critic && <p className="text-muted">{made.critic.trim()}</p>}
        </div>
      ) : (
        <>
          {pricing && !preview && <p role="status" className="animate-pulse text-muted">Pricing it…</p>}
          {trouble && <p role="status" className="rounded-lg border border-amber p-2">{trouble}</p>}
          {preview && (
            <>
              <p className="text-muted">{preview.source.why}</p>
              <dl className="m-0 grid grid-cols-[110px_1fr] gap-x-3 gap-y-2">
                <dt className="tag pt-0.5">subject</dt>
                <dd className="m-0">No book: a script of its own. {preview.topic}</dd>
                <dt className="tag pt-0.5">posts on</dt>
                <dd className="m-0 flex flex-wrap gap-1.5">
                  {preview.all_channels.map((c) => (
                    <label key={c} className={`pill cursor-pointer ${chosen.includes(c) ? "border-accent text-ink" : "text-muted"}`}>
                      <input type="checkbox" className="sr-only" checked={chosen.includes(c)} onChange={() => toggle(c)} disabled={busy !== null} />
                      {chosen.includes(c) ? "✓ " : ""}{label(c)}
                    </label>
                  ))}
                </dd>
                <dt className="tag pt-0.5"><label htmlFor={`${id}-day`}>first day</label></dt>
                <dd className="m-0 flex flex-wrap items-center gap-2">
                  <input id={`${id}-day`} type="date" className="rounded-md border border-card-line bg-card px-2 py-1" value={day ?? preview.post_from}
                    onChange={(e) => e.target.value && setDay(e.target.value)} disabled={busy !== null} />
                  <span className="text-muted">
                    {preview.first_slot ? `first free slot ${when(preview.first_slot, zone)}` : "no free slot in the next two weeks on these channels"}
                  </span>
                </dd>
                <dt className="tag pt-0.5">pictures</dt>
                <dd className="m-0">New for every scene, drawn by {label(preview.pictures.provider)}{preview.pictures.model ? ` (${preview.pictures.model})` : ""}.</dd>
              </dl>
              <details>
                <summary className="cursor-pointer">What it does, step by step</summary>
                <ol className="mt-2 flex list-decimal flex-col gap-0.5 pl-5">{preview.makes.map((m) => <li key={m}>{m}</li>)}</ol>
              </details>
              <p id={`${id}-cost`}>
                <b>Costs at most {usd(preview.max_usd)}</b>
                {preview.buys.length ? ` (${preview.buys.map((b) => `${label(b.provider)} ${usd(b.max_usd)}`).join(", ")})` : ""}
                {typeof preview.claude_max_usd === "number" ? `, plus at most ${usd(preview.claude_max_usd)} of Claude` : ""}. Nothing is paid for before your yes in the Queue.
              </p>
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" className="btn btn-primary" aria-describedby={`${id}-cost`} disabled={busy !== null || pricing || chosen.length === 0} onClick={() => void send()}>
                  {busy === "send" ? "Sending…" : "Send to the Queue"}
                </button>
                {pricing && <span role="status" className="text-muted">Pricing again…</span>}
              </div>
            </>
          )}
        </>
      )}
      {note && !note.ok && <p role="status" className="rounded-lg border border-amber p-2">{note.text}</p>}
      {note?.ok && note.text && <p role="status" className="rounded-lg border border-amber p-2">{note.text}</p>}
    </section>
  );
}
