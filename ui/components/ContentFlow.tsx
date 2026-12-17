"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useEngine } from "@/lib/engine";
import { cap, day, list, num, pct, tidy, when } from "@/lib/format";
import type { Flow, Stage } from "@/lib/types";
import { EngineDown } from "./engine/parts";
import PassLine from "./PassLine";

const STAGE_NAMES: Record<Stage["key"], string> = { make: "Make", check: "Check", post: "Post", measure: "Measure", learn: "Learn", ad_candidate: "Ad candidate" };

function Block({ title, sub, children, className = "" }: { title: string; sub?: string; children: ReactNode; className?: string }) {
  return (
    <section className={`card min-w-0 gap-3.5 p-6 ${className}`}>
      <div className="flex flex-col gap-1">
        <h2 className="heading">{title}</h2>
        {sub && <p className="text-muted">{sub}</p>}
      </div>
      {children}
    </section>
  );
}

const Empty = ({ children }: { children: ReactNode }) => <p className="text-muted">{children}</p>;

function Arrow({ locked }: { locked: boolean }) {
  return locked ? (
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="var(--color-muted)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3.5" y="7" width="9" height="6.5" rx="1.5" />
      <path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" />
    </svg>
  ) : (
    <svg aria-hidden="true" width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="var(--color-faint)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3 8h10M9 4l4 4-4 4" />
    </svg>
  );
}

function Stages({ flow }: { flow: Flow }) {
  return (
    <section aria-label="Stages" className="span-all flex flex-wrap gap-3">
      {flow.stages.map((s, i) => {
        const active = s.key === "post" && flow.next_up !== null;
        const locked = s.key === "ad_candidate" && s.detail.gate_open === false;
        const warn = s.key === "measure" && (s.detail.no_results ?? 0) > 0;
        return (
          <div
            key={s.key}
            className={`flex min-w-[min(180px,100%)] flex-1 basis-[180px] flex-col gap-2 rounded-xl border p-4 ${
              active ? "border-accent bg-card" : locked ? "border-dashed border-[#344054] bg-panel-deep" : "border-card-line bg-card"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className={`label ${active ? "!text-accent" : ""}`}>
                {String(i + 1).padStart(2, "0")} {STAGE_NAMES[s.key]}
                {active && " · Active"}
              </span>
              <Arrow locked={locked} />
            </div>
            <div className={`figure text-[32px] leading-[1.1] ${locked ? "text-muted" : ""}`}>{num(s.count)}</div>
            <div className="font-medium">{s.unit}</div>
            <div className={`text-[13px] ${warn ? "font-medium text-amber" : "text-muted"}`}>{s.fact}</div>
          </div>
        );
      })}
    </section>
  );
}

function Watched({ flow }: { flow: Flow }) {
  const { pass_line: p, best } = flow;
  const lines = p.median !== null || p.pass !== null || p.stop !== null;
  const sub =
    p.own_history && p.first_day && p.last_day
      ? `${p.channel_name}, videos of ${p.min_s} to ${p.max_s} seconds, from your own ${p.posts} posts (${day(p.first_day)} to ${day(p.last_day)}).`
      : cap(p.basis);
  const { under_short: under, from_short: from } = best.median_watch_ratio;
  return (
    <section className="card min-w-0 gap-5 p-6">
      <div className="flex flex-col gap-1">
        <h2 className="heading">How much of a reel people watch</h2>
        <p className="text-muted">{sub}</p>
      </div>
      {lines ? <PassLine line={p} /> : <Empty>Not enough posts yet to draw the lines.</Empty>}
      <p className="reading text-sm text-muted">
        A test wins when it reaches the pass line and stops early below the stop line. The target is where you are heading; it never fails a test. Each win raises the lines.
      </p>
      <div className="flex flex-col gap-2.5 border-t border-card-line pt-4">
        <h3 className="label">Your best three so far</h3>
        {best.top.length === 0 ? (
          <Empty>No post has enough views to rank yet.</Empty>
        ) : (
          best.top.map((t) => (
            <div key={t.post_id} className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1.5">
              <span className="min-w-0 flex-[1_1_280px]">{t.hook ? tidy(t.hook) : "Untitled post"}</span>
              <span className="text-sm text-muted">
                {Math.round(t.length_s)} s · {num(t.views)} views
              </span>
              <span className="figure min-w-16 text-right">{pct(t.watch_ratio)}</span>
            </div>
          ))
        )}
        {under !== null && from !== null && (
          <p className="text-sm text-muted">
            Videos under {best.short_s} seconds hold {pct(under)}; longer ones hold {pct(from)}.
          </p>
        )}
      </div>
    </section>
  );
}

function Waiting({ flow }: { flow: Flow }) {
  const { decisions: d, cards, ideas } = flow.waiting;
  const rows: [string, number, boolean][] = [
    ["Questions to answer", d.waiting, d.free === 0 && d.waiting > 0],
    ["Cards to approve", cards, false],
    ["Ideas you can ignore", ideas, false],
  ];
  return (
    <Block title="Waiting on you" className="gap-3.5">
      {rows.map(([label, n, warn]) => (
        <div key={label} className="flex items-baseline justify-between gap-3">
          <span>{label}</span>
          <span className={`figure ${warn ? "text-amber" : ""}`}>{num(n)}</span>
        </div>
      ))}
      <p className="text-sm text-muted">
        {d.free === 0
          ? `Questions are full (${d.waiting} of ${d.limit} slots), so new ones are held back until you answer.`
          : `${d.waiting} of ${d.limit} question slots used, so ${d.free} more can arrive.`}
      </p>
      <Link
        href="/queue"
        className="btn btn-primary justify-center no-underline"
      >
        Open the queue
      </Link>
    </Block>
  );
}

function Blockers({ flow }: { flow: Flow }) {
  return (
    <Block title="What holds the flow back" className="gap-3">
      {flow.blockers.length === 0 ? (
        <div className="flex gap-2.5">
          <span aria-hidden="true" className="mt-[7px] size-2 flex-none rounded-full bg-green" />
          <span>Nothing is holding the flow back.</span>
        </div>
      ) : (
        <ul className="flex list-none flex-col gap-3 p-0">
          {flow.blockers.map((b) => (
            <li key={b.key} className="flex gap-2.5">
              <span aria-hidden="true" className="mt-[7px] size-2 flex-none rounded-full bg-amber" />
              <span>{b.text}</span>
            </li>
          ))}
        </ul>
      )}
    </Block>
  );
}

function Platforms({ flow }: { flow: Flow }) {
  const { channels, lanes_off } = flow.platforms;
  const known = channels.filter((c) => c.watch_known).map((c) => c.name);
  const th = "label border-b border-card-line py-2 font-medium";
  const notes = [...Object.values(lanes_off).map((t) => `${t}.`), known.length ? `Watch time is known for ${list(known)} only.` : "Watch time is not known for any platform yet."];
  return (
    <Block title="By platform">
      {channels.length === 0 ? (
        <Empty>No platforms are set up yet.</Empty>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[380px] border-collapse">
            <thead>
              <tr>
                <th scope="col" className={`${th} pr-2 text-left`}>Platform</th>
                <th scope="col" className={`${th} px-2 text-right`}>Posts</th>
                <th scope="col" className={`${th} px-2 text-right`}>With views</th>
                <th scope="col" className={`${th} pl-2 text-right`}>Median views</th>
              </tr>
            </thead>
            <tbody>
              {channels.map((c, i) => (
                <tr key={c.channel} className="border-b border-line last:border-0">
                  <th scope="row" className="py-2.5 pr-2 text-left font-medium">{c.name}</th>
                  <td className="figure py-2.5 px-2 text-right font-normal">{num(c.posts)}</td>
                  <td className="figure py-2.5 px-2 text-right font-normal">{num(c.with_views)}</td>
                  <td className={`figure py-2.5 pl-2 text-right ${c.median_views === null ? "text-amber" : i === 0 ? "text-accent" : ""}`}>
                    {c.median_views === null ? "None yet" : num(c.median_views)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-sm text-muted">{notes.join(" ")}</p>
    </Block>
  );
}

function Openings({ flow }: { flow: Flow }) {
  const o = flow.openings;
  const top = Math.max(0, ...o.rows.map((r) => r.mean_watch_ratio));
  const scale = Math.max(Math.ceil(top / 0.05) * 0.05, 0.05);
  return (
    <Block title="Which openings hold people" sub={`Share of the video watched on ${o.channel_name}, by type of opening line.`} >
      {o.rows.length === 0 ? (
        <Empty>No opening has a watch ratio yet.</Empty>
      ) : (
        <>
          <ul className="flex list-none flex-col gap-3 p-0">
            {o.rows.map((r) => (
              <li key={r.hook_type} className="flex flex-col gap-1">
                <div className="flex justify-between gap-3">
                  <span>
                    {cap(r.hook_type)}{" "}
                    <span className="text-[13px] text-muted">
                      · {r.posts} posts{r.enough ? "" : ", too few to judge"}
                    </span>
                  </span>
                  <span className={`figure ${r.enough ? "" : "text-muted"}`}>{pct(r.mean_watch_ratio)}</span>
                </div>
                <div className="h-2.5 rounded-full bg-track" aria-hidden="true">
                  <div className={`h-2.5 rounded-full ${r.enough ? "bg-accent" : "bg-grey-bar"}`} style={{ width: `${(r.mean_watch_ratio / scale) * 100}%` }} />
                </div>
              </li>
            ))}
          </ul>
          <p className="text-sm text-muted">Grey bars have under {o.min_posts} posts.</p>
        </>
      )}
    </Block>
  );
}

function Skeleton() {
  return (
    <div role="status" aria-live="polite" className="span-all flex flex-col gap-6">
      <p className="text-muted">Loading the content flow…</p>
      <div className="flex animate-pulse flex-wrap gap-3" aria-hidden="true">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="h-36 flex-[1_1_180px] rounded-xl border border-card-line bg-card" />
        ))}
      </div>
      <div className="h-72 animate-pulse rounded-xl border border-card-line bg-card" aria-hidden="true" />
    </div>
  );
}

// On Today it is a section: a section heading, not a second page title.
export default function ContentFlow({ embedded = false }: { embedded?: boolean }) {
  const { data, failed } = useEngine();
  const flow = data.flow;

  return (
    <>
      <div id={embedded ? "flow" : undefined} className="span-all flex scroll-mt-20 flex-wrap items-end justify-between gap-x-6 gap-y-3">
        <div className="flex flex-col gap-1.5">
          {embedded ? <h2 className="font-display text-[26px] font-semibold leading-[1.15]">Content flow</h2> : <h1 className="font-display text-[34px] font-semibold leading-[1.15] tracking-[-0.01em]">Content flow</h1>}
          <p className="text-base text-muted">Where every video is, from made to ad candidate.</p>
        </div>
        {flow && (
          <div className="flex flex-col gap-0.5 rounded-[10px] border border-card-line bg-card px-3.5 py-2.5">
            <span className="label">Next up</span>
            {flow.next_up ? (
              <>
                <span className="font-medium">
                  {flow.next_up.channel_name} goes public {when(flow.next_up.at, flow.next_up.timezone)}
                </span>
                {flow.next_up.title && <span className="text-sm text-muted">{tidy(flow.next_up.title)}</span>}
              </>
            ) : (
              <span className="font-medium text-muted">Nothing is scheduled yet.</span>
            )}
          </div>
        )}
      </div>

      {failed && <EngineDown have={!!flow} />}

      {!flow ? (
        !failed && <Skeleton />
      ) : flow.kind === "outreach" ? (
        <p className="span-all text-muted">This app runs a series from Scout, not a reel flow.</p>
      ) : (
        <>
          <Stages flow={flow} />
          <Watched flow={flow} />
          <div className="deck-stack-4xl">
            <Waiting flow={flow} />
            <Blockers flow={flow} />
          </div>
          <div className="deck-stack">
            <Platforms flow={flow} />
            <Openings flow={flow} />
          </div>
        </>
      )}
    </>
  );
}
