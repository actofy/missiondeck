// The pass-and-stop chart on a card, drawn to scale from the card's own lines and any reads.
export type Lines = { metric: string | null; baseline: number | null; pass: number | null; stop: number | null; min_sample: number | null; decide_on: string | null };
export type Read = { label: string; value: number };
export type Geometry = {
  W: number; H: number; left: number; right: number; max: number;
  y: (v: number) => number;
  guides: { key: "pass" | "stop" | "baseline"; value: number; y: number }[];
  points: { x: number; y: number; label: string; value: number }[];
  ticks: { value: number; y: number }[];
};

// null when the card has no pass or stop line to draw.
export function chartGeometry(lines: Lines, reads: Read[], W = 420, H = 170): Geometry | null {
  const vals = [lines.pass, lines.stop, lines.baseline].filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  if (lines.pass === null && lines.stop === null) return null;
  const all = [...vals, ...reads.map((r) => r.value)];
  const top = Math.max(...all, 0);
  const max = top > 0 ? top * 1.15 : 1;
  const left = 44;
  const right = 12;
  const tp = 12;
  const bt = 26;
  const ph = H - tp - bt;
  const y = (v: number) => tp + (1 - v / max) * ph;
  const guides: Geometry["guides"] = [];
  for (const key of ["pass", "stop", "baseline"] as const) {
    const v = lines[key];
    if (typeof v === "number" && Number.isFinite(v)) guides.push({ key, value: v, y: y(v) });
  }
  const n = Math.max(reads.length, 1);
  const pw = W - left - right;
  const points = reads.map((r, i) => ({ x: left + ((i + 0.5) * pw) / n, y: y(r.value), label: r.label, value: r.value }));
  return { W, H, left, right, max, y, guides, points, ticks: [0, max].map((value) => ({ value, y: y(value) })) };
}
