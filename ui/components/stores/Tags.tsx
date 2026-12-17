"use client";

import type { Store } from "@/lib/stores";
import { Lab } from "../queue/bits";

export default function Tags({ s }: { s: Store }) {
  return (
    <section className="sx-sec">
      <Lab>Tags</Lab>
      {s.tags.length === 0 ? <p className="empty">{s.id === "app_store" ? "Apple's tags for the app have not been read. They have no public source, so the agent can look (use \"Fetch with the agent\", topic: tags)." : "Google Play has no tags."}</p> : <ul className="sx-chips">{s.tags.map((t) => <li key={t} className="sx-chip">{t}</li>)}</ul>}
    </section>
  );
}
