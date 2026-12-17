"use client";

import type { Store } from "@/lib/stores";
import { Lab } from "../queue/bits";
import { Src } from "./bits";

export default function Sources({ s, onFetch, busy }: { s: Store; onFetch: (topic: string) => void; busy: boolean }) {
  return (
    <section className="sx-sec">
      <Lab>Where this came from</Lab>
      {s.sources.length === 0 ? <p className="empty">The engine has not listed its sources for this store.</p> : (
        <ul className="sx-list">
          {s.sources.map((x) => (
            <li key={x.id} className="row">
              <strong>{x.name}</strong><Src source={x.kind} at={x.at} />{x.state !== "ok" && <span className="qtag warn">{x.state}</span>}
              {x.note && <span className="os sx-wide">{x.note}</span>}
              {x.offer && s.topics[0] && <><span className="os sx-wide">{x.offer}</span><button type="button" className="qbtn" disabled={busy} onClick={() => onFetch((s.topics.find((t) => x.id.includes(t.id.split("_")[0])) ?? s.topics[0]).id)}>Fetch with the agent</button></>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
