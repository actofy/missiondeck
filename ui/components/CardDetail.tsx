import { usd } from "@/lib/format";
import type { Card } from "@/lib/types";
import { isDecision, label, lineFacts, publishText, runsText, stepText } from "@/lib/words";

function Row({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 border-t border-line py-2.5 sm:flex-row sm:gap-4">
      <dt className="label w-36 flex-none pt-1">{term}</dt>
      <dd className="m-0 min-w-0 flex-1">{children}</dd>
    </div>
  );
}

const List = ({ items }: { items: string[] }) => (
  <ul className="m-0 flex list-disc flex-col gap-1 pl-5">
    {items.map((t, i) => (
      <li key={i}>{t}</li>
    ))}
  </ul>
);

export default function CardDetail({ card: c, hideCritic }: { card: Card; hideCritic?: boolean }) {
  const facts = lineFacts(c);
  const decision = isDecision(c);
  return (
    <dl className="m-0 mt-2 flex flex-col">
      {!decision && c.result && <Row term="It promises">{c.result}</Row>}
      {decision && c.result && c.result !== c.question && <Row term="Recommended">{c.result}</Row>}
      <Row term="Why">
        {c.why}
        {c.cites.length > 0 && (
          <span className="mt-1 flex flex-wrap gap-1.5">
            {c.cites.map((q) => (
              <span key={q} className="rounded-full bg-track px-2 py-px font-mono text-xs text-nav">{q}</span>
            ))}
          </span>
        )}
      </Row>
      {facts.length > 0 && (
        <Row term="How it is judged">
          <List items={facts} />
        </Row>
      )}
      {c.basis && <Row term="Where the numbers came from">{c.basis}</Row>}
      {!decision && (
        <>
          <Row term="Steps">
            <ol className="m-0 flex list-decimal flex-col gap-1 pl-5">
              {c.steps.map((s, i) => (
                <li key={i}>{stepText(s)}</li>
              ))}
            </ol>
          </Row>
          <Row term="Will publish">{publishText(c)}</Row>
          <Row term="Will buy">
            {c.costs.buys.length ? (
              <List items={[...c.costs.buys.map((b) => `${label(b.provider)}: ${b.what}. Price ${b.unit_price}, at most ${usd(b.max_usd)}.`), `At most ${usd(c.costs.max_usd)} in all.`]} />
            ) : (
              "Nothing. Free sources only."
            )}
          </Row>
          <Row term="Runs">
            {runsText(c)}
            {c.show_me_first && ". You see the finished reels before anything posts."}
          </Row>
          <Row term="Checks">{c.checks.length ? <List items={c.checks} /> : "No checks listed."}</Row>
          <Row term="Its stopping rule">{c.kill_rule}</Row>
          <Row term="Limits">
            {c.locks.keys.length ? `Locks ${c.locks.keys.join(", ")} for ${c.locks.cooldown_days} days after it starts.` : "No locks."}
          </Row>
        </>
      )}
      {c.critic && !hideCritic && (
        <Row term="The critic">
          {c.critic.by === "model" ? "The model critic" : c.critic.by === "code" ? "The code check" : "A check"}
          {c.critic.score !== null && ` scored it ${c.critic.score.toFixed(1)}`}.
          {c.critic.reasons.length > 0 && <List items={c.critic.reasons} />}
        </Row>
      )}
    </dl>
  );
}
