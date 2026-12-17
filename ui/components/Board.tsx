"use client";

import { useEngine } from "@/lib/engine";
import { cap, num, pct, plural, tidy, when } from "@/lib/format";
import type { Board as BoardData, BoardItem } from "@/lib/types";

type Key = "written" | "stitched" | "checked" | "complete" | "posted" | "measured";
const COLUMNS: { key: Key; title: string; empty: string }[] = [
  { key: "written", title: "Written", empty: "Videos whose words are written and that are not stitched yet appear here." },
  { key: "stitched", title: "Stitched", empty: "Videos that are rendered and waiting for their check appear here." },
  { key: "checked", title: "Checked", empty: "Videos that passed their check and are not booked yet appear here. A held one says why." },
  { key: "complete", title: "Complete", empty: "Finished videos wait here for their slot on every channel." },
  { key: "posted", title: "Posted", empty: "Posts that went out appear here, one per channel." },
  { key: "measured", title: "Measured", empty: "Posts that have views appear here." },
];

const mono = "font-mono text-[11px] uppercase tracking-[0.08em]";
const inner = "rounded-lg border border-card-line bg-bg p-2.5 text-sm";

function Facts({ item }: { item: BoardItem }) {
  const bits = [item.book_name, item.format && cap(item.format.replace(/_/g, " ")), item.length_s ? `${Math.round(item.length_s)} s` : null].filter(Boolean);
  return (
    <>
      <span className="line-clamp-3 font-medium">{cap(tidy(item.line ?? "Untitled"))}</span>
      {bits.length > 0 && <span className="mt-0.5 block text-[13px] text-muted">{bits.join(" · ")}</span>}
      {item.parts.length > 0 && (
        <span className="mt-0.5 block text-[13px] text-muted">
          Parts: {item.parts.map((p) => `${cap(p.kind)} “${p.text.length > 40 ? `${p.text.slice(0, 39)}…` : p.text}”`).join(", ")}
        </span>
      )}
    </>
  );
}

function Note({ item, column, tz }: { item: BoardItem; column: Key; tz: string }) {
  if (item.reason) return <span className="mt-1 block text-[13px] text-amber">{item.held ? "Held: " : "Stopped: "}{item.reason}</span>;
  if (column === "checked") return <span className="mt-1 block text-[13px] text-green">Passed its check, not booked yet</span>;
  if (column === "complete" && item.channels?.length)
    return <span className="mt-1 block text-[13px] text-muted">{item.channels.map((c) => `${c.channel_name} ${when(c.at, tz)}`).join("; ")}</span>;
  if (column === "posted" || column === "measured") {
    const at = item.at ? ` · ${when(item.at, tz)}` : "";
    const result = item.views === null || item.views === undefined ? "No results yet" : `${plural(item.views, "view")}${item.watch_ratio != null ? `, ${pct(item.watch_ratio)} watched` : ""}`;
    return <span className="mt-1 block text-[13px] text-muted">{item.channel_name}{at}<br />{result}</span>;
  }
  return null;
}

function Column({ title, count, empty, accent, children }: { title: string; count: number; empty: string; accent?: boolean; children: React.ReactNode }) {
  return (
    <section aria-label={title} className={`flex min-w-0 flex-[1_1_190px] flex-col gap-2.5 rounded-xl border bg-card p-3.5 ${accent ? "border-accent" : "border-card-line"}`}>
      <div className="flex items-baseline justify-between">
        <h3 className={`${mono} ${accent ? "text-accent" : "text-muted"}`}>{title}</h3>
        <span className="figure">{num(count)}</span>
      </div>
      {count === 0 ? <p className={`${inner} border-dashed border-ctrl-line text-[13px] text-muted`}>{empty}</p> : children}
    </section>
  );
}

export default function Board() {
  const { data } = useEngine();
  const b: BoardData | undefined = data.board;
  if (!b) return null;
  const { parts, ad_candidate: ad } = b;
  return (
    <section aria-labelledby="board" className="flex flex-col gap-3.5 4xl:col-span-2">
      <div className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <h2 id="board" className="heading">Every reel, by stage</h2>
        <p className="reading text-sm text-muted">A video moves right by itself when it passes a step. It stops where it needs you. Each column shows its {b.cap} newest.</p>
      </div>
      <div className="flex flex-wrap items-start gap-3">
        <Column title="Parts" count={parts.opening + parts.story + parts.ending} empty="Parts are stored with cc parts import.">
          <p className={inner}>
            {num(parts.opening)} openings
            <span className="block text-[13px] text-muted">{num(parts.story)} stories, {num(parts.ending)} endings</span>
          </p>
        </Column>
        {COLUMNS.map((c) => (
          <Column key={c.key} title={c.title} count={b[c.key].total} empty={c.empty} accent={c.key === "complete"}>
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {b[c.key].items.map((item) => (
                <li key={item.post_id ?? item.id} className={inner}>
                  <Facts item={item} />
                  <Note item={item} column={c.key} tz={b.timezone} />
                </li>
              ))}
            </ul>
          </Column>
        ))}
        <Column title="Ad candidate" count={ad.total} empty={`Winners are drafted as paused ads. Spending stays locked${ad.gate_open ? "" : ad.gate ? ` until ${num(ad.gate.need)} trial starts (${num(ad.gate.have)} so far)` : ""}.`}>
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {ad.items.map((d) => (
              <li key={d.id} className={inner}>
                <span className="line-clamp-3 font-medium">{cap(tidy(d.line))}</span>
                <span className="mt-1 block text-[13px] text-muted">Paused draft. {ad.gate_open ? "The paid-ads gate is open." : "The paid-ads gate is closed."}</span>
              </li>
            ))}
          </ul>
        </Column>
      </div>
    </section>
  );
}
