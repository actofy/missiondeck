import type { BlockForm } from "@/lib/pipeline";

// What the studio is looking at: a step of the flow on the canvas, a saved block, or a unit a new block is being made of. Nothing: the flow itself.
export type Seed = { form: BlockForm; why: string; problem?: string }; // a drafted block, opened in the editor unsaved
export type Focus = { kind: "step"; key: string } | { kind: "block"; id: string } | { kind: "unit"; name: string; seed?: Seed } | null;

export const DRAG_TYPE = "application/x-cc-step"; // a library item dragged onto the canvas carries its step name: a unit, "block:<id>" or "part:<id>"

// A node takes the colour of its unit's group, by the group's place in the engine's list (the names are the engine's, never spelled here).
const HUES = ["#6ea8ff", "#b8a6ff", "#ff8fc7", "#5ed3a0", "#f2a541", "#5fd4e6", "#e3c58f", "#ff9d7a"];
export const NEUTRAL = "#9fb6d6";
export const hueOf = (group: string | null | undefined, groups: string[]): string => {
  const i = group ? groups.indexOf(group) : -1;
  return i < 0 ? NEUTRAL : HUES[i % HUES.length];
};

const PATHS: Record<string, React.ReactNode> = {
  text: <path d="M3 4h10M3 8h10M3 12h6" />,
  image: <><rect x="2.5" y="3" width="11" height="10" rx="2" /><path d="M2.8 11.2 6 8l2.5 2.5L10.2 9l3 2.8" /><circle cx="10.3" cy="6.2" r=".9" /></>,
  speech: <path d="M3 6.5v3M5.5 4.5v7M8 2.5v11M10.5 5v6M13 6.5v3" />,
  vision: <><path d="M1.5 8S3.9 3.8 8 3.8 14.5 8 14.5 8 12.1 12.2 8 12.2 1.5 8 1.5 8Z" /><circle cx="8" cy="8" r="1.8" /></>,
  code: <path d="M6 4.5 2.5 8 6 11.5M10 4.5 13.5 8 10 11.5" />,
  part: <path d="m8 2.5 5.5 2.8L8 8.1 2.5 5.3 8 2.5ZM2.5 8.2 8 11l5.5-2.8M2.5 10.9 8 13.7l5.5-2.8" />,
  start: <path d="M9 1.8 3.5 9H8l-1 5.2L12.5 7H8l1-5.2Z" />,
  end: <path d="m3.5 8.5 3 3 6-7" />,
  spark: <path d="m8 1.8 1.5 4.2 4.2 1.5-4.2 1.5L8 13.2 6.5 9 2.3 7.5 6.5 6 8 1.8Z" />,
  plus: <path d="M8 3v10M3 8h10" />,
  down: <path d="m4 6 4 4 4-4" />,
  check: <path d="m3.5 8.5 3 3 6-7" />,
  undo: <path d="M6 4 2.5 7.5 6 11M3 7.5h6.5a4 4 0 0 1 0 8H8" transform="translate(0 -2)" />,
  tidy: <path d="M2.5 3.5h4v4h-4zM9.5 8.5h4v4h-4zM6.5 5.5h3v5" />,
  panel: <><rect x="2" y="3" width="12" height="10" rx="2" /><path d="M6.5 3v10" /></>,
  close: <path d="m4 4 8 8M12 4l-8 8" />,
  earlier: <path d="M9.5 3.5 5 8l4.5 4.5M5.5 8H13" />,
  later: <path d="M6.5 3.5 11 8l-4.5 4.5M10.5 8H3" />,
  unknown: <><circle cx="8" cy="8" r="5.5" /><path d="M6.6 6.4a1.5 1.5 0 1 1 2.2 1.3c-.5.3-.8.6-.8 1.2M8 11.2v.1" /></>,
};

// The picture for a kind of work (who does a unit's job), or one of the studio's own controls. Decoration only: the words beside it say the same.
export function Glyph({ kind, size = 16 }: { kind: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {PATHS[kind] ?? PATHS.unknown}
    </svg>
  );
}
