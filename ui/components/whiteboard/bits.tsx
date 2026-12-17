import type { Mood } from "@/lib/whiteboard";
import { glyph } from "@/lib/whiteboard";

// Our own pixel robot, 12 × 9: b body, s shade, e eye.
const BOT = ["..bbbbbbbb..", ".bbbbbbbbbb.", ".bbebbbbebb.", ".bbebbbbebb.", "bbbbbbbbbbbb", ".bbbbbbbbbb.", ".ssssssssss.", ".b.b....b.b.", ".b.b....b.b."];
const CELLS = BOT.flatMap((row, y) => [...row].map((k, x) => (k === "." ? null : { k, x, y }))).filter((c): c is { k: string; x: number; y: number } => c !== null);

export function Robot({ mood = "ready", className = "" }: { mood?: Mood; className?: string }) {
  return (
    <span className={`bot ${mood} ${className}`} aria-hidden>
      <svg viewBox="0 0 12 9" shapeRendering="crispEdges">
        {CELLS.map((c) => <rect key={`${c.x}-${c.y}`} className={c.k} x={c.x} y={c.y} width={1.02} height={1.02} />)}
      </svg>
      {mood === "sleep" && <i className="zz">z</i>}
      {mood === "stuck" && <i className="bang">!</i>}
    </span>
  );
}

export function Glyph({ id, small = false, title }: { id: string; small?: boolean; title?: string }) {
  const [bg, text] = glyph(id);
  return <span className={`lg ${small ? "sm" : ""}`} style={{ background: bg }} title={title ?? id}>{text}</span>;
}

const ICON: Record<string, string> = {
  research: "M11 4.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM20 20l-4.2-4.2",
  market: "M4 20V10M10 20V5M16 20v-7M21 20H3",
  scripts: "M4 20h4L19 9l-4-4L4 16v4zM13.5 6.5l4 4",
  hooks: "M12 3.5l2.4 5 5.4.7-4 3.8 1 5.4-4.8-2.6-4.8 2.6 1-5.4-4-3.8 5.4-.7z",
  scenes: "M3.5 4.5h7v6h-7zM13.5 4.5h7v6h-7zM3.5 13.5h7v6h-7zM13.5 13.5h7v6h-7z",
  pictures: "M3.5 4.5h17v15h-17zM9 8.2a1.8 1.8 0 1 0 0 3.6 1.8 1.8 0 0 0 0-3.6zM20 16l-5-5-8 8.5",
  voice: "M9 6.5a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0zM5.5 11a6.5 6.5 0 0 0 13 0M12 17.5v3",
  render: "M3.5 5.5h17v13h-17zM10 9.5v5l4.5-2.5z",
  check: "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17zM8.3 12.3l2.6 2.6 5-5.4",
  post: "M3.5 5h17v15h-17zM3.5 10h17M8 3v4M16 3v4",
};
export function RoleIcon({ role }: { role: string }) {
  return (
    <span className="ic" aria-hidden>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round"><path d={ICON[role] ?? ICON.check} /></svg>
    </span>
  );
}

// A database drawn as a cylinder, filled to `fill` (0 to 1).
export function Cylinder({ fill, color }: { fill: number; color: string }) {
  const top = 18, h = 86, f = Math.max(0.04, Math.min(1, fill)), y = top + h * (1 - f);
  return (
    <svg className="cyl" viewBox="0 0 112 120" aria-hidden>
      <path d={`M6 ${top} v${h} a50 14 0 0 0 100 0 v-${h}`} fill="#fff" stroke="#2a2b31" strokeWidth={1.4} />
      <path d={`M6 ${y} v${top + h - y} a50 14 0 0 0 100 0 v-${top + h - y} a50 14 0 0 1 -100 0z`} fill={color} opacity={0.85} />
      <ellipse cx={56} cy={y} rx={50} ry={14} fill={color} opacity={0.55} />
      {[0.33, 0.66].map((k) => <path key={k} d={`M6 ${top + h * k} a50 14 0 0 0 100 0`} fill="none" stroke="#2a2b31" strokeWidth={1} opacity={0.5} />)}
      <ellipse cx={56} cy={top} rx={50} ry={14} fill="#fff" stroke="#2a2b31" strokeWidth={1.4} />
    </svg>
  );
}
