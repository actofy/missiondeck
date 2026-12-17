import assert from "node:assert/strict";
import {test} from "node:test";
import {billingApproval, checkTitle} from "../lib/billing.ts";

test("the billing confirmation quotes the actual signed scope", () => {
  const quote = {claude_max_usd:0,buys_max_usd:0.35,total_max_usd:2.35,typical_usd:null,typical_n:0};
  const approved = billingApproval({billing_scope:{repair_scope:{repo:"command-center",model:"claude",max_usd:2}},quote});
  assert.match(approved!.join(" "), /command-center.*\$2\.00.*\$2\.35/);
  assert.match(approved!.join(" "), /subsequent production purchase/);
  assert.match(billingApproval({billing_scope:{},quote})!.join(" "), /needs its own approval/);
  assert.equal(billingApproval({}),null);
});

test("a healthy historical replay is never presented as a shipped code change", () => {
  assert.equal(checkTitle("billing_plan_observation"),"Purchase delivery follow-up");
  assert.equal(checkTitle("collector_release"),"Collector release follow-up");
  assert.equal(checkTitle("local_collector_verification"),"Historical correction follow-up");
});
