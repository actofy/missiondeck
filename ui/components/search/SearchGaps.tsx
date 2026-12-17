"use client";

import { useMemo, useState } from "react";
import { useAction } from "@/lib/act-client";
import { pctWhole, plural, usd } from "@/lib/format";
import type { Search } from "@/lib/types";
import { label } from "@/lib/words";
import GapGrid, { type GapCellData } from "../engine/GapGrid";
import { QueueLink } from "../engine/parts";

type Result = { cards: { id?: string; title: string }[]; held: { title: string; reason: string }[] };

export default function SearchGaps({ search, app }: { search: Search; app: string }) {
  const { matrix, sources } = search;
  const { busy, note, run } = useAction();
  const [res, setRes] = useState<Result | null>(null);

  const cells: GapCellData[] = useMemo(
    () =>
      matrix.cells.map((c) => {
        const [first, ...rest] = c.theirs;
        const share = (t: { domain: string; share: number }) => `${t.domain} ${pctWhole(t.share)}`;
        return {
          row: c.group,
          col: c.surface,
          gap: c.gap === true,
          why: c.gap && first ? `Only ${pctWhole(c.ours)} of answers name us, while ${first.domain} is in ${pctWhole(first.share)}.` : null,
          ours: { main: `${pctWhole(c.ours)} name us`, detail: plural(c.questions, "question") },
          theirs: first ? { main: share(first), items: rest.map(share) } : { main: "no domain cited" },
        };
      }),
    [matrix.cells],
  );

  const propose = () => {
    setRes(null);
    return run("propose", "search_propose", "-", { app }, (d) => {
      const cards = Array.isArray(d.cards) ? (d.cards as { id?: string; title?: string }[]).map((c) => ({ id: c.id, title: c.title ?? "A card" })) : [];
      const held = Array.isArray(d.held) ? (d.held as { title?: string; reason?: string }[]).map((h) => ({ title: h.title ?? "A card", reason: h.reason ?? "No reason was given." })) : [];
      const cost = typeof d.usd === "number" ? ` It cost ${usd(d.usd)}.` : "";
      setRes({ cards, held });
      return cards.length ? `The planner made ${plural(cards.length, "card")}${held.length ? ` and held ${held.length}` : ""}.${cost}` : `The planner made no cards.${cost}`;
    });
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3 rounded-xl border border-card-line bg-panel p-3">
        <button type="button" className="btn bg-card" disabled={!app || busy !== null} aria-describedby="propose-cost propose-note" onClick={() => void propose()}>
          {busy !== null ? "Planning…" : "Let the planner pick cards (a model call, about $0.40)"}
        </button>
        <p id="propose-cost" className="min-w-0 flex-1 text-[13px] text-muted">This makes one Claude call and at most two cards. Each card still waits in the Queue for your answer.</p>
      </div>
      <div id="propose-note" role="status" className="text-sm">
        {note?.text && (
          <div className={`flex flex-col gap-2 rounded-lg border bg-bg p-3 ${note.ok ? "border-green" : "border-amber"}`}>
            <p>
              {note.text} {res && res.cards.length > 0 && <QueueLink>Open the Queue to answer {res.cards.length === 1 ? "it" : "them"}.</QueueLink>}
            </p>
            {res && res.cards.length > 0 && (
              <ul className="m-0 list-disc pl-5">
                {res.cards.map((c, k) => (
                  <li key={`${c.id}${k}`}>Made: {c.title}</li>
                ))}
              </ul>
            )}
            {res && res.held.length > 0 && (
              <ul className="m-0 list-disc pl-5 text-muted">
                {res.held.map((h, k) => (
                  <li key={k}>
                    Held: {h.title}. {h.reason}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
      <GapGrid
        caption="Question groups by where people ask: how often answers name us, and which domains they cite instead"
        rows={matrix.rows}
        cols={matrix.cols.map((c) => ({ id: c.id, label: c.label || label(c.id), locked: c.state === "locked", note: sources.find((s) => s.id === c.id)?.note ?? null }))}
        cells={cells}
        oursName="ours"
        theirsName="most cited"
      />
    </div>
  );
}
