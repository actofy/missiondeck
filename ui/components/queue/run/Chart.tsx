import { chartGeometry, type Read } from "@/lib/chart";
import { figure, plural } from "@/lib/format";
import type { Card } from "@/lib/types";
import { metricName } from "@/lib/words";

export default function Chart({ card, reads }: { card: Card; reads: Read[] }) {
  const g = chartGeometry(card.lines, reads);
  if (!g) return null;
  const f = (v: number) => figure(card.lines.metric, v);
  const col = { pass: "var(--green)", stop: "var(--amber)", baseline: "var(--faint)" } as const;
  return (
    <svg className="chart" viewBox={`0 0 ${g.W} ${g.H}`} width="100%" style={{ maxWidth: g.W }} role="img" aria-label={`${metricName(card.lines.metric ?? "result")}: pass ${card.lines.pass ?? "none"}, stop ${card.lines.stop ?? "none"}, ${plural(reads.length, "read")}`}>
      {g.ticks.map((t) => <g key={t.value}><line x1={g.left} x2={g.W - g.right} y1={t.y} y2={t.y} stroke="var(--line)" /><text x={g.left - 6} y={t.y + 4} textAnchor="end">{f(t.value)}</text></g>)}
      {g.guides.map((q, i) => (
        <g key={q.key}>
          <line x1={g.left} x2={g.W - g.right} y1={q.y} y2={q.y} stroke={col[q.key]} strokeDasharray="5 4" strokeWidth={1.4} />
          <text x={g.left + 4} y={q.y + (i === 1 ? 14 : -5)} style={{ fill: col[q.key] }}>{q.key} {f(q.value)}</text>
        </g>
      ))}
      {g.points.length > 1 && <polyline fill="none" stroke="var(--accent)" strokeWidth={1.5} points={g.points.map((p) => `${p.x},${p.y}`).join(" ")} />}
      {g.points.map((p, i) => <g key={i}><circle cx={p.x} cy={p.y} r={5.5} fill="var(--accent)" /><text className="v" x={p.x + 9} y={p.y - 7}>{f(p.value)}</text><text x={p.x} y={g.H - 8} textAnchor="middle">{p.label}</text></g>)}
    </svg>
  );
}
