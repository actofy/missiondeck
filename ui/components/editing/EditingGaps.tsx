"use client";

import { useMemo, useState } from "react";
import { pctWhole, plural, times } from "@/lib/format";
import type { Editing } from "@/lib/types";
import { label } from "@/lib/words";
import GapGrid, { type GapCellData } from "../engine/GapGrid";
import MakeReel from "../market/MakeReel";

export default function EditingGaps({ ed, app }: { ed: Editing; app: string }) {
  const { matrix } = ed;
  const [picked, setPicked] = useState<GapCellData | null>(null);

  const cells: GapCellData[] = useMemo(
    () =>
      matrix.cells.map((c) => ({
        row: c.hook_type,
        col: c.format,
        gap: c.gap === true,
        why: c.why,
        ours: {
          main: c.ours.posts === 0 ? "none posted" : plural(c.ours.posts, "post"),
          detail: c.ours.median_hold !== null && c.ours.median_hold !== undefined ? `${pctWhole(c.ours.median_hold)} median hold` : c.ours.posts > 0 ? "hold not measured yet" : null,
        },
        theirs: {
          main: plural(c.market.reels, "reel"),
          detail: `${plural(c.market.accounts, "account")}${c.market.median_outlier !== null && c.market.median_outlier !== undefined ? ` · ${times(c.market.median_outlier)} median outlier` : ""}`,
        },
      })),
    [matrix.cells],
  );

  return (
    <div className="flex flex-col gap-3">
      <GapGrid
        caption="Hook types by format: what we have posted against what the market's outliers use"
        rows={matrix.rows}
        cols={matrix.cols.map((c) => ({ id: c, label: label(c) }))}
        cells={cells}
        oursName="ours"
        theirsName="the market"
        action={(cell) => {
          const on = picked?.row === cell.row && picked?.col === cell.col;
          return (
            <button type="button" className={`btn !min-h-9 w-fit text-[12px] ${on ? "border-accent bg-card" : "bg-bg"}`} disabled={!app} aria-pressed={on} aria-controls="make-gap"
              onClick={() => { setPicked(on ? null : cell); if (!on) requestAnimationFrame(() => document.getElementById("make-gap")?.scrollIntoView({ block: "nearest", behavior: "smooth" })); }}>
              Make a new reel
              <span className="sr-only"> for {label(cell.row)} in {label(cell.col)}</span>
            </button>
          );
        }}
      />
      {matrix.note && <p className="text-[12px] text-muted">{matrix.note}</p>}
      {picked && (
        <MakeReel key={`${picked.row}:${picked.col}`} app={app} kind="gap" refId={`${picked.row}:${picked.col}`} what={`${label(picked.row)} in ${label(picked.col)}`}
          startOpen onClose={() => setPicked(null)} />
      )}
    </div>
  );
}
