import assert from "node:assert/strict";
import { test } from "node:test";
import { assignedTasks, openaiSummary, taskCost } from "../lib/task-costs.ts";
import { providerLine } from "../lib/agent.ts";
import type { AiUsage, ScheduleJob } from "../lib/types.ts";

test("zero, free receipts and sub-cent OpenAI spend have different explanations", () => {
  assert.match(openaiSummary({receipts:0, usd:0}), /No OpenAI receipts/);
  assert.match(openaiSummary({receipts:2, usd:0}), /receipts total \$0.00/);
  assert.match(openaiSummary({receipts:1, usd:.0012}), /below one cent/);
  assert.equal(taskCost(.0012), "$0.0012");
  assert.equal(taskCost(.000003), "<$0.0001");
  assert.equal(providerLine("OpenAI", {month_usd:.000003, cap_usd:100}), "OpenAI <$0.01 / $100");
});

test("assignments use saved routes, separate the optional panel and filter the card cost by provider", () => {
  const report: AiUsage = {app:"test", month:"2026-12", totals:{}, queue:[{mission_id:"m_a",title:"Mixed",status:"waiting",
    calls:[{role:"worker",model:"openai:gpt-test",note:null},{role:"parse",model:"claude-a",note:null}]}], tasks:[
      {provider:"anthropic", usd:1,receipts:1, mission_id:"m_a",title:"Mixed",models:[],scope:"workspace"},
      {provider:"openai", usd:.003,receipts:1, mission_id:"m_a",title:"Mixed",models:[],scope:"workspace"}], default_models:{},chatgpt_search:false};
  const jobs = [{id:"search.run",title:"Search run",enabled:false,calls:[{role:"parse",model:"claude-a"}],est_note:"No estimate yet"}] as ScheduleJob[];
  const gpt = assignedTasks(report,jobs,"openai");
  assert.deepEqual(gpt.map(t=>t.key),["m_a","chatgpt-search-off"]);
  assert.equal(gpt[0].cost,"$0.003 recorded this month");
  assert.equal(gpt[0].calls.length,1);
  const on = assignedTasks({...report,chatgpt_search:true},jobs,"openai");
  assert.deepEqual(on.map(t=>t.key),["m_a","search.run"]);
  assert.equal(on[1].state,"Schedule off");
  assert.deepEqual(assignedTasks({...report,chatgpt_search:null,queue:[]},jobs,"openai"),[]);
});
