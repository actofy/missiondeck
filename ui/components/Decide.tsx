"use client";

import { useState } from "react";
import { useAction, type Op } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import type { Card } from "@/lib/types";
import { isDecision, yesCovers } from "@/lib/words";
import ConfirmDialog from "./ConfirmDialog";
import DecisionWork from "./queue/DecisionWork";

const input = "min-h-11 w-full rounded-lg border border-ctrl-line bg-bg px-3 text-ink";

// variant "q": the Queue panel's own look (its buttons are .qbtn, inside the .qx scope).
export default function Decide({ card, onDone, yesLabel = "Yes", blockedWhy, variant }: { card: Card; onDone: (text: string) => void; yesLabel?: string; blockedWhy?: string | null; variant?: "q" }) {
  const q = variant === "q";
  const PRIMARY = q ? "qbtn primary big" : "btn btn-primary";
  const PLAIN = q ? "qbtn" : "btn bg-bg";
  const { busy: sending, note, run: send } = useAction({ onDone });
  const busy = sending !== null;
  const error = note && !note.ok ? note.text : null;
  const run = (op: Op, id: string, payload: object, done: (d: Record<string, unknown>) => string) => send(op, op, id, payload, done);
  const [mode, setMode] = useState<"no" | "tweak" | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [reason, setReason] = useState("");
  const decision = isDecision(card) && card.steps.length === 0;
  const app = useEngine().data.flow?.app ?? "";
  const base = { sig: card.signature };

  const yes = async () => {
    await run("decide", card.id, { ...base, action: "yes" }, (d) =>
      typeof d.problem === "string" ? `Yes recorded, but it did not start: ${d.problem}`
        : d.status === "paused" ? `Yes recorded. It is paused: ${d.reason ?? "no reason given"}`
        : `Approved. Follow “${card.title}” in Live to see when the worker starts.`);
    setConfirm(false);
  };

  return (
    <div className="flex flex-col gap-3">
      {decision && <DecisionWork key={card.id} id={card.id} app={app} onDone={onDone} />}
      <div className={q ? "row" : "flex flex-wrap gap-3"}>
        {!decision && <button type="button" className={PRIMARY} disabled={busy || !!blockedWhy} aria-describedby={blockedWhy ? "yes-blocked" : undefined} onClick={() => setConfirm(true)}>
          {yesLabel}
        </button>}
        {!decision && (
          <button type="button" className={PLAIN} aria-expanded={mode === "tweak"} onClick={() => setMode(mode === "tweak" ? null : "tweak")}>
            Tweak
          </button>
        )}
        <button type="button" className={PLAIN} aria-expanded={mode === "no"} onClick={() => setMode(mode === "no" ? null : "no")}>
          No
        </button>
        {card.later ? (
          <button type="button" className={PLAIN} disabled={busy} onClick={() => run("decide", card.id, { ...base, action: "back" }, () => "Back in the queue.")}>
            Bring it back
          </button>
        ) : (
          <button type="button" className={PLAIN} disabled={busy} onClick={() => run("decide", card.id, { ...base, action: "later" }, () => "Set aside. It is listed under Set aside, and it comes back tomorrow.")}>
            Later
          </button>
        )}
      </div>

      {blockedWhy && <p id="yes-blocked" className="rounded-lg border border-amber bg-bg p-3 text-sm">It cannot start yet: {blockedWhy}</p>}

      {mode === "no" && (
        <form
          className="flex flex-col gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void run("decide", card.id, { ...base, action: "no", reason }, () => "Declined. Your reason is recorded.");
          }}
        >
          <label className="flex flex-col gap-1">
            <span className="text-sm text-muted">Why not? A few words (required).</span>
            <input className={input} value={reason} onChange={(e) => setReason(e.target.value)} required maxLength={300} />
          </label>
          <div>
            <button className={PLAIN} disabled={busy || !reason.trim()}>
              Send No
            </button>
          </div>
        </form>
      )}

      {mode === "tweak" && <TweakForm card={card} busy={busy} onSend={(payload) => run("tweak", card.id, payload, () => "A new card was made with your changes. It needs its own Yes; the old one is declined.")} />}

      {error && (
        <p role="alert" className="rounded-lg border border-amber bg-bg p-3 text-sm">
          {error}
        </p>
      )}

      {confirm && (
        <ConfirmDialog title={decision ? "Answer Yes?" : "Say Yes to this card?"} confirmLabel="Yes, go ahead" busy={busy} onConfirm={yes} onCancel={() => setConfirm(false)}>
          <p className="font-medium">{card.question ?? card.result ?? card.title}</p>
          <p className="text-sm text-muted">This Yes covers:</p>
          <ul className="m-0 flex list-disc flex-col gap-1.5 pl-5">
            {yesCovers(card).map((t, i) => (
              <li key={i}>{t}</li>
            ))}
          </ul>
          <p className="text-sm text-muted">The Yes is for exactly this card. If the card changes before it arrives, the engine refuses it.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

export function TweakForm({ card, busy, onSend }: { card: Card; busy: boolean; onSend: (payload: object) => void }) {
  const [perDay, setPerDay] = useState(String(card.publishes[0]?.count ?? 1));
  const [days, setDays] = useState(String(card.days));
  const [channels, setChannels] = useState(card.publishes.map((p) => p.channel).join(", "));
  const [buys, setBuys] = useState(card.costs.buys.map((b) => String(b.max_usd)));
  const [first, setFirst] = useState(card.show_me_first);

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        onSend({ ...(channels.trim() ? { per_day: Number(perDay), channels } : {}), days: Number(days), show_me_first: first, ...(buys.length ? { buy_max: buys.map(Number) } : {}) });
      }}
    >
      <p className="text-sm text-muted">Changing anything makes a new card that needs its own Yes.</p>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1"><span className="text-sm">Per day</span><input className={input} type="number" min={1} max={50} step={1} value={perDay} onChange={(e) => setPerDay(e.target.value)} required /></label>
        <label className="flex flex-col gap-1"><span className="text-sm">Days</span><input className={input} type="number" min={1} max={14} step={1} value={days} onChange={(e) => setDays(e.target.value)} required /></label>
        <label className="flex flex-col gap-1 sm:col-span-2"><span className="text-sm">Channels, comma separated</span><input className={input} value={channels} onChange={(e) => setChannels(e.target.value)} pattern="[A-Za-z0-9_, \-]*" /></label>
        {card.costs.buys.map((b, i) => (
          <label key={i} className="flex flex-col gap-1">
            <span className="text-sm">Most to spend on {b.what} (USD)</span>
            <input className={input} type="number" min={0} step={0.01} value={buys[i]} onChange={(e) => setBuys(buys.map((v, j) => (j === i ? e.target.value : v)))} required />
          </label>
        ))}
      </div>
      <label className="flex min-h-11 items-center gap-2"><input type="checkbox" className="size-5" checked={first} onChange={(e) => setFirst(e.target.checked)} />Show me the finished reels first</label>
      <div>
        <button className="btn btn-primary" disabled={busy}>Make a new card</button>
      </div>
    </form>
  );
}
