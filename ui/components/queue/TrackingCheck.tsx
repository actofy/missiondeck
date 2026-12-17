import { useZone } from "@/lib/engine";
import { when } from "@/lib/format";
import type { BillingFollowup } from "@/lib/types";
import { checkTitle } from "@/lib/billing";

const labels:Record<string,string> = {
  pending:"Scheduled", waiting:"Awaiting evidence", running:"Checking", confirmed:"Verified for the sampled period",
  regressed:"Mismatch found", inconclusive:"Inconclusive", cancelled:"Cancelled", unavailable:"Unavailable", missing:"Awaiting evidence",
};
export default function TrackingCheck({check,compact=false}:{check?: BillingFollowup | null; compact?:boolean}) {
  const zone = useZone();
  if (!check) return null;
  return <section className={compact ? "grid gap-2" : "inspect-pane work-finding"} aria-label="Purchase tracking verification">
    <span className="eyebrow">{checkTitle(check.scope)}</span>
    <h3>{labels[check.state] || check.state}</h3>
    {check.due_at && <p>Next check · <time dateTime={check.due_at}>{when(check.due_at,zone)}</time></p>}
    {check.checked_at && <p>Last checked · <time dateTime={check.checked_at}>{when(check.checked_at,zone)}</time></p>}
    <p>{check.summary}</p>
    <details open={!compact || undefined}><summary>What is being verified</summary><ul className="activity-list">
      {([["RevenueCat → PostHog",check.delivery],["PostHog → Command Center",check.collector]] as const).map(([name,leg])=><li key={name}><b>{name}</b>
        <small>{labels[leg.state] || leg.state} · {leg.summary}</small></li>)}</ul>
      <p className="inspect-note">{check.attempts} of {check.max_attempts} checks started. A quiet period cannot prove that a purchase arrived.</p>
    </details></section>;
}
