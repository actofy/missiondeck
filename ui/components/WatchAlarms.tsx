"use client";

import Link from "next/link";
import { plural, usd } from "@/lib/format";
import { useQuote } from "@/lib/quote";
import type { Alarm } from "@/lib/types";
import { StatusLine } from "./engine/parts";

type Quote = { title: string; max_usd: number; what?: string; cost_note?: string };
const MADE = "The card is in the Queue, waiting for your yes. Nothing posts until you give it.";

// The red line at the top of Today: one row per alarm that is on, each with its action. Restart posting shows its price first, then needs a second press.
export default function WatchAlarms({ alarms, app }: { alarms: Alarm[]; app: string }) {
  const { quote, busy, note, ask, accept, drop } = useQuote<Quote>();
  if (alarms.length === 0) return null;
  const restart = () => ask("restart_posting", "-", { app }, (d) => (d.quoted ? (d as unknown as Quote) : null), () => MADE);

  return (
    <section role="alert" aria-label="Alarms" className="span-all flex flex-col gap-3 rounded-xl border border-red bg-card p-4">
      <h2 className="heading text-red">{plural(alarms.length, "alarm")} {alarms.length === 1 ? "is" : "are"} on</h2>
      <ul className="m-0 flex list-none flex-col gap-3 p-0">
        {alarms.map((a) => (
          <li key={a.key} className="flex flex-col gap-1 border-t border-line pt-3 first:border-0 first:pt-0">
            <p><strong>{a.title}.</strong> {a.text}</p>
            {a.action.href ? <Link className="w-fit" href={a.action.href}>{a.action.label}</Link>
              : a.action.op === "restart_posting" ? (
                <button type="button" className="btn w-fit bg-bg" disabled={!app || busy !== null} onClick={() => void restart()}>{busy === "ask" ? "Pricing…" : a.action.label}</button>
              ) : null}
          </li>
        ))}
      </ul>
      {quote && (
        <div className="flex flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
          <p><strong>{quote.title}</strong></p>
          {quote.what && <p>{quote.what}</p>}
          <p>Price to make the card: up to {usd(quote.max_usd)}. {quote.cost_note}</p>
          <div className="flex gap-2">
            <button type="button" className="btn" disabled={busy !== null} onClick={() => void accept("restart_posting", "-", { app, accept_usd: quote.max_usd }, () => MADE)}>{busy === "go" ? "Making…" : `Make the card (up to ${usd(quote.max_usd)})`}</button>
            <button type="button" className="btn bg-bg" onClick={drop}>Not now</button>
          </div>
        </div>
      )}
      <StatusLine note={note} />
    </section>
  );
}
