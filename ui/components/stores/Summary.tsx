"use client";

import { num } from "@/lib/format";
import { NOT_READ, shortDate, STORE_NAME, stars, val, type Store } from "@/lib/stores";
import { Stat } from "./bits";

export default function Summary({ s, fetchBtn }: { s: Store; fetchBtn: boolean }) {
  const { rating, ratings } = s.summary;
  return (
    <section className="sx-card" aria-label={`${STORE_NAME[s.id]} summary`}>
      <h2>{STORE_NAME[s.id]}</h2>
      <div className="sx-stats">
        <Stat label="Rating" value={rating.value === null ? NOT_READ : stars(rating.value)} source={rating.source} at={rating.at} />
        <Stat label="Ratings" value={val(ratings, num)} source={ratings.source} at={ratings.at} />
        {s.summary.version && <Stat label="Live version" value={s.summary.version} source={s.summary.source} at={s.summary.last_read_at} />}
        {s.summary.editable && <Stat label="Next version in App Store Connect" value={s.summary.editable} />}
        {s.summary.band && <Stat label="Installs" value={`${s.summary.band}`} source={s.summary.source} at={s.summary.last_read_at} />}
        <Stat label="Last read" value={shortDate(s.summary.last_read_at) || "Never"} />
      </div>
      {fetchBtn && <p className="os">Some of this store has not been read. See its sources below.</p>}
    </section>
  );
}
