import assert from "node:assert/strict";
import { test } from "node:test";
import { engineUpstream } from "../lib/engineRead.ts";
import { findingLine } from "../lib/improve.ts";

test("today's reads stay on v1 and the new engine stays on v2", () => {
  assert.equal(engineUpstream("http://127.0.0.1:3440", ["status"], ""), "http://127.0.0.1:3440/api/v1/status");
  assert.equal(engineUpstream("http://127.0.0.1:3440", ["v2", "lanes"], "?app=demo"), "http://127.0.0.1:3440/api/v2/lanes?app=demo");
  assert.equal(engineUpstream("http://127.0.0.1:3440", ["v2", "system"], ""), "http://127.0.0.1:3440/api/v2/system");
  assert.equal(engineUpstream("http://127.0.0.1:3440", ["v2", ".."], ""), null);
});

test("a finding names its evidence and does not offer a trial that was not run", () => {
  assert.equal(
    findingLine({ kind: "finding", task: "Explain", text: "Installs fell.", evidence_ids: ["obs_1"], trial: null }),
    "Installs fell. 1 piece of evidence.",
  );
  assert.equal(
    findingLine({ kind: "change", task: "Fix", change: "Shorten the prompt.", evidence_ids: ["c1", "c2"], trial: { asked: true, ran: false } }),
    "Shorten the prompt. 2 pieces of evidence. A trial waits until the improvement allowance is set.",
  );
});
