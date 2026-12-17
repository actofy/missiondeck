"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useEngine } from "@/lib/engine";
import { cap, num, plural, usd } from "@/lib/format";
import { useQuote } from "@/lib/quote";
import { criticNote, label } from "@/lib/words";
import { FIELD, StatusLine } from "./engine/parts";

const field = `${FIELD} w-full min-w-0`;

type Quote = { key: string; text: string; usd: number | null };

export default function StudioSection() {
  const { data, failed } = useEngine();
  const { quote, busy, note, ask, accept } = useQuote<Quote>();
  const s = data.studio;
  const [engine, setEngine] = useState("");
  const [style, setStyle] = useState("");
  const [picked, setPicked] = useState<string[] | null>(null);
  const [count, setCount] = useState(1);
  const [focus, setFocus] = useState("");

  const engines = useMemo(() => (Array.isArray(s?.engines) ? s.engines : []), [s]);
  const styles = useMemo(() => (Array.isArray(s?.archetypes) ? s.archetypes : []), [s]);
  // The engine sends each channel as {id, label}; a bare name is accepted too.
  const channels = useMemo(() => (Array.isArray(s?.channels) ? s.channels.map((c) => (typeof c === "string" ? c : c.id)) : []), [s]);
  const cards = Array.isArray(s?.cards) ? s.cards : [];
  const max = Math.max(1, Math.min(6, s?.propose?.max_count ?? 3));

  if (!s) {
    return (
      <section aria-labelledby="studio-title" className="card min-w-0 gap-3 p-6">
        <h2 id="studio-title" className="heading">Studio: person-to-camera and hybrid reels</h2>
        <p className="text-muted">{failed ? "The studio's data is not available yet." : "Loading the studio…"}</p>
      </section>
    );
  }

  const engineId = engines.find((e) => e.id === engine && e.ready)?.id ?? engines.find((e) => e.ready)?.id ?? "";
  const styleId = styles.some((a) => a.id === style) ? style : (styles[0]?.id ?? "auto");
  const chosen = (picked ?? channels.slice(0, 1)).filter((c) => channels.includes(c));
  const n = Math.min(max, Math.max(1, count));
  const choice = JSON.stringify([engineId, styleId, chosen, n, focus.trim()]);
  const ready = engineId !== "" && chosen.length > 0;
  const quoted = quote?.key === choice;

  const body = (confirm: boolean) => ({ app: s.app, channels: chosen, engine: engineId, archetype: styleId, count: n, focus: focus.trim(), confirm });

  const getPrice = () =>
    ask("studio_propose", "-", body(false), (d) => {
      const worst = typeof d.worst_case_usd === "number" ? d.worst_case_usd : null;
      const text = typeof d.reason === "string" && d.reason ? d.reason : worst !== null ? `At most ${usd(worst)}.` : "The engine gave no price.";
      return { key: choice, text, usd: worst };
    }, () => "");

  const make = () =>
    accept("studio_propose", "-", body(true), (d) => {
      const made = Array.isArray(d.cards) ? d.cards.length : 0;
      const cost = typeof d.cost_usd === "number" ? ` It cost ${usd(d.cost_usd)}.` : "";
      return `${plural(made, "card")} ${made === 1 ? "is" : "are"} waiting in the Queue for your yes.${cost}${criticNote(d)}`;
    });

  return (
    <section aria-labelledby="studio-title" className="card min-w-0 gap-5 p-6">
      <div className="flex flex-col gap-1">
        <h2 id="studio-title" className="heading">Studio: person-to-camera and hybrid reels</h2>
        <p className="reading text-muted">Pick a way to make the video, see the price, then make cards. Cards wait in the Queue for a yes; nothing is rendered or posted before that.</p>
      </div>

      {engines.length === 0 ? (
        <p className="text-muted">No video engines are listed.</p>
      ) : (
        <ul className="cards m-0 list-none gap-3 p-0 [--card-min:18rem]">
          {engines.map((e) => (
            <li key={e.id} className="flex flex-col gap-1.5 rounded-lg border border-card-line bg-bg p-4">
              <div className="flex items-start justify-between gap-2">
                <b className="font-display text-base font-semibold">{e.label}</b>
                <span className={`pill shrink-0 ${e.ready ? "border-green text-green" : "border-amber text-amber"}`}>
                  {e.ready ? "Ready" : `Needs ${e.missing_keys.length ? e.missing_keys.join(", ") : "setup"}`}
                </span>
              </div>
              <p className="text-sm">{e.what}</p>
              <p className="text-sm text-muted">{e.price || (e.usd_per_reel !== null ? `About ${usd(e.usd_per_reel)} a reel` : "Price not known")}</p>
            </li>
          ))}
        </ul>
      )}

      <form className="flex flex-col gap-4 border-t border-line pt-5" onSubmit={(e) => e.preventDefault()}>
        <div className="grid gap-3 md:grid-cols-2">
          <label className="flex flex-col gap-1 text-sm">
            <span className="tag">engine</span>
            <select className={field} value={engineId} onChange={(e) => setEngine(e.target.value)} disabled={!engines.some((e) => e.ready)}>
              {engines.map((e) => (
                <option key={e.id} value={e.id} disabled={!e.ready}>
                  {e.label}{e.ready ? "" : ` (needs ${e.missing_keys.join(", ") || "setup"})`}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="tag">style</span>
            <select className={field} value={styleId} onChange={(e) => setStyle(e.target.value)}>
              {styles.length === 0 && <option value="auto">Let the strategist choose</option>}
              {styles.map((a) => <option key={a.id} value={a.id}>{a.label}</option>)}
            </select>
          </label>
        </div>
        <fieldset className="m-0 flex flex-wrap gap-x-5 gap-y-1 border-0 p-0">
          <legend className="tag mb-1 p-0">channels</legend>
          {channels.map((c) => (
            <label key={c} className="flex min-h-11 items-center gap-2">
              <input type="checkbox" className="h-4 w-4" checked={chosen.includes(c)} onChange={(e) => setPicked(e.target.checked ? [...chosen, c] : chosen.filter((x) => x !== c))} />
              {label(c)}
            </label>
          ))}
        </fieldset>
        <div className="grid gap-3 md:grid-cols-[140px_1fr]">
          <label className="flex flex-col gap-1 text-sm">
            <span className="tag">how many (1 to {max})</span>
            <input type="number" min={1} max={max} step={1} className={field} value={n} onChange={(e) => setCount(Math.round(Number(e.target.value)) || 1)} />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="tag">focus, optional</span>
            <input type="text" maxLength={200} className={field} value={focus} onChange={(e) => setFocus(e.target.value)} placeholder="For example: one idea from a single chapter" />
          </label>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn bg-bg" disabled={!ready || busy !== null} onClick={() => void getPrice()}>
            {busy === "ask" ? "Getting the price…" : "Get the price"}
          </button>
          <button type="button" className="btn bg-card" disabled={!ready || !quoted || busy !== null} aria-describedby="studio-make-note" onClick={() => void make()}>
            {busy === "go" ? "Making the cards…" : "Make the cards"}
          </button>
          <span id="studio-make-note" className="text-sm text-muted">{quoted ? "The price is for these choices." : "Get the price first; change a choice and it needs checking again."}</span>
        </div>
        {quote && quoted && <p role="status" className="rounded-lg border border-card-line bg-bg p-3 text-sm">{quote.text}</p>}
        <StatusLine note={note} />
      </form>

      <div className="flex flex-col gap-2 border-t border-line pt-4">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="tag">studio cards waiting or running · {num(cards.length)}</h3>
          <Link href="/queue" className="text-sm">Open the Queue</Link>
        </div>
        {cards.length === 0 ? (
          <p className="text-muted">No studio cards are waiting.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {cards.map((c) => (
              <li key={c.id} className="flex flex-wrap items-baseline justify-between gap-2 rounded-lg border border-card-line bg-bg px-3 py-2">
                <span>{c.title}</span>
                <span className="tag">{cap(c.status.replace(/_/g, " "))}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  );
}
