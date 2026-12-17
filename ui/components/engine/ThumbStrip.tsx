"use client";

import type { HTMLAttributes } from "react";
import { Tag, Thumb } from "../market/bits";

// The narrow strip of picture buttons beside a map. The one the Market screen has, with its words passed in.
export const MAP_GRID = "grid gap-3 lg:grid-cols-[150px_minmax(0,1fr)_340px] xl:grid-cols-[170px_minmax(0,1fr)_360px]";

export default function ThumbStrip({
  ariaLabel,
  tag,
  empty,
  items,
  selectedId,
  onChoose,
  ...rest
}: {
  ariaLabel: string;
  tag: string;
  empty: string;
  items: { id: string; label: string; src: string | null; code?: string | null }[];
  selectedId: string | null;
  onChoose: (id: string) => void;
} & Omit<HTMLAttributes<HTMLElement>, "onChoose">) {
  return (
    <section aria-label={ariaLabel} className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-3 lg:max-h-[calc(var(--map-h)+6rem)] lg:overflow-y-auto" {...rest}>
      <Tag>{tag}</Tag>
      {items.length === 0 ? (
        <p className="text-sm text-muted">{empty}</p>
      ) : (
        <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(40px,1fr))] gap-1.5 p-0">
          {items.map((i) => (
            <li key={i.id} className="flex">
              <button type="button" aria-label={i.label} aria-pressed={i.id === selectedId} onClick={() => onChoose(i.id)} className={`block w-full rounded-[3px] border-0 bg-transparent p-0 ${i.id === selectedId ? "ring-2 ring-accent ring-offset-1 ring-offset-panel" : ""}`}>
                <Thumb src={i.src} code={i.code} size={[40, 54]} className="w-full rounded-[3px]" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
