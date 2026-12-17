"use client";

import TrackingCheck from "./queue/TrackingCheck";
import Link from "next/link";
import { useState } from "react";
import { NO_ID } from "@/lib/act";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { day, num, plural, round1, usd } from "@/lib/format";
import { cardLink, historyLink } from "@/lib/tabs";
import { label, metricName } from "@/lib/words";
import type { Product, ProductMission } from "@/lib/types";
import { EngineDown, ExtLink, Section as Anchor } from "./engine/parts";

const fig = (v: number | null, unit: string | null) => (v === null ? "No data yet" : unit === "pct" ? `${round1(v)}%` : unit === "usd" ? usd(v) : num(v));

function Section({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <Anchor id={`${id}-section`} labelledBy={id} className="card p-5">
      <h2 id={id} className="heading">{title}</h2>
      {children}
    </Anchor>
  );
}

const Rows = ({ children }: { children: React.ReactNode }) => <ul className="cards m-0 list-none gap-3 p-0 [--card-min:20rem]">{children}</ul>;
const Row = ({ children }: { children: React.ReactNode }) => <li className="flex flex-col gap-1.5 rounded-lg border border-card-line bg-bg p-3">{children}</li>;

function Signals({ p }: { p: Product }) {
  const { busy, note, run } = useAction();
  const [last, setLast] = useState(""); // the signal `note` is about
  const [made, setMade] = useState(""); // the card made for it

  const make = (id: string) => {
    setLast(id);
    setMade("");
    return run(id, "quick_fix", NO_ID, { app: p.app, signal_id: id }, (d) => {
      if (typeof d.id === "string") setMade(d.id);
      return "Card created.";
    });
  };

  const carded = new Map([...p.missions.waiting, ...p.missions.running].map((m) => [m.title,m.id]));

  if (!p.signals.length) return <p className="text-muted">No problems found in the stored numbers, errors and reviews right now.</p>;
  return (
    <Rows>
      {p.signals.map((s) => (
        <Row key={s.id}>
          <p className="font-medium">{s.title}</p>
          {s.why && <p className="text-muted">{s.why}</p>}
          <p className="text-sm text-muted">
            {[s.severity && `${label(s.severity)} priority`, s.source_label, s.cites?.length ? `Measured by ${s.cites.map(metricName).join(", ")}` : null].filter(Boolean).join(" · ")}
          </p>
          {carded.has(s.title) && last !== s.id ? (
            <p className="text-sm text-muted">
              <Link href={cardLink(carded.get(s.title)!)}>Open existing task →</Link>
            </p>
          ) : (
            <div>
              <button type="button" className="btn bg-bg" disabled={!p.app || busy !== null || carded.has(s.title)} onClick={() => void make(s.id)}>
                {busy === s.id ? "Making the card…" : s.kind === "billing.reconcile" ? "Make an investigation card" : "Make a fix card"}
              </button>
            </div>
          )}
          {last === s.id && note && (
            <p role="status" className={`rounded-lg border bg-bg p-3 text-sm ${note.ok ? "border-green" : "border-amber"}`}>
              {note.ok ? (
                <>
                  <b>Card created.</b>{" "}<Link href={made ? cardLink(made) : "/queue"}>Review the plan in the Queue →</Link>
                </>
              ) : (
                <>
                  <b>Not done.</b> {note.text}
                </>
              )}
            </p>
          )}
        </Row>
      ))}
    </Rows>
  );
}

// "23 running, 30 active, 1 completed": how many tests and switches are in each state, most first.
function tally(items: { status: string | null }[]): string {
  const counts = new Map<string, number>();
  for (const x of items) {
    const k = x.status ? label(x.status).toLowerCase() : "no state given";
    counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  return [...counts].sort((a, b) => b[1] - a[1]).map(([k, n]) => `${n} ${k}`).join(", ");
}

function MissionList({ id, title, items, empty, link, status }: { id: string; title: string; items: ProductMission[]; empty: string; link?: boolean; status?: boolean }) {
  return (
    <Section id={id} title={title}>
      {items.length === 0 ? (
        <p className="text-muted">{empty}</p>
      ) : (
        <Rows>
          {items.map((m) => (
            <Row key={m.id}>
              <p className="font-medium">{m.title}</p>
              {m.why && <p className="line-clamp-3 text-muted">{m.why}</p>}
              <p className="text-sm text-muted">
                {label(m.lane)} · {status ? `${label(m.status)} · ` : ""}Added {day(m.created_at)}
                {link && (
                  <>
                    {" · "}
                    <Link href={cardLink(m.id)}>Open the card in the Queue</Link>
                  </>
                )}
              </p>
            </Row>
          ))}
        </Rows>
      )}
    </Section>
  );
}

function Missions({ p }: { p: Product }) {
  const m = p.missions;
  return (
    <>
      <MissionList id="prod-waiting" title="Waiting on you" items={m.waiting} empty="No product cards are waiting for your answer." link />
      <MissionList id="prod-running" title="In progress" items={m.running} empty="No product tasks are running or paused." status link />
      <MissionList id="prod-ideas" title="Ideas" items={m.ideas} empty="No product ideas right now." />
      {m.done.length > 0 && <MissionList id="prod-done" title="Recently closed" items={m.done} empty="" status link />}
    </>
  );
}

export default function ProductScreen() {
  const { data, failed } = useEngine();
  const p = data.product;

  return (
    <>
      <header className="view-head span-all"><div><h1>Product</h1><p>Review app health, experiments and engineering work.</p></div>
        <Link href="/prompts?area=product">View prompts</Link></header>

      {failed && <EngineDown have={!!p} />}

      {!p ? (
        !failed && <p role="status" className="span-all animate-pulse text-muted">Loading the product numbers…</p>
      ) : (
        <>
          {p.tracking_checks && p.tracking_checks.length > 0 && <Section id="prod-purchase-checks" title="Purchase tracking">
            {p.tracking_checks.map(c=><div key={c.mission_id}><TrackingCheck check={c} compact /><Link href={cardLink(c.mission_id)}>View task and evidence →</Link></div>)}
          </Section>}
          <Missions p={p} />

          <Section id="prod-signals" title="Problems found in the app">
            <Signals p={p} />
          </Section>

          <Section id="prod-health" title="App health">
            <h3 className="label">Top errors</h3>
            {p.health.errors.length === 0 ? (
              <p className="text-muted">No errors were recorded in the last pull.</p>
            ) : (
              <Rows>
                {p.health.errors.map((e) => (
                  <Row key={e.id}>
                    <p className="font-medium">{e.type ?? "Error"}</p>
                    {e.message && <p className="text-muted">{e.message.slice(0, 160)}</p>}
                    <p className="text-sm text-muted">
                      {e.users !== null ? `${plural(e.users, "person", "people")} affected` : "People affected: not known"}
                      {e.count !== null && ` · ${num(e.count)} times`}
                      {e.screen && ` · on ${e.screen}`}
                    </p>
                  </Row>
                ))}
              </Rows>
            )}
            <h3 className="label mt-2">Recent 1 to 3 star reviews</h3>
            {p.health.reviews.length === 0 ? (
              <p className="text-muted">No low reviews were collected yet.</p>
            ) : (
              <Rows>
                {p.health.reviews.map((r) => (
                  <Row key={r.id}>
                    <p className="font-medium">
                      {r.rating !== null && `${r.rating} of 5 stars`}
                      {r.rating !== null && r.title && ": "}
                      {r.title}
                    </p>
                    {r.body && <p className="text-muted">{r.body.slice(0, 200)}</p>}
                    {r.theme && <p className="text-sm text-muted">About {label(r.theme).toLowerCase()}</p>}
                  </Row>
                ))}
              </Rows>
            )}
          </Section>

          <Section id="prod-experiments" title="Experiments">
            <h3 className="label">PostHog tests and switches</h3>
            {p.experiments.posthog.length === 0 ? (
              <p className="text-muted">No PostHog experiments or switches were collected yet.</p>
            ) : (
              <details>
                <summary className="cursor-pointer">
                  {p.experiments.posthog.length} in all: {tally(p.experiments.posthog)}. <span className="text-muted">Show the list</span>
                </summary>
                <div className="mt-4">
                  <Rows>
                    {p.experiments.posthog.map((x) => (
                      <Row key={x.id}>
                        <p className="font-medium">{x.name ?? x.flag_key ?? "Unnamed"}</p>
                        <p className="text-sm text-muted">
                          {[x.status && label(x.status), x.rollout_pct !== null && `shown to ${x.rollout_pct}%`, x.flag_key && x.name && `switch ${x.flag_key}`].filter(Boolean).join(" · ")}
                        </p>
                      </Row>
                    ))}
                  </Rows>
                </div>
              </details>
            )}
            <h3 className="label mt-2">RevenueCat offerings</h3>
            {p.experiments.revenuecat.length === 0 ? (
              <p className="text-muted">No RevenueCat offerings were collected yet.</p>
            ) : (
              <Rows>
                {p.experiments.revenuecat.map((o) => (
                  <Row key={o.id}>
                    <p className="font-medium">{o.name ?? o.lookup_key ?? "Unnamed"}</p>
                    <p className="text-sm text-muted">{o.is_current ? "The one people see now" : "An alternative"}</p>
                  </Row>
                ))}
              </Rows>
            )}
          </Section>

          <Section id="prod-shipped" title="Shipped fixes">
            {p.shipped.length === 0 ? (
              <p className="text-muted">No fixes are marked as shipped yet.</p>
            ) : (
              <Rows>
                {p.shipped.map((s, i) => (
                  <Row key={s.mission_id ?? i}>
                    <p className="font-medium">{s.title ?? "Untitled fix"}</p>
                    <p className="text-sm text-muted">
                      {s.version ? `Version ${s.version}` : "No version noted"}
                      {s.metric_label && ` · ${s.metric_label}: ${fig(s.baseline, s.unit)} before, ${s.current === null ? "no number yet" : `${fig(s.current, s.unit)} now`}`}
                    </p>
                    {s.verdict && <p>{s.verdict}</p>}
                    {s.mission_id && <Link className="text-sm" href={historyLink(s.mission_id)}>View task and release evidence →</Link>}
                    {s.pr_url && (
                      <p className="text-sm">
                        <ExtLink href={s.pr_url}>The code change</ExtLink>
                      </p>
                    )}
                  </Row>
                ))}
              </Rows>
            )}
          </Section>

          <p className="span-all reading text-sm text-muted">
            Open the task in the Queue to follow implementation and record release evidence.
          </p>
        </>
      )}
    </>
  );
}
