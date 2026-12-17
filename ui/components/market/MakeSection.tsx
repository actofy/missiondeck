"use client";

import { useEngine } from "@/lib/engine";
import { EngineDown } from "../engine/parts";
import MixPanel from "../MixPanel";
import StudioSection from "../StudioSection";
import { GROUPS, Group } from "./PartsGroup";

// The older ways to make a card, kept closed: stored parts of one chapter, and the person-to-camera studio.
export default function MakeSection() {
  const { data, failed } = useEngine();
  const d = data.parts;
  return (
    <details id="make" className="group scroll-mt-20">
      <summary className="flex cursor-pointer list-none items-end justify-between gap-4 rounded-xl border border-card-line bg-card p-5 transition-colors hover:border-ctrl-line group-open:rounded-b-none [&::-webkit-details-marker]:hidden">
        <span className="flex min-w-0 flex-col gap-1.5">
          <span className="tag">older ways</span>
          <span className="font-display text-[clamp(22px,2.2vw,28px)] font-semibold leading-[1.15] tracking-[-0.015em]">Other ways to make a card</span>
          <span className="reading text-sm text-muted">
            These make a card from stored parts of one chapter (an opening, a story and an ending), or a reel with a person talking to the camera on a paid video engine.
          </span>
        </span>
        <span aria-hidden="true" className="shrink-0 rounded-md border border-ctrl-line px-2.5 py-1 text-[13px] text-muted">
          <span className="group-open:hidden">Show</span><span className="hidden group-open:inline">Hide</span>
        </span>
      </summary>
      <div className="flex flex-col gap-5 rounded-b-xl border border-t-0 border-card-line bg-card p-5">
      {failed && !d && (
        <EngineDown className="mt-4" />
      )}
      {!d ? (
        !failed && <p role="status" className="mt-4 animate-pulse text-muted">Loading the parts…</p>
      ) : (
        <div className="mt-5 grid items-start gap-6 4xl:grid-cols-3">
          <p className="reading text-muted 4xl:col-span-3">Results are from {d.channel_name} posts. A part needs {d.min_posts} posts with views before its numbers count.</p>
          {GROUPS.map((g) => <Group key={g.kind} spec={g} data={d} />)}
          <div className="4xl:col-span-3"><MixPanel /></div>
        </div>
      )}
      <div className="mt-6"><StudioSection /></div>
      </div>
    </details>
  );
}
