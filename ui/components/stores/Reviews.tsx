"use client";

import { reviewOrder, shortDate, stars, type Store } from "@/lib/stores";
import { Lab } from "../queue/bits";

export default function Reviews({ s }: { s: Store }) {
  const list = reviewOrder(s.reviews);
  const open = list.filter((r) => !r.replied).length;
  return (
    <section className="sx-sec">
      <Lab note={list.length ? `${open} without a reply` : undefined}>Reviews</Lab>
      {list.length === 0 ? <p className="empty">No reviews on this store{s.sources.some((x) => x.state !== "ok") ? " have been read yet" : ""}.</p> : (
        <ul className="sx-list">
          {list.slice(0, 10).map((r, i) => (
            <li key={i} className="sx-card sx-item">
              <div className="row"><span aria-label={`${r.stars} of 5 stars`}>{stars(r.stars)}</span><span className={`qpill ${r.replied ? "ok" : "gate"}`}>{r.replied ? "✓ Replied" : "! No reply yet"}</span>{r.where && <span className="os">{r.where}</span>}{r.at && <span className="os">Read {shortDate(r.at)}</span>}</div>
              {r.title && <strong>{r.title}</strong>}
              <p className="sx-text">{r.text}</p>
            </li>
          ))}
        </ul>
      )}
      {list.length > 10 && <p className="os">Showing 10 of {list.length}.</p>}
    </section>
  );
}
