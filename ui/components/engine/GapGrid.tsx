"use client";

import { useState, type KeyboardEvent, type ReactNode } from "react";
import { label as nice } from "@/lib/words";
import { Tag } from "../market/bits";

export type GapCol = { id: string; label: string; locked?: boolean; note?: string | null };
export type GapSide = { main: string; detail?: string | null; items?: string[] };
export type GapCellData = { row: string; col: string; ours: GapSide | null; theirs: GapSide | null; gap: boolean; why?: string | null };

// Rows by columns, yours and theirs in each cell. A cell marked gap is outlined and carries the action passed in.
// One tab stop for the grid; the arrow keys move between cells. On a phone it scrolls sideways inside its own box.
export default function GapGrid({
  caption,
  rows,
  cols,
  cells,
  oursName = "ours",
  theirsName = "the market",
  action,
}: {
  caption: string;
  rows: string[];
  cols: GapCol[];
  cells: GapCellData[];
  oursName?: string;
  theirsName?: string;
  action?: (cell: GapCellData) => ReactNode;
}) {
  const [at, setAt] = useState<[number, number]>([0, 0]);
  const byKey = new Map(cells.map((c) => [`${c.row}\u0000${c.col}`, c]));

  const onKeyDown = (e: KeyboardEvent<HTMLTableElement>) => {
    const cell = (e.target as HTMLElement).closest<HTMLElement>("[data-cell]");
    if (!cell || e.target !== cell) return; // leave typing and buttons inside a cell alone
    const [r, c] = (cell.dataset.cell ?? "0,0").split(",").map(Number);
    const to: Record<string, [number, number]> = { ArrowRight: [r, c + 1], ArrowLeft: [r, c - 1], ArrowDown: [r + 1, c], ArrowUp: [r - 1, c], Home: [r, 0], End: [r, cols.length - 1] };
    const next = to[e.key];
    if (!next) return;
    e.preventDefault();
    const nr = Math.min(rows.length - 1, Math.max(0, next[0]));
    const nc = Math.min(cols.length - 1, Math.max(0, next[1]));
    setAt([nr, nc]);
    e.currentTarget.querySelector<HTMLElement>(`[data-cell="${nr},${nc}"]`)?.focus();
  };

  if (rows.length === 0 || cols.length === 0) {
    return <p className="rounded-xl border border-card-line bg-panel p-4 text-muted">Nothing to compare yet. The grid fills in after the first reading.</p>;
  }

  return (
    <div className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-3">
      <ul aria-label="Key" className="m-0 flex list-none flex-wrap items-center gap-x-4 gap-y-1 p-0">
        <li className="tag flex items-center gap-1.5"><span aria-hidden="true" className="h-2 w-2 rounded-full bg-accent" />{oursName}</li>
        <li className="tag flex items-center gap-1.5"><span aria-hidden="true" className="h-2 w-2 rounded-full bg-amber" />{theirsName}</li>
        <li className="tag flex items-center gap-1.5"><span aria-hidden="true" className="h-2 w-3 rounded-[3px] border border-amber" />gap</li>
      </ul>
      <div tabIndex={-1} className="relative overflow-x-auto" role="region" aria-label={caption}>
        <table role="grid" onKeyDown={onKeyDown} className="w-full min-w-[720px] border-separate border-spacing-1.5 text-left text-[13px]">
          <caption className="sr-only">{caption}</caption>
          <thead>
            <tr>
              <th scope="col" className="w-[110px]"><span className="sr-only">Row</span></th>
              {cols.map((c) => (
                <th key={c.id} scope="col" title={c.locked ? c.note ?? undefined : undefined} className={`px-2 pb-1 align-bottom font-normal ${c.locked ? "text-faint" : ""}`}>
                  <Tag className={c.locked ? "!text-faint" : ""}>
                    {c.locked ? "locked · " : ""}
                    {c.label}
                  </Tag>
                  {c.locked && c.note && <span className="mt-0.5 block text-[11px] font-normal leading-tight text-faint">{c.note}</span>}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, r) => (
              <tr key={row}>
                <th scope="row" className="pr-2 align-middle font-display text-[14px] font-semibold">{nice(row)}</th>
                {cols.map((col, c) => {
                  const cell = byKey.get(`${row}\u0000${col.id}`);
                  const active = at[0] === r && at[1] === c;
                  const summary = cell
                    ? `${nice(row)}, ${col.label}. ${oursName}: ${cell.ours?.main ?? "none"}. ${theirsName}: ${cell.theirs?.main ?? "none"}.${cell.gap ? ` Gap. ${cell.why ?? ""}` : ""}`
                    : `${nice(row)}, ${col.label}. Nothing here.`;
                  return (
                    <td
                      key={col.id}
                      role="gridcell"
                      data-cell={`${r},${c}`}
                      tabIndex={active ? 0 : -1}
                      aria-label={cell && cell.gap && action ? undefined : summary}
                      onFocus={() => setAt([r, c])}
                      className={`h-full min-w-[120px] rounded-lg border p-2 align-top ${
                        col.locked ? "border-line bg-bg/40 text-faint" : cell?.gap ? "border-amber bg-amber/10" : cell ? "border-card-line bg-card" : "border-line bg-bg/40"
                      }`}
                    >
                      {cell && !col.locked ? (
                        <div className="flex flex-col gap-1.5">
                          {cell.gap && (
                            <p className="flex items-center gap-1.5 font-mono text-[11px] font-semibold lowercase text-amber">
                              <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-amber" />
                              gap
                            </p>
                          )}
                          <Side dot="bg-accent" name={oursName} side={cell.ours} />
                          <Side dot="bg-amber" name={theirsName} side={cell.theirs} />
                          {cell.gap && cell.why && <p className="text-[12px] leading-snug text-muted">{cell.why}</p>}
                          {cell.gap && action && action(cell)}
                        </div>
                      ) : (
                        <span className="text-[12px]">{col.locked ? "Locked" : "Nothing here"}</span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Side({ dot, name, side }: { dot: string; name: string; side: GapSide | null }) {
  return (
    <div className="flex items-start gap-1.5">
      <span aria-hidden="true" className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
      <p className="min-w-0 text-[12px] leading-snug">
        <span className="sr-only">{name}: </span>
        <span className="figure text-[13px]">{side?.main ?? "none"}</span>
        {side?.detail && <span className="block text-muted">{side.detail}</span>}
        {side?.items?.map((i) => (
          <span key={i} className="block break-all text-muted">{i}</span>
        ))}
      </p>
    </div>
  );
}
