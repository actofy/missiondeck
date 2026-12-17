"use client";

import { useState } from "react";
import { compact, num, pctWhole, safeUrl, times } from "@/lib/format";
import type { Market } from "@/lib/types";
import { label } from "@/lib/words";
import { Bar, ExtLink } from "../engine/parts";
import { ChapterHead, Counter, Tag, Thumb } from "./bits";

const FIRST = 12; // accounts shown before "Show all": the table stays short enough that the parts below are still in reach
const MIX = ["var(--color-accent)", "var(--color-green)", "var(--color-amber)", "#c58cff", "#ff7a90", "#7fd6e8"];

export default function Leaderboard({ market }: { market: Market }) {
  const { totals, sources, accounts } = market;
  const best = accounts.reduce<(typeof accounts)[number] | null>((a, c) => ((c.top_share ?? -1) > (a?.top_share ?? -1) ? c : a), null);
  const live = sources.filter((s) => s.items > 0);
  const total = live.reduce((n, s) => n + s.items, 0);
  const decodedShare = totals.kept > 0 ? totals.decoded / totals.kept : 0;
  const maxVpd = Math.max(0, ...accounts.map((a) => a.median_views_per_day ?? 0));
  const [all, setAll] = useState(false);
  const listed = all ? accounts : accounts.slice(0, FIRST);

  return (
    <section id="accounts" aria-labelledby="board-title" tabIndex={-1} className="flex scroll-mt-20 flex-col gap-4">
      <ChapterHead id="board-title" eyebrow="leaderboard" title="Accounts in the market" blurb="Every account we read, ranked by reels kept, then by median outlier score." />
      <div className="grid gap-4 rounded-xl border border-card-line bg-panel p-4 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-3">
          <Tag>current read</Tag>
          <p className="font-display text-xl font-semibold leading-snug">
            {best && best.top_share !== null
              ? `${best.account} has the strongest outlier share: ${pctWhole(best.top_share)} of its reels sit in the top 10%.`
              : "No accounts to rank yet."}
          </p>
          <div className="flex flex-col gap-1.5">
            <Tag>distribution mix</Tag>
            <div role="img" aria-label={live.length ? `Share of reels by source: ${live.map((s) => `${s.label} ${num(s.items)}`).join(", ")}` : "No reels captured yet"} className="flex h-2.5 w-full overflow-hidden rounded-full bg-track">
              {live.map((s, k) => (
                <span key={s.id} style={{ width: `${((s.items / total) * 100).toFixed(2)}%`, background: MIX[k % MIX.length] }} />
              ))}
            </div>
          </div>
          <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {sources.map((s, k) => (
              <li key={s.id} className={`pill ${s.state === "locked" ? "border-dashed text-muted" : ""}`} title={s.note ?? undefined}>
                <span aria-hidden="true" className="h-2 w-2 rounded-full" style={{ background: s.state === "locked" ? "var(--color-grey-bar)" : MIX[live.findIndex((l) => l.id === s.id) % MIX.length] ?? MIX[k % MIX.length] }} />
                {s.label}
                <b className="figure font-semibold">{s.state === "locked" ? "locked" : compact(s.items)}</b>
              </li>
            ))}
          </ul>
        </div>
        <dl className="m-0 grid grid-cols-3 gap-3 self-center">
          {[
            ["kept", <Counter key="k" value={totals.kept} />],
            ["share decoded", pctWhole(decodedShare)],
            ["captured", <Counter key="c" value={totals.captured} />],
          ].map(([k, v]) => (
            <div key={String(k)} className="flex flex-col gap-1 rounded-lg border border-card-line px-3 py-3">
              <dt className="tag">{k}</dt>
              <dd className="figure m-0 text-[clamp(22px,3.6vw,34px)] leading-none">{v}</dd>
            </div>
          ))}
        </dl>
      </div>

      <div className="relative overflow-x-auto rounded-xl border border-card-line bg-panel">
        <table className="w-full min-w-[860px] border-collapse text-left text-sm">
          <caption className="sr-only">Accounts ranked by reels kept, then by median outlier score</caption>
          <thead>
            <tr className="border-b border-card-line">
              {["account", "reels", "kept", "platform", "median outlier", "top 10% share", "median views a day", "reels"].map((h, k) => (
                <th key={h + k} scope="col" className="tag px-3 py-2.5 font-normal">
                  {k === 7 ? <span className="sr-only">previews</span> : h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {accounts.length === 0 && (
              <tr>
                <td colSpan={8} className="px-3 py-6 text-muted">No accounts yet. They appear after the first run.</td>
              </tr>
            )}
            {listed.map((a) => {
              const url = safeUrl(a.url);
              return (
                <tr key={`${a.platform}:${a.account}`} className="border-b border-line last:border-0">
                  <td className="max-w-[220px] px-3 py-2.5 font-medium">
                    {url ? (
                      <ExtLink href={url}>{a.account}</ExtLink>
                    ) : (
                      a.account
                    )}
                    {a.subs !== null && <span className="block text-[12px] font-normal text-muted">{compact(a.subs)} followers</span>}
                  </td>
                  <td className="figure px-3 py-2.5">{num(a.items)}</td>
                  <td className="figure px-3 py-2.5">{num(a.kept)}</td>
                  <td className="px-3 py-2.5">{label(a.platform)}</td>
                  <td className="figure px-3 py-2.5">{a.median_outlier !== null ? times(a.median_outlier) : "Unknown"}</td>
                  <td className="px-3 py-2.5">
                    {a.top_share !== null ? (
                      <span className="flex items-center gap-2">
                        <Bar value={a.top_share} max={1} color="var(--color-ink)" />
                        <span className="figure w-10 text-right text-[12px]">{pctWhole(a.top_share)}</span>
                      </span>
                    ) : (
                      "Unknown"
                    )}
                  </td>
                  <td className="px-3 py-2.5">
                    {a.median_views_per_day !== null ? (
                      <span className="flex items-center gap-2">
                        <Bar value={a.median_views_per_day} max={maxVpd} color="var(--color-nav)" />
                        <span className="figure w-12 text-right text-[12px]">{compact(a.median_views_per_day)}</span>
                      </span>
                    ) : (
                      "Unknown"
                    )}
                  </td>
                  <td className="px-3 py-2.5">
                    <span className="flex gap-1">
                      {a.thumbs.slice(0, 6).map((t, k) => (
                        <Thumb key={`${t}${k}`} src={t} size={[26, 34]} className="rounded-[3px]" />
                      ))}
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {accounts.length > FIRST && (
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" className="btn bg-bg" aria-expanded={all} onClick={() => setAll(!all)}>
            {all ? `Show the first ${FIRST}` : `Show all ${num(accounts.length)} accounts`}
          </button>
          {!all && <span className="text-sm text-muted">{num(accounts.length - FIRST)} more below the first {FIRST}.</span>}
        </div>
      )}
    </section>
  );
}
