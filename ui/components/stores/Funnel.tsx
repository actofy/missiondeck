"use client";

import { num, pct } from "@/lib/format";
import { val, type Store } from "@/lib/stores";
import { Lab } from "../queue/bits";
import { Stat } from "./bits";

export default function Funnel({ s }: { s: Store }) {
  const f = s.funnel;
  return (
    <section className="sx-sec">
      <Lab note={f.period || undefined}>Funnel</Lab>
      {!f.any ? <p className="empty">{f.note || (s.id === "google_play" ? "Play shows no impressions or installs here until its stats export is connected." : "No impressions, page views or installs have been read for this store yet.")}</p> : (
        <div className="sx-stats">
          <Stat label="Impressions" value={val(f.impressions, num)} source={f.impressions.source} at={f.impressions.at} />
          <Stat label="Page views" value={val(f.page_views, num)} source={f.page_views.source} at={f.page_views.at} />
          <Stat label="Downloads" value={val(f.installs, num)} source={f.installs.source} at={f.installs.at} />
          <Stat label="Conversion" value={val(f.conversion, (v) => pct(v <= 1 ? v : v / 100))} source={f.conversion.source} at={f.conversion.at} />
        </div>
      )}
    </section>
  );
}
