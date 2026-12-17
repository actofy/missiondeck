"use client";

import { useMemo } from "react";
import { useEngine, useZone } from "@/lib/engine";
import { normalizeEditing } from "@/lib/editing";
import { pctWhole, plural, when } from "@/lib/format";
import EditingGaps from "../editing/EditingGaps";
import EditingMap from "../editing/EditingMap";
import { Section, StatBoxes } from "../engine/parts";
import { ChapterHead, Counter, SubHead } from "./bits";

// Our own reels against the market: the top numbers, the pass line, the map and the gaps.
export default function OurReels() {
  const { data, app: chosen } = useEngine();
  const ed = useMemo(() => normalizeEditing(data.editing), [data.editing]);
  const zone = useZone();
  const app = ed.app || data.flow?.app || chosen;
  const { totals, pass_line } = ed;
  const empty = ed.items.length === 0 && totals.posts === 0;

  return (
    <Section id="ours" className="span-all">
      <ChapterHead id="ours-h" eyebrow="our own reels" title="Our reels against the market"
        blurb="How our posts held their viewers, and the places where the market wins and we have posted none." />
      <StatBoxes
        className="grid-cols-2 lg:grid-cols-4"
        items={[
          { k: "posts", v: <Counter value={totals.posts} /> },
          { k: "measured", v: <Counter value={totals.measured} /> },
          { k: "above the line", v: <Counter value={totals.above_line} /> },
          { k: "median hold", v: totals.median_hold !== null && totals.median_hold !== undefined ? pctWhole(totals.median_hold) : "Unknown" },
        ]}
      />
      <p className="reading -mt-1 text-sm text-muted">
        {typeof pass_line.value === "number"
          ? `The pass line is ${pctWhole(pass_line.value)} held${pass_line.kind ? `, ${pass_line.kind}` : ""}${pass_line.channel ? ` on ${pass_line.channel}` : ""}${typeof pass_line.kill === "number" ? `; below ${pctWhole(pass_line.kill)} a reel is stopped` : ""}.`
          : "The pass line is not set yet."}
        {totals.last_pull ? ` Results last pulled ${when(totals.last_pull, zone)}.` : ""}
        {empty ? " No posts have been read yet, so the map below is empty." : ""}
      </p>
      <div className="mt-4 grid items-start gap-10 4xl:grid-cols-2 4xl:gap-6">
        <section aria-labelledby="ours-map-h" className="flex min-w-0 flex-col gap-3">
          <SubHead id="ours-map-h" eyebrow="hold map" title="How long each reel held its viewers" />
          <EditingMap ed={ed} app={app} />
        </section>
        <section aria-labelledby="ours-gaps-h" className="flex min-w-0 flex-col gap-3">
          <SubHead id="ours-gaps-h" eyebrow="gap grid" title={`${plural(totals.gaps, "place")} where the market wins and we have posted none`} />
          <EditingGaps ed={ed} app={app} />
        </section>
      </div>
    </Section>
  );
}
