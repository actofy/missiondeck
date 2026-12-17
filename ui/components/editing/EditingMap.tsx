"use client";

import { useMemo, useState } from "react";
import { useAction } from "@/lib/act-client";
import { AGE_MAX, AGE_MIN } from "@/lib/editing";
import { compact, day, num, pctWhole, plural, round1, safeUrl, tidy, usdFine } from "@/lib/format";
import { useInspect } from "@/lib/inspect";
import type { Editing, EditingItem } from "@/lib/types";
import { label } from "@/lib/words";
import ScatterMap, { clamp, type MapPoint } from "../engine/ScatterMap";
import ThumbStrip from "../engine/ThumbStrip";
import { ExtLink, FIELD, StatusLine, type Note } from "../engine/parts";
import { Counter, Tag, Thumb } from "../market/bits";

const X_TICKS: [number, string][] = [[1, "1 day"], [7, "1 wk"], [30, "1 mo"], [90, "3 mo"]];
const fx = (age: number) => (Math.log(clamp(age, AGE_MIN, AGE_MAX)) - Math.log(AGE_MIN)) / (Math.log(AGE_MAX) - Math.log(AGE_MIN));
const NEAT = [0.1, 0.2, 0.25, 0.4, 0.5, 0.75, 1];
// The top of the up axis: the larger of 2.2 times the pass line and the 95th percentile of hold, rounded up to a neat value.
export function chartTop(holds: number[], pass: number | null): number {
  const sorted = [...holds].sort((a, b) => a - b);
  const p95 = sorted.length ? sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * 0.95) - 1)] : 0;
  const want = Math.max(typeof pass === "number" ? pass * 2.2 : 0, p95);
  return NEAT.find((n) => n >= want) ?? 1;
}
const pctTick = (v: number) => `${round1(v * 100)}%`;

const MARK: Record<string, { bg: string; letter: string }> = {
  instagram: { bg: "#d6249f", letter: "I" },
  youtube: { bg: "#d92020", letter: "Y" },
  tiktok: { bg: "var(--color-chart-ink)", letter: "T" },
  facebook: { bg: "#1877f2", letter: "F" },
};
const mark = (channel: string) => MARK[channel.toLowerCase()] ?? { bg: "var(--color-chart-muted)", letter: (channel[0] ?? "?").toUpperCase() };

type Plotted = EditingItem & { age_days: number; hold: number };
const plottable = (i: EditingItem): i is Plotted => i.age_days !== null && i.age_days !== undefined && typeof i.hold === "number";

const title = (i: EditingItem) => tidy(i.hook ?? i.book_title ?? "Untitled reel");

function ShotStrip({ assetId }: { assetId: string }) {
  const { data } = useInspect<{ shots?: number[] }>(`/api/engine/shots/${encodeURIComponent(assetId)}`);
  const ns = Array.isArray(data?.shots) ? data.shots : [];
  if (ns.length === 0) return null;
  return (
    <div className="flex flex-col gap-1.5">
      <Tag>shot by shot</Tag>
      <div className="flex gap-1.5 overflow-x-auto">
        {ns.map((n) => (
          // eslint-disable-next-line @next/next/no-img-element
          <img key={n} alt={`Frame ${n} of ${ns.length}`} src={`/api/engine/shots/${encodeURIComponent(assetId ?? "")}/${n}`} className="h-24 w-auto rounded-md border border-card-line bg-bg" />
        ))}
      </div>
    </div>
  );
}

function Inside({ item, app, total }: { item: EditingItem | null; app: string; total: number }) {
  const [at, setAt] = useState("");
  const [text, setText] = useState("");
  const { busy, note, run } = useAction();
  const [bad, setBad] = useState<Note>(null);

  if (!item) {
    return (
      <section aria-label="Inside the reel" className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
        <Tag>inside the reel</Tag>
        <p className="text-muted">Pick a reel on the map to see what is inside it.</p>
      </section>
    );
  }

  const link = safeUrl(item.url);
  const meta = [item.posted_at ? `posted ${day(item.posted_at)}` : null, item.length_s !== null && item.length_s !== undefined ? `${Math.round(item.length_s)}s` : null, item.format ? label(item.format) : null].filter(Boolean).join(" · ");
  const line = item.hold === null || item.hold === undefined ? "Not measured yet" : item.above_line ? "Above the pass line" : "Below the pass line";
  const lineCls = item.hold === null || item.hold === undefined ? "text-muted" : item.above_line ? "text-green" : "text-amber";
  const parts = [["opening", item.parts?.opening], ["story", item.parts?.story], ["ending", item.parts?.ending]].filter((p): p is [string, string] => typeof p[1] === "string" && p[1] !== "");
  const figures: [string, string][] = [
    ["views", item.views !== null && item.views !== undefined ? compact(item.views) : "Unknown"],
    ["hold", item.hold !== null && item.hold !== undefined ? pctWhole(item.hold) : "Not measured"],
    ["likes", item.likes !== null && item.likes !== undefined ? num(item.likes) : "Unknown"],
    ["shares", item.shares !== null && item.shares !== undefined ? num(item.shares) : "Unknown"],
    ["saves", item.saves !== null && item.saves !== undefined ? num(item.saves) : "Unknown"],
  ];

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const sec = Number(at);
    setBad(null);
    if (at.trim() === "" || !Number.isFinite(sec) || sec < 0 || sec > 3600) return setBad({ ok: false, text: "Type the second as a number from 0 to 3600." });
    if (text.trim().length < 3 || text.trim().length > 300) return setBad({ ok: false, text: "Write the comment in 3 to 300 characters." });
    const ok = await run("comment", "editing_comment", "-", { app, ...(item.asset_id ? { asset_id: item.asset_id } : { post_id: item.id }), at_s: sec, text }, (d) => {
      const rule = d.rule as { n?: number; text?: string } | undefined;
      const cost = typeof d.usd === "number" ? ` It cost ${usdFine(d.usd)}.` : "";
      return rule?.text ? `Made rule${typeof rule.n === "number" ? ` ${rule.n}` : ""}: “${rule.text}”.${cost}` : `The comment was kept.${cost}`;
    });
    if (ok) setText("");
  };

  return (
    <section aria-label="Inside the reel" tabIndex={0} className="flex min-w-0 flex-col gap-3 rounded-xl border border-card-line bg-panel p-4 lg:max-h-[calc(var(--map-h)+6rem)] lg:overflow-y-auto">
      <div className="flex items-baseline justify-between gap-2">
        <Tag>inside the reel</Tag>
        <Tag>of {num(total)} posts</Tag>
      </div>
      <div key={item.id} className="flex flex-col gap-3">
        <div className="flex gap-3">
          <Thumb src={item.thumb} code={item.book} size={[72, 96]} className="rounded-md border border-card-line" />
          <div className="flex min-w-0 flex-col gap-1.5">
            <h3 className="font-display text-lg font-semibold leading-snug">{title(item)}</h3>
            <p className="tag">{meta}</p>
            <div className="flex flex-wrap gap-1.5">
              <span className="pill">{label(item.channel)}</span>
              {item.book_title && <span className="pill">{item.book ? `${item.book} · ` : ""}{item.book_title}</span>}
              {item.hook_type && <span className="pill">{label(item.hook_type)}</span>}
              {item.series && <span className="pill">{item.series}</span>}
            </div>
          </div>
        </div>

        <dl className="m-0 grid grid-cols-3 divide-x divide-y divide-card-line rounded-lg border border-card-line sm:grid-cols-5 sm:divide-y-0">
          {figures.map(([k, v]) => (
            <div key={k} className="flex flex-col gap-0.5 px-3 py-2">
              <dt className="tag">{k}</dt>
              <dd className="figure m-0 text-base">{v}</dd>
            </div>
          ))}
        </dl>
        <p className={`font-mono text-[12px] font-medium lowercase ${lineCls}`}>{line}</p>
        {item.asset_id && <ShotStrip key={item.asset_id} assetId={item.asset_id} />}

        {parts.length > 0 && (
          <dl className="m-0 flex flex-col border-t border-card-line pt-2">
            {parts.map(([k, v]) => (
              <div key={k} className="grid grid-cols-[72px_1fr] gap-3 border-t border-line py-1.5 first:border-0">
                <dt className="tag pt-0.5">{k}</dt>
                <dd className="m-0 text-sm">{v}</dd>
              </div>
            ))}
          </dl>
        )}

        {link && (
          <ExtLink href={link} className="btn w-fit bg-bg no-underline">Open the post</ExtLink>
        )}

        <form key={`f-${item.id}`} onSubmit={(e) => void submit(e)} className="flex flex-col gap-2 border-t border-card-line pt-3" aria-label="Comment on this reel">
          <Tag>your comment becomes a rule</Tag>
          <div className="flex flex-wrap items-end gap-2">
            <label className="flex flex-col gap-1">
              <span className="tag">Comment at second</span>
              <input type="number" inputMode="decimal" min={0} max={3600} step="0.1" value={at} onChange={(e) => setAt(e.target.value)} className={`${FIELD} w-24`} />
            </label>
            <label className="flex min-w-[180px] flex-1 flex-col gap-1">
              <span className="tag">What should change</span>
              <input type="text" maxLength={300} value={text} onChange={(e) => setText(e.target.value)} placeholder="music too loud" className={FIELD} />
            </label>
            <button type="submit" className="btn bg-card" disabled={!app || busy !== null} aria-describedby={`rule-cost-${item.id} rule-note`}>
              {busy !== null ? "Making…" : "Make it a rule"}
            </button>
          </div>
          <p id={`rule-cost-${item.id}`} className="text-[12px] text-muted">This makes one very small Claude call.</p>
          <StatusLine id="rule-note" note={bad ?? note} />
        </form>
      </div>
    </section>
  );
}

export default function EditingMap({ ed, app }: { ed: Editing; app: string }) {
  const { items, totals, pass_line } = ed;
  const [pick, setPick] = useState<string | null>(null);
  const dots = useMemo(() => items.filter(plottable), [items]);
  const top = useMemo(() => [...dots].sort((a, b) => b.hold - a.hold).slice(0, 60), [dots]);
  const order = useMemo(() => [...dots].sort((a, b) => a.age_days - b.age_days || a.hold - b.hold).map((i) => i.id), [dots]);
  const selected = items.find((i) => i.id === pick) ?? top[0] ?? items[0] ?? null;
  const left = items.length - dots.length;
  const above = pass_line.value;
  const kill = pass_line.kill;
  const top95 = useMemo(() => chartTop(dots.map((d) => d.hold), above), [dots, above]);
  const fy = (hold: number) => clamp(hold / top95, 0, 1);
  const cut = dots.filter((d) => d.hold > top95).length;

  const points: MapPoint[] = useMemo(
    () =>
      [...dots]
        .sort((a, b) => Number(a.above_line) - Number(b.above_line) || Number(a.id === selected?.id) - Number(b.id === selected?.id))
        .map((i) => {
          const picked = i.id === selected?.id;
          const m = mark(i.channel);
          return {
            id: i.id,
            x: fx(i.age_days),
            y: clamp(i.hold / top95, 0, 1),
            label: `${label(i.channel)}: ${title(i)}, held ${pctWhole(i.hold)}${i.hold > top95 ? ", above the top of the chart" : ""}`,
            z: picked ? "z-30" : i.above_line ? "z-20" : "z-[15]",
            node: (
              <span className="relative block">
                <Thumb src={i.thumb} code={i.book} size={[18, 24]} className={`rounded-[3px] border ${picked ? "scale-125 border-select ring-2 ring-select ring-offset-1 ring-offset-chart" : i.above_line ? "border-[#1f9d6b] shadow-[0_0_0_1px_rgba(24,32,46,0.35)]" : "border-white shadow-[0_0_0_1px_rgba(24,32,46,0.35)]"}`} />
                {i.hold > top95 && <span aria-hidden="true" className="absolute -top-2.5 left-1/2 -translate-x-1/2 text-[8px] leading-none text-warn">▲</span>}
                <span aria-hidden="true" style={{ background: m.bg }} className="absolute -bottom-1 -right-1 flex h-[10px] w-[10px] items-center justify-center rounded-full border border-white text-[6px] font-bold leading-none text-white">
                  {m.letter}
                </span>
              </span>
            ),
          };
        }),
    [dots, selected?.id, top95],
  );

  return (
    <div className="flex flex-col gap-3">
      <div className="grid gap-3 lg:grid-cols-[150px_minmax(0,1fr)_340px] xl:grid-cols-[170px_minmax(0,1fr)_380px]">
        <ThumbStrip
          ariaLabel="Top reels by hold"
          tag="top reels · by hold"
          empty="No reel has a hold reading yet."
          items={top.map((i) => ({ id: i.id, label: `${label(i.channel)}: ${title(i)}, held ${pctWhole(i.hold)}`, src: i.thumb, code: i.book }))}
          selectedId={selected?.id ?? null}
          onChoose={setPick}
        />
        <div className="min-w-0">
          <ScatterMap
            ariaLabel="Hold map"
            tag="hold map"
            status={
              <span className="flex items-center gap-2 font-mono text-[11px] lowercase tracking-[0.04em] text-chart-muted" role="status">
                <span aria-hidden="true" className="h-2 w-2 rounded-full bg-slate" />
                measured · <Counter value={totals.measured} /> / {num(totals.posts)}
              </span>
            }
            points={points}
            order={order}
            selectedId={selected?.id ?? null}
            onSelect={setPick}
            xTicks={X_TICKS.map(([t, name]) => [fx(t), name])}
            yTicks={[0, 0.25, 0.5, 0.75, 1].map((k): [number, string] => [k, pctTick(k * top95)])}
            guides={[
              ...(typeof above === "number" ? [{ axis: "y" as const, at: fy(above), label: `pass line: ${pctWhole(above)} held`, style: "dashed" as const }] : []),
              ...(typeof kill === "number" ? [{ axis: "y" as const, at: fy(kill), label: `stop line: ${pctWhole(kill)} held`, style: "dotted" as const }] : []),
            ]}
            xLabel="days since posting →"
            yLabel="hold ↑"
            badge={`all posts ${num(totals.posts)}`}
            caption={
              <>
                each tile is one reel, shown as its book&apos;s poster with its channel · days since posting across (log scale), share of the reel watched up (0 to {pctTick(top95)}, chosen from the data)
                {typeof above === "number" && ` · dashed line = the pass line${pass_line.kind ? `, ${pass_line.kind}` : ""}`}
                {typeof kill === "number" && ` · dotted line = the stop line`}
                {cut > 0 && ` · ${plural(cut, "reel")} ${cut === 1 ? "is" : "are"} above the top and drawn at the top edge with a ▲`}
                {left > 0 && ` · ${plural(left, "post")} ${left === 1 ? "has" : "have"} no hold reading yet and ${left === 1 ? "is" : "are"} left off`}
              </>
            }
          />
        </div>
        <div className="min-w-0">
          <Inside item={selected} app={app} total={items.length} />
        </div>
      </div>
      <p className="sr-only" aria-live="polite">{selected ? `Showing ${title(selected)} on ${label(selected.channel)}.` : ""}</p>
    </div>
  );
}
