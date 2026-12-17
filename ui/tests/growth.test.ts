import assert from "node:assert/strict";
import { test } from "node:test";
import { growthWork } from "../lib/growth.ts";
import type { Card, Queue } from "../lib/types.ts";

test("growth work uses the approved metric and omits deferred or unrelated cards", () => {
  const card = (id: string, metric: string, later=false) => ({ id, later, lines: { metric } }) as Card;
  const queue = { paused:[card("one","install_to_trial")], waiting:[card("no","views"),card("deferred","mrr",true),card("two","payers")], running:[],results:[] } as Queue;
  assert.deepEqual(growthWork(queue).map((r) => [r.card.id,r.unit]), [["one","%"],["two",""]]);
  assert.deepEqual(growthWork(undefined), []);
});
