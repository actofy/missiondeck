"use client";

import { compact, day, num, safeUrl, times } from "@/lib/format";
import { readout, VERDICT } from "@/lib/market";
import type { MarketItem } from "@/lib/types";
import { label } from "@/lib/words";
import { ExtLink } from "../engine/parts";
import { Tag, Thumb } from "./bits";
import MakeReel from "./MakeReel";

const ROWS: [string, (d: NonNullable<MarketItem["dna"]>) => string | null][] = [
  ["opening", (d) => d.opening],
  ["on screen", (d) => d.on_screen],
  ["visual", (d) => d.visual],
  ["hook type", (d) => d.hook_type],
  ["format", (d) => d.format],
  ["beats", (d) => (d.beats.length ? d.beats.join(" → ") : null)],
  ["ask", (d) => d.ask],
];

export default function InsideReel({ item, position, total, app }: { item: MarketItem | null; position: number; total: number; app: string }) {
  if (!item) {
    return (
      <section aria-label="Inside the reel" className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
        <Tag>inside the reel</Tag>
        <p className="text-muted">Pick a reel on the map to see what is inside it.</p>
      </section>
    );
  }
  const v = VERDICT[item.verdict] ?? VERDICT.ordinary;
  const link = safeUrl(item.url);
  const posted = item.posted_at ? `posted ${day(item.posted_at)}` : null;
  const meta = [posted, item.length_s !== null ? `${Math.round(item.length_s)}s` : null, label(item.platform)].filter(Boolean).join(" · ");
  const d = item.dna;
  return (
    <section aria-label="Inside the reel" tabIndex={0} className="flex min-w-0 flex-col gap-3 rounded-xl border border-card-line bg-panel p-4 lg:max-h-[calc(var(--map-h)+6rem)] lg:overflow-y-auto">
      <div className="flex items-baseline justify-between gap-2">
        <Tag>inside the reel</Tag>
        <Tag>
          #{position} of {num(total)}
        </Tag>
      </div>
      <div key={item.id} className="flex flex-col gap-3">
        <div className="flex gap-3">
          <Thumb src={item.thumb} size={[72, 96]} className="rounded-md border border-card-line" />
          <div className="flex min-w-0 flex-col gap-1.5">
            <p className="font-display text-lg font-semibold leading-tight">{item.account}</p>
            <p className="tag">{meta}</p>
            <div className="flex flex-wrap gap-1.5">
              <span className="pill">{label(item.platform)}</span>
              <span className="pill">{item.kind === "ad" ? "Ad" : "Organic"}</span>
              {item.query && <span className="pill">Search: {item.query}</span>}
            </div>
          </div>
        </div>

        <h3 className="font-display text-xl font-semibold leading-snug">{item.title}</h3>

        <dl className="m-0 grid grid-cols-3 divide-x divide-card-line rounded-lg border border-card-line">
          {[
            ["in search", item.rank !== null ? `#${item.rank}` : "Unknown"],
            ["days old", item.age_days !== null ? num(Math.round(item.age_days)) : "Unknown"],
            ["views a day", item.views_per_day !== null ? compact(item.views_per_day) : "Unknown"],
          ].map(([k, val]) => (
            <div key={k} className="flex flex-col gap-0.5 px-3 py-2">
              <dt className="tag">{k}</dt>
              <dd className="figure m-0 text-base">{val}</dd>
            </div>
          ))}
        </dl>

        <div className="flex flex-wrap gap-1.5">
          {item.top_pct !== null && item.query && (
            <span className="rounded-md border border-amber/60 bg-amber/10 px-2 py-0.5 font-mono text-[12px] text-amber">
              top {Math.max(1, Math.round(item.top_pct * 100))}% of &lsquo;{item.query}&rsquo;
            </span>
          )}
          {item.outlier !== null && <span className="rounded-md border border-accent/50 bg-accent/10 px-2 py-0.5 font-mono text-[12px] text-link">{times(item.outlier)} the account&apos;s usual views</span>}
        </div>

        <div className="flex flex-col gap-2 border-t border-card-line pt-3">
          <div className="flex items-baseline justify-between gap-2">
            <Tag>evidence readout</Tag>
            <span className={`font-mono text-[12px] font-medium lowercase ${v.cls}`}>{v.text}</span>
          </div>
          <p>{readout(item, { compact, times })}</p>
          {d ? (
            <dl className="m-0 flex flex-col">
              {ROWS.map(([k, get]) => {
                const val = get(d);
                return (
                  val && (
                    <div key={k} className="grid grid-cols-[84px_1fr] gap-3 border-t border-line py-1.5 first:border-0">
                      <dt className="tag pt-0.5">{k}</dt>
                      <dd className="m-0 text-sm">{val}</dd>
                    </div>
                  )
                );
              })}
            </dl>
          ) : (
            <p className="text-muted">Not decoded yet.</p>
          )}
          {d && d.basis.length > 0 && <p className="tag">the decode could see: {d.basis.join(", ")}</p>}
        </div>

        {d && (
          <div className="flex flex-col gap-2 border-t border-card-line pt-3">
            <p className="text-sm text-muted">Make a reel of our own in this one&rsquo;s shape: its hook, beats and ask, with a new script for our book, new pictures and our narration. Its words, pictures and voice are not reused.</p>
            <MakeReel key={item.id} app={app} kind="reel" refId={item.id} what={`${item.account}'s reel`} />
          </div>
        )}

        {link && (
          <ExtLink href={link} className="btn w-fit bg-bg no-underline">Open the original</ExtLink>
        )}
      </div>
    </section>
  );
}
