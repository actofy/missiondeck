"use client";

import { useState } from "react";
import { usd } from "@/lib/format";
import type { Placed } from "@/lib/queue";
import ConfirmDialog from "../ConfirmDialog";

// A card stopped at its Claude limit. Resume never gives it more money: the owner raises its limit here, on purpose, and sees what it has spent.
export default function RaiseLimit({ placed, busy, send }: { placed: Placed; busy: boolean; send: (op: "raise_limit", payload: object, done: () => string) => Promise<boolean> }) {
  const { card } = placed;
  const now = card.quote?.claude_max_usd ?? card.run?.claude_max_usd ?? 0;
  const spent = card.spent_usd ?? 0;
  const [to, setTo] = useState(String(Math.min(20, Math.ceil(now + 1))));
  const [ask, setAsk] = useState(false);
  const value = Number(to);
  const ok = Number.isFinite(value) && value > now && value <= 20;
  return (
    <div className="grid gap-2">
      <p>This card has spent {usd(spent)} of its {usd(now)} Claude limit. Resume does not give it more. To go on, raise its limit on purpose.</p>
      <label>New limit in dollars (up to $20)
        <input type="number" min={0.01} max={20} step={0.01} value={to} onChange={(e) => setTo(e.target.value)} />
      </label>
      <div className="row"><button type="button" className="qbtn primary" disabled={busy || !ok} onClick={() => setAsk(true)}>Raise the limit</button></div>
      {ask && (
        <ConfirmDialog title="Raise this card's Claude limit?" confirmLabel={`Yes, raise it to ${usd(value)}`} busy={busy}
          onConfirm={async () => { await send("raise_limit", { to_usd: value }, () => `Limit raised to ${usd(value)}. The card goes on.`); setAsk(false); }}
          onCancel={() => setAsk(false)}>
          <p>It has spent {usd(spent)} so far. The new limit of {usd(value)} lets it spend up to {usd(Math.max(0, value - spent))} more. This is noted in the card&apos;s record as your decision.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}
