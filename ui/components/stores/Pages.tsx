"use client";

import type { Store } from "@/lib/stores";
import { Lab } from "../queue/bits";
import { Src } from "./bits";

export default function Pages({ s }: { s: Store }) {
  const noun = s.pagesNoun;
  return (
    <section className="sx-sec">
      <Lab note={`${s.pages.length}`}>{noun}</Lab>
      {s.pages.length === 0 ? <p className="empty">None have been read yet.</p> : (
        <ul className="sx-list">
          {s.pages.map((p) => (
            <li key={p.id} className="sx-card sx-item">
              <div className="row"><strong>{p.name || p.id}</strong>{p.state && <span className="qtag">{p.state}</span>}<Src source={p.source} at={p.at} /></div>
              {p.keywords.length > 0 ? <ul className="sx-chips" aria-label="Keywords">{p.keywords.map((k) => <li key={k} className="sx-chip">{k}</li>)}</ul> : s.id === "app_store" ? <p className="os">No keywords are assigned to this one, so it shows to ad taps only.</p> : null}
              {p.note && <p className="os">Versions: {p.note}</p>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
