import { usd2 } from "./format.ts";
import type { BillingFollowup, BillingScope, Card } from "./types";

export function cachePermission(scope?: BillingScope | null) {
  const cache = scope?.repair_scope?.local_cache;
  return cache ? `This can also refresh ${cache.series.length} local billing series for up to ${cache.max_days} completed days from verified PostHog readings.` : null;
}

export function billingApproval(card: Pick<Card, "billing_scope" | "quote">): string[] | null {
  if (!card.billing_scope) return null;
  const repair = card.billing_scope.repair_scope;
  if (!repair) return [
    "Check RevenueCat, Supabase and PostHog and review the historical evidence with the model.",
    "A confirmed code repair needs its own approval.",
  ];
  const cache = cachePermission(card.billing_scope);
  return [
    `Check the payment evidence. If the collector omits paid events, start one coding task in ${repair.repo} with up to ${usd2(repair.max_usd)} for the repair.`,
    ...(cache ? [cache] : []),
    ...(card.quote ? [`Total model allowance for the investigation and conditional repair is ${usd2(card.quote.total_max_usd)}.`] : []),
    "Review any draft pull request before merge and deployment. The investigation checks a subsequent production purchase before closing as verified.",
  ];
}

export function checkTitle(scope: BillingFollowup["scope"]) {
  if (scope === "collector_release") return "Collector release follow-up";
  if (scope === "local_collector_verification") return "Historical correction follow-up";
  if (scope === "billing_plan_observation") return "Purchase delivery follow-up";
  return "Purchase tracking check";
}
