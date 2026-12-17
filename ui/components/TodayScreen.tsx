"use client";

import { growthWork } from "@/lib/growth";
import { columnFor, place } from "@/lib/queue";
import { useHashScroll } from "@/lib/hash";
import Link from "next/link";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { num, pct, plural, usd } from "@/lib/format";
import type { FunnelStage, ProjectGate, Reading, Trust } from "@/lib/types";
import { cardLink, historyLink } from "@/lib/tabs";
import { label } from "@/lib/words";
import { atMost, chip, waitingWords, yourTurn } from "@/lib/yourturn";
import ContentFlow from "./ContentFlow";
import WatchAlarms from "./WatchAlarms";
import HeldByCritic from "./HeldByCritic";
import { EngineDown, QueueLink } from "./engine/parts";

const money = (v: number | null) => (v === null ? "Not in yet" : usd(v));
const count = (v: number | null) => (v === null ? "Not in yet" : num(v));
const TRUST: Record<Trust, string> = { linked: "Linked", reported_aggregate: "Reported aggregate", estimated: "Estimated", unknown: "Unknown" };
const trustOf = (t: Trust) => TRUST[t] ?? t;
const shown = (v: number | null) => (v === null ? "Unknown" : num(v));
const reading = (r: Reading) => `${shown(r.value)}${r.day ? ` · ${r.day}` : ""}${r.source ? ` · ${r.source}` : ""}`;
const GATE_WORD: Record<string, string> = { running: "Running", pass: "Passed", miss: "Missed", extended: "Extended", overridden: "Overridden" };

function Stage({ stage }: { stage: FunnelStage }) {
  return (
    <li className="flex flex-col gap-1 border-t border-line pt-2 first:border-0 first:pt-0">
      <span className="flex items-baseline justify-between gap-3">
        <span className={stage.for_decision ? "" : "text-muted"}>{stage.label}</span>
        <span className="figure">{shown(stage.count)} · {trustOf(stage.trust)}</span>
      </span>
      {stage.words && <span className="text-[13px] text-muted">{stage.words}</span>}
    </li>
  );
}

function Gate({ gate }: { gate: ProjectGate }) {
  const mark = (have: number | null, need: number) => (have === null ? "Unknown" : `${num(have)} of ${num(need)}`);
  return (
    <section className="card phone-hide gap-3 p-6">
      <h2 className="heading">Project gate <span className="tag ml-2">{GATE_WORD[gate.result] ?? gate.result}</span></h2>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        <li className="flex items-baseline justify-between gap-3"><span>Tagged posts</span><span className="figure">{mark(gate.posts.have, gate.posts.need)}</span></li>
        <li className="flex items-baseline justify-between gap-3"><span>Tagged store visits</span><span className="figure">{mark(gate.store_visits.have, gate.store_visits.need)}</span></li>
        <li className="flex items-baseline justify-between gap-3"><span>Reported installs</span><span className="figure">{mark(gate.installs.have, gate.installs.need)}</span></li>
      </ul>
      <p>{gate.words}</p>
    </section>
  );
}

export default function TodayScreen() {
  const { data, failed, app: chosen } = useEngine();
  const { busy, note, run } = useAction();
  const today = data.today;
  const flow = data.flow;
  const queue = data.queue;
  useHashScroll(!!flow);
  const turn = yourTurn(data);
  const aside = (queue?.waiting ?? []).filter((c) => c.later);
  const running = queue?.running.filter(c => columnFor(place(c, "running")) === "running") ?? [];
  const growth = growthWork(queue);
  const finished = queue?.results.filter(c => columnFor(place(c, "results")) === "done") ?? [];
  const answers = queue?.results.filter(c => columnFor(place(c, "results")) === "answered").length ?? 0;

  const app = today?.app || chosen;
  const make = (id: string, ask: string) => run(id, "command", "-", { app, text: ask }, () => "A card is in the Queue, if the planner had a free slot.");
  const snooze = (id: string, key: string | undefined) => key ? run(id, "alert_snooze", "-", { key, days: 7 }, () => "Snoozed for 7 days.") : undefined;

  return (
    <>
      <div className="ops-hero span-all"><span className="eyebrow">Growth operations / {flow?.app}</span>
        <h1 className="font-display text-[34px] font-semibold leading-[1.15] tracking-[-0.01em]">Today</h1>
        <p className="reading text-base text-muted">What is waiting for a yes, the goal, and what is holding growth back.</p>
      </div>
      {failed && !today && <EngineDown />}
      {today?.alarms && <WatchAlarms alarms={today.alarms} app={today.app} />}
      {note?.text && <p role="status" className="span-all rounded-xl border border-card-line bg-panel p-4">{note.text} <QueueLink>Open the Queue.</QueueLink></p>}

      {today?.held && <HeldByCritic held={today.held} app={today.app} />}
      <div className="today-pair span-all">
      <section id="your-turn" className="card gap-3 p-6 span-all">
        <h2 className="heading">Your turn ({turn?.count ?? 0})</h2>
        {!turn ? <p className="text-muted">Loading what waits for you…</p> : turn.items.length === 0 ? <p className="text-muted">Nothing needs you. <QueueLink>The Queue</QueueLink> is clear.</p> : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {turn.items.map((c) => (
              <li key={c.id} className="flex flex-wrap items-baseline justify-between gap-2 border-t border-line pt-2 first:border-0 first:pt-0">
                <span><strong>{c.verb}</strong> · <Link href={cardLink(c.id)}>{c.title}</Link></span>
                <span className="text-[13px] text-muted">{waitingWords(c.days_waiting)} · {atMost(c.max_usd)}</span>
              </li>
            ))}
          </ul>
        )}
        {aside.length > 0 && (
          <p className="text-sm text-muted">
            {plural(aside.length, "card")} {aside.length === 1 ? "is" : "are"} set aside.{" "}
            <Link href="/queue#set-aside">Review them and bring any back.</Link>
          </p>
        )}
        {turn && <p className="text-[12px] text-faint">All times in {turn.timezone}.</p>}
      </section>

      <section className="card phone-hide gap-3 p-6">
        <h2 className="heading">Revenue and paying subscribers</h2>
        {!today ? <p className="text-muted">Loading the numbers…</p> : (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <p className="rounded-xl border border-card-line bg-panel p-4"><span className="tag">payers</span><span className="tag ml-2">{chip("now", "RevenueCat")}</span><span className="mt-1 block font-display text-3xl font-semibold">{count(today.goals.payers)}</span></p>
              <p className="rounded-xl border border-card-line bg-panel p-4"><span className="tag">monthly revenue</span><span className="tag ml-2">{chip("now", "RevenueCat")}</span><span className="mt-1 block font-display text-3xl font-semibold">{money(today.goals.monthly_revenue)}</span></p>
            </div>
            <p className="inspect-note">{today.goals.observations?.mrr.day ? `RevenueCat MRR as of ${today.goals.observations.mrr.day}. ${today.goals.observations.mrr.fresh ? "" : "This source is stale. "}${today.goals.observations.mrr.d7 != null ? "Change from seven days earlier: " + usd(today.goals.observations.mrr.d7) + "." : "No seven-day comparison yet."}` : "Awaiting a dated MRR observation."} Individual missions need their own conversion evidence to claim lift.</p>
            <ul className="m-0 flex list-none flex-wrap gap-2 p-0">
              {today.goals.marks.map((m) => (
                <li key={m.label} className={`pill ${m.done ? "border-green text-green" : "text-muted"}`}>{m.done ? "Reached" : "Not yet"} · {m.label}</li>
              ))}
            </ul>
          </>
        )}
      </section>

      </div>
      <section className="inspect-pane phone-hide span-all"><span className="eyebrow">Experiment review</span><h2>Work tied to conversion or revenue</h2>
        {!queue ? <p>Reading the queue…</p> : growth.length ? growth.map(({card,name,unit}) => <div key={card.id} className="growth-row">
          <div><Link href={cardLink(card.id)}>{card.title}</Link><small>{card.phase_why || card.why}</small></div>
          <div><span>{name}</span><b>{card.lines.baseline != null ? card.lines.baseline + unit : "No baseline"} → {card.lines.pass != null ? card.lines.pass + unit : "No target"}</b></div>
          <div><span>Minimum sample</span><b>{card.lines.min_sample ?? "Unspecified"}</b></div></div>) : <p className="inspect-note">No open card measures conversion, payers or MRR. Review the funnel to choose a measurable experiment.</p>}
      </section>
      <section className="card phone-hide gap-3 p-6">
        <h2 className="heading">What holds growth back <span className="tag ml-2">{chip("28 d", "PostHog")}</span></h2>
        {!today ? <p className="text-muted">Loading the funnel…</p> : today.funnel.steps.length === 0 ? <p className="text-muted">No funnel numbers yet.</p> : (
          <>
            <ol className="m-0 flex list-none flex-col gap-2 p-0">
              {today.funnel.steps.map((s) => (
                <li key={s.key} className="flex items-baseline justify-between gap-3">
                  <span className={s.drop ? "font-semibold" : ""}>{s.label}</span>
                  <span className="figure">{num(s.count)}</span>
                </li>
              ))}
            </ol>
            <p>{today.funnel.drop ? `The biggest drop is ${today.funnel.drop}.` : "No drop stands out yet."}</p>
            {today.funnel.weakest && <p>{today.funnel.weakest.words}</p>}
          </>
        )}
        {today?.funnel.stages && today.funnel.stages.length > 0 && (
          <ol className="m-0 flex list-none flex-col gap-3 p-0">
            {today.funnel.stages.map((s) => <Stage key={s.key} stage={s} />)}
          </ol>
        )}
        {flow?.blockers && flow.blockers.length > 0 && (
          <ul className="m-0 list-disc pl-5 text-[14px] text-muted">
            {flow.blockers.map((b) => <li key={b.key}>{b.text}</li>)}
          </ul>
        )}
      </section>

      {today?.gate && <Gate gate={today.gate} />}
      {today?.payers && (
        <section className="card phone-hide gap-3 p-6">
          <h2 className="heading">Payers, reconciled</h2>
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            <li className="flex items-baseline justify-between gap-3"><span>Payers <span className="tag ml-2">{trustOf(today.payers.payers.trust)}</span></span><span className="figure">{reading(today.payers.payers)}</span></li>
            <li className="flex items-baseline justify-between gap-3"><span>First payments <span className="tag ml-2">{trustOf(today.payers.first_payments.trust)}</span></span><span className="figure">{reading(today.payers.first_payments)}</span></li>
            <li className="flex items-baseline justify-between gap-3"><span>Churn <span className="tag ml-2">{trustOf(today.payers.churn.trust)}</span></span><span className="figure">{reading(today.payers.churn)}</span></li>
            <li className="flex items-baseline justify-between gap-3"><span>Monthly revenue <span className="tag ml-2">{trustOf(today.payers.mrr.trust)}</span></span><span className="figure">{reading(today.payers.mrr)}</span></li>
          </ul>
          {today.payers.first_payments.words && <p className="inspect-note">{today.payers.first_payments.words}</p>}
          {today.payers.churn.words && <p className="inspect-note">{today.payers.churn.words}</p>}
        </section>
      )}

      <section className="card phone-hide gap-3 p-6">
        <h2 className="heading">Installs by source <span className="tag ml-2">{chip("28 d", "PostHog")}</span></h2>
        {!today ? <p className="text-muted">Loading installs…</p> : today.installs.length === 0 ? <p className="text-muted">No installs by source in the last 28 days.</p> : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {today.installs.map((s) => (
              <li key={s.name} className="flex items-baseline justify-between gap-3">
                <span>{s.name}</span>
                <span className="figure">{num(s.count)} · {pct(s.share)}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="card phone-hide gap-3 p-6">
        <h2 className="heading">Alerts</h2>
        {!today ? <p className="text-muted">Loading alerts…</p> : today.alerts.length === 0 ? <p className="text-muted">No alerts.</p> : (
          <ul className="m-0 flex list-none flex-col gap-3 p-0">
            {today.alerts.map((a) => (
              <li key={a.id} className="flex flex-col gap-2 border-t border-line pt-3 first:border-0 first:pt-0">
                <p>{a.text}</p>
                <button type="button" className="btn w-fit bg-bg" disabled={!app || busy === a.id} onClick={() => void make(a.id, a.ask)}>
                  {busy === a.id ? "Asking…" : "Make it a card (a model call, about $0.40)"}
                </button>
                <button type="button" className="btn w-fit bg-bg" disabled={busy === a.id} onClick={() => void snooze(a.id, a.key)}>Snooze 7 days</button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="phone-hide grid gap-3 lg:grid-cols-2">
        <div className="card gap-2 p-6">
          <h2 className="heading">Running</h2>
          {running.length === 0 ? <p className="text-muted">Nothing is running.</p> : running.map((c) => <p key={c.id}><Link href={cardLink(c.id)}>{c.title}</Link></p>)}
        </div>
        <div className="card gap-2 p-6">
          <h2 className="heading">Completed runs</h2>
          {finished.length === 0 ? <p className="text-muted">No completed runs on the board.</p> : finished.map((c) => <p key={c.id}><Link href={historyLink(c.id)}>{c.title}</Link> · {label(c.verdict ?? "finished")}</p>)}
          {answers > 0 && <Link className="text-sm" href="/queue#stage/answered">View {plural(answers, "recorded answer")}</Link>}
        </div>
      </section>

      <div className="phone-hide"><ContentFlow embedded /></div>
    </>
  );
}
