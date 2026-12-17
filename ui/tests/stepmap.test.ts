import assert from "node:assert/strict";
import { test } from "node:test";
import { chartGeometry } from "../lib/chart.ts";
import { costOf, edgeClass, edgePath, layout, mapWidth, modelsOf, nodeStates, workerKind } from "../lib/stepmap.ts";
import type { RunEvent } from "../lib/types.ts";

const ev = (o: Partial<RunEvent>): RunEvent => ({ id: 1, at: "2026-12-06T10:00:00Z", kind: "note", step: null, text: "", cost_usd: 0, data: null, ...o });

test("each step is its own column, left to right", () => {
  assert.deepEqual(layout(3), [{ col: 0, row: 0 }, { col: 1, row: 0 }, { col: 2, row: 0 }]);
  assert.deepEqual(layout(0), []);
  assert.equal(mapWidth(3), 3 * 112 + 2 * 30);
  assert.equal(mapWidth(0), 0);
});

test("an edge leaves the right side of one node and enters the left side of the next", () => {
  const p = edgePath({ x: 0, y: 0, w: 100, h: 40 }, { x: 130, y: 60, w: 100, h: 40 });
  assert.equal(p, "M100 20C115 20 115 80 130 80");
});

test("edge colour follows the step it leads to", () => {
  assert.equal(edgeClass("done", "running"), "live");
  assert.equal(edgeClass("done", "done"), "on");
  assert.equal(edgeClass("done", "todo"), "");
  assert.equal(edgeClass("todo", "todo"), "");
  assert.equal(edgeClass("skip", "waiting"), "on");
});

test("states map to the map's words; the first stop for the owner is amber", () => {
  const steps = [{ state: "done" as const }, { state: "paused" as const }, { state: "todo" as const }];
  assert.deepEqual(nodeStates(steps, "preview", "you"), ["done", "gate", "todo"]);
  assert.deepEqual(nodeStates(steps, null, "running"), ["done", "waiting", "todo"]);
  assert.deepEqual(nodeStates([{ state: "failed" }, { state: "stalled" }, { state: "canceled" }, { state: "running" }], null, "running"), ["stopped", "blocked", "skip", "running"]);
  assert.deepEqual(nodeStates([{ state: "done" }], "handoff", "you"), ["done"]);
});

test("the model comes from the step's own model events", () => {
  const evs = [ev({ kind: "model", data: { role: "writer", model: "claude-sonnet-5-5" } }), ev({ kind: "note" }), ev({ kind: "model", data: { model: "claude-sonnet-5-5" } }), ev({ kind: "model", data: { model: "local:qwen3:8b" } }), ev({ kind: "model", data: null })];
  assert.deepEqual(modelsOf(evs), ["claude-sonnet-5-5", "local:qwen3:8b"]);
  assert.deepEqual(modelsOf([]), []);
  assert.equal(workerKind("product.handoff", []), "Brief");
  assert.deepEqual(modelsOf([ev({ kind:"agent", step:"agent.code", text:"Starting Claude Code (claude-sonnet-5-5), at most $5.00" }),
    ev({kind:"agent", step:"agent.code", text:"Grep files"}), ev({kind:"agent", step:"agent.code", data:{model:"claude-sonnet-5-5"}})]), ["claude-sonnet-5-5"]);
  assert.equal(workerKind("reels.make", evs), "Model");
  assert.equal(workerKind("reels.check_all", []), "Check");
  assert.equal(workerKind("web.result", []), "Code");
  assert.equal(costOf([ev({ cost_usd: 0.1 }), ev({ cost_usd: 0.2 })]), 0.3);
});

test("the chart is drawn to scale", () => {
  assert.equal(chartGeometry({ metric: "m", baseline: null, pass: null, stop: null, min_sample: null, decide_on: null }, []), null);
  const g = chartGeometry({ metric: "m", baseline: 0, pass: 10, stop: 2, min_sample: 100, decide_on: null }, [{ label: "a", value: 5 }])!;
  assert.ok(g.y(10) < g.y(5) && g.y(5) < g.y(2) && g.y(2) < g.y(0));
  assert.equal(Math.round(g.y(0)), g.H - 26);
  assert.equal(g.guides.map((x) => x.key).join(), "pass,stop,baseline");
  assert.equal(g.points.length, 1);
  assert.ok(g.points[0].x > g.left && g.points[0].x < g.W - g.right);
  // a read above the pass line stretches the scale rather than leaving the chart
  const h = chartGeometry({ metric: "m", baseline: 0, pass: 10, stop: 0, min_sample: null, decide_on: null }, [{ label: "a", value: 40 }])!;
  assert.ok(h.y(40) >= 12);
});
