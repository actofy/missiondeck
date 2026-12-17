"use client";

import { useEngine } from "@/lib/engine";
import { plural, usd } from "@/lib/format";
import type { Placed } from "@/lib/queue";
import { quoteLines } from "@/lib/runs";
import { isDecision, label, scoreText, stepShort, summaryLine, yesCovers } from "@/lib/words";
import CardDetail from "../CardDetail";
import Decide from "../Decide";
import { SourcePlan } from "./WorkFindings";
import HowItRuns from "./HowItRuns";
import Sheet from "./Sheet";
import { IcBad, IcOk } from "./bits";

function CriticLine({ placed }: { placed: Placed }) {
  const c = placed.card.critic;
  if (!c || typeof c.score !== "number") return null;
  const mark = c.pass_mark ?? 8;
  const low = c.score < mark;
  return (
    <li>
      <b>Critic</b> {scoreText(c.score)} of 10. Shown, never blocks.
      {c.asked_by_owner && low ? ` Cards it proposes itself need ${scoreText(mark)}; you asked for this one, so it is here for you to judge.` : ""}
      {c.reasons.length > 0 && <ul className="ul" style={{ marginTop: 4 }}>{c.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}
    </li>
  );
}

// The brief: why the card exists, the critic, what the yes covers and where it stops for the owner.
function Brief({ placed }: { placed: Placed }) {
  const { card } = placed;
  const t = useEngine().data.templates?.find((x) => x.id === card.template);
  const stops = [
    ...(card.run?.show_me_first ?? card.show_me_first ? ["your look at the finished work before it posts"] : []),
    ...(card.run?.ask_before ?? []).map((s) => stepShort(s)),
  ];
  return (
    <div className="brief">
      <span className="lab">Approval and checkpoints</span>
      {!card.brief && <p>{card.why ?? placed.why ?? summaryLine(card)}</p>}
      <ul>
        <li><b>Your yes covers</b> {card.billing_scope?.repair_scope ? `The billing investigation and one confirmed collector repair in ${card.billing_scope.repair_scope.repo}. The repair can use up to ${usd(card.billing_scope.repair_scope.max_usd)} and open a draft pull request.` : t?.covers ? `${t.covers}.`.replace(/\.\.$/, ".") : yesCovers(card).slice(0, 3).join(" ")}</li>
        <li><b>It stops for you at</b> {card.billing_scope?.repair_scope ? "a draft pull request, missing evidence or a change outside the approved scope." : stops.length ? `${stops.join(", ")}.` : "nothing. It runs to its limits."}</li>
        <CriticLine placed={placed} />
        {card.completion_policy && <li><b>Required to close</b>
          <ul>{card.completion_policy.checks.map((c,i)=><li key={i}>{c.label}{c.kind==="metric" && c.window_days ? ` · up to ${c.window_days} complete days` : ""}</li>)}</ul>
          {card.completion_policy.release && <p>Record the release and its production acceptance result.</p>}
          {!!card.completion_policy.observe_hours && <p>Observe for at least {card.completion_policy.observe_hours} hours after the work finishes.</p>}</li>}
        {card.engineering_brief && <li><details><summary>Implementation and acceptance criteria</summary>
          <p><b>Repository</b> {card.engineering_brief.repo_label}</p>
          {card.engineering_brief.root_cause && <p><b>Working hypothesis</b> {card.engineering_brief.root_cause}</p>}
          <ol>{card.engineering_brief.plan?.map((s,i)=><li key={i}>{s}</li>)}</ol>
          <p><b>Tests</b> {card.engineering_brief.tests?.join(" · ")}</p>
          <p><b>Expected outcome</b> {card.engineering_brief.success_note}</p>
          <p>Close after the shipped version passes its production check and the observation window ends.</p>
        </details></li>}
        {card.billing_scope && <li><SourcePlan scope={card.billing_scope} /></li>}
        {card.series && card.series.people.length > 0 && (
          <li>
            <b>The series</b>
            <ul className="ul" style={{ marginTop: 4 }}>
              {card.series.people.map((p) => (
                <li key={p.email}>
                  {p.name} ({p.email}). {p.why}
                  <ul className="ul">
                    {p.touches.map((t) => (
                      <li key={`${p.email}-${t.day}-${t.channel}`}>Day {t.day}, {t.channel}: {t.channel === "email" ? t.subject : "call brief"}</li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          </li>
        )}
      </ul>
    </div>
  );
}

function Pbar({ placed, onDone }: { placed: Placed; onDone: (t: string) => void }) {
  const { card } = placed;
  const locked = !!useEngine().data.templates?.find((x) => x.id === card.template)?.locked;
  const run = card.run;
  const q = card.quote;
  const pf = card.preflight;
  const bad = pf ? pf.items.filter((i) => !i.ok) : [];
  const plan = !card.question || card.steps.length > 0;
  const block = bad[0] ?? null;
  const picks = run
    ? [run.show_me_first || locked ? "Look first" : "No look first", run.ask_before.length ? `asks before ${run.ask_before.map(stepShort).join(", ")}` : "asks before nothing"].join(" · ")
    : null;
  const lines = q ? quoteLines(q) : [];
  return (
    <div className="pbar">
      {run && (
        <div className="pb-i">
          <span className="lab">Your picks</span>
          <b>{picks}</b>
          <span className="sub">Up to {plural(run.retries, "try", "tries")} a step · Claude at most {usd(run.claude_max_usd)}{card.template_version ? ` · template v${card.template_version}` : ""}</span>
        </div>
      )}
      {q && (
        <div className="pb-i">
          <span className="lab">Quote</span>
          <b>{lines[0].replace(/ It stops and asks before passing it\.$/, "")}</b>
          <span className="sub">{lines.slice(1).join(" ") || "It stops and asks before passing it."}</span>
        </div>
      )}
      {pf && (
        <div className="pb-i">
          <span className="lab">Preflight</span>
          <b>{pf.ok ? <><IcOk /> Ready</> : <><IcBad /> {bad.length === 1 ? "1 thing missing" : `${bad.length} things missing`}</>}</b>
          <span className="sub">{pf.ok ? `${pf.items.length} checks passed` : bad.map((i) => `${i.name}${i.fix ? `: ${i.fix}` : ""}`).join(" · ")}</span>
        </div>
      )}
      <div className="pb-go">
        <Decide variant="q" card={card} onDone={onDone} yesLabel={card.billing_scope?.repair_scope ? "Approve investigation and scoped repair" : card.billing_scope ? "Approve investigation only" : plan ? "Approve and run" : "Yes"} blockedWhy={plan && block ? `${block.name}${block.fix ? `. ${block.fix}` : ""}` : null} />
      </div>
    </div>
  );
}

function Question({ placed, onDone }: { placed: Placed; onDone: (t: string) => void }) {
  const { card } = placed;
  const c = card.critic;
  return (
    <div className="pad dec">
      <div>
        <span className="lab">The question</span>
        <p className="q">{card.question}</p>
        {!card.brief && card.why && <p className="muted">{card.why}</p>}
        <Decide variant="q" card={card} onDone={onDone} yesLabel="Yes" />
      </div>
      <div>
        {c && typeof c.score === "number" && (
          <div className="box">
            <span className="lab">Critic <span>shown, never blocks</span></span>
            <div className="critic"><span className="score">{scoreText(c.score)}</span><p className="muted" style={{ fontSize: 13 }}>{c.reasons.length ? c.reasons.join(" ") : "Scored out of 10."}</p></div>
          </div>
        )}

      </div>
    </div>
  );
}

export default function PlanView({ placed, onDone }: { placed: Placed; onDone: (t: string) => void }) {
  const { card, bucket } = placed;
  if (isDecision(card) && bucket === "waiting") return <Question placed={placed} onDone={onDone} />;
  const waiting = bucket === "waiting";
  return (
    <>
      <div className="plan">
        <Brief placed={placed} />
        {card.pause_reason && placed.phase === "blocked" && <p className="today"><b>Paused:</b> {card.pause_reason}</p>}
        {bucket === "running" && <p className="muted">Day {Math.max(card.day ?? 0, 1)} of {card.days} · Spent {usd(card.costs.spent_usd)} of at most {usd(card.costs.max_usd)} on purchases.</p>}
        {isDecision(card) && !waiting && card.result && <p className="q">{card.result}</p>}
        <div className="plan-cols">
          <div className="plan-col">
            <Sheet card={card} />
            {!card.sheet && !isDecision(card) && <p className="empty">{label(card.lane)} · {summaryLine(card)}</p>}
          </div>
          <div className="plan-col">
            {waiting && card.run && card.steps.length > 0 && <HowItRuns card={card} onDone={onDone} />}
          </div>
        </div>
        <details>
          <summary>The whole card</summary>
          <CardDetail card={card} hideCritic={typeof card.critic?.score === "number"} />
        </details>
      </div>
      {waiting && <Pbar placed={placed} onDone={onDone} />}
    </>
  );
}
