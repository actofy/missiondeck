import { historyHash } from "@/lib/tabs";
import type { TaskBrief } from "@/lib/types";
import { plural, usd } from "@/lib/format";
import { stepShort } from "@/lib/words";

export default function TaskBriefView({ brief: b }: { brief: TaskBrief }) {
  const facts = Object.entries(b.source.facts).filter(([, value]) => value);
  const source = b.source.reference;
  const decision = Boolean(b.question && !b.steps.length);
  return (
    <div className="task-brief">
      {b.description && <p>{b.description}</p>}
      <details>
        <summary>Task brief</summary>
        <dl>
          <dt>Source</dt><dd>{b.source.area || "Source not recorded"}{source && <> · {/^(m_[a-f0-9]{10})$/.test(source)
            ? <a href={historyHash(source)}>View source task</a> : source}</>}</dd>
          <dt>Request</dt><dd>{b.request}</dd>
          {b.outcome && b.outcome !== b.request && <><dt>Expected result</dt><dd>{b.outcome}</dd></>}
          {b.question && b.question !== b.request && <><dt>Decision needed</dt><dd>{b.question}</dd></>}
          {b.rationale && b.rationale !== b.description && <><dt>Background</dt><dd>{b.rationale}</dd></>}
          <dt>Inputs and evidence</dt><dd>{facts.length || b.evidence.length ? <ul>
            {facts.map(([key, value]) => <li key={key}><b>{key.replaceAll("_", " ")}</b> · {key === "source_url" && value.startsWith("https://")
              ? <a href={value} target="_blank" rel="noreferrer">{value}</a> : value}</li>)}
            {b.evidence.map((item, i) => <li key={i}>{item}</li>)}
          </ul> : "No separate evidence supplied."}</dd>
          <dt>Template</dt><dd>{b.template || "No template recorded"}{b.template_inferred && " (matched)"}{b.template_version != null && ` · v${b.template_version}`}
            {b.steps.length > 0 && <ol>{b.steps.map((step, i) => <li key={i}>{stepShort(step)}</li>)}</ol>}</dd>
          <dt>Scope</dt><dd>{decision ? "Decision only. This card has no execution steps." : <>{plural(b.limits.days, "day")} · {usd(b.limits.purchase_usd)} purchase ceiling
            {b.limits.model_usd !== null && ` · ${usd(b.limits.model_usd)} Claude ceiling`}
            {b.limits.publishes.length > 0 && <p>Daily channel limit · {b.limits.publishes.map(p => `${p.count} on ${p.channel}`).join(", ")}</p>}</>}</dd>
          {(!decision || b.acceptance.length > 0) && <><dt>Acceptance checks</dt><dd>{b.acceptance.length ? <ul>{b.acceptance.map(item => <li key={item}>{item}</li>)}</ul> : "No explicit checks recorded."}</dd></>}
        </dl>
      </details>
    </div>
  );
}
