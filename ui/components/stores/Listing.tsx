"use client";

import { plural } from "@/lib/format";
import { fit, markWords, groupLangs, repeatsFor, STORE_NAME, type Store } from "@/lib/stores";
import { Lab } from "../queue/bits";
import { Src } from "./bits";

export default function Listing({ s }: { s: Store }) {
  return (
    <section className="sx-sec" aria-labelledby={`sx-l-${s.id}`}>
      <Lab note={plural(s.listing.length, "language")}>Listing</Lab>
      <h3 id={`sx-l-${s.id}`} className="sr-only">Listing, {STORE_NAME[s.id]}</h3>
      {s.listing.length === 0 && <p className="empty">The live text has not been read yet.</p>}
      {groupLangs(s.listing).map((g, i) => (
        <details key={g.language} className="sx-lang" open={i === 0}>
          <summary><span className="mono">{g.language}</span>{g.entries.map((l) => ` · ${l.state || "live"}${l.version ? ` ${l.version}` : ""}`).join("")}</summary>
          <div className="sx-vers">
            {g.entries.map((l) => {
              const rep = repeatsFor(s.id, l);
              const set = new Set(rep.map((r) => r.word));
              return (
                <div key={l.key} className="sx-ver">
                  <p className="os"><b>{l.state || "live"}{l.version ? ` · version ${l.version}` : ""}</b> <Src source={l.source} at={l.at} /></p>
                  <div className="sx-scroll">
                    <table>
                      <thead><tr><th>Field</th><th>Characters</th><th>Bytes</th><th>Text</th></tr></thead>
                      <tbody>
                        {l.fields.map((f) => {
                          const t = fit(f.chars, f.limit);
                          const group = rep.some((r) => r.in.includes(f.name));
                          return (
                            <tr key={f.name}>
                              <td>{f.label}</td>
                              <td className="num">{f.chars}{f.limit !== null ? ` of ${f.limit}` : ""}<span className="os">{t.state === "over" ? `Over by ${t.over}` : t.left !== null ? `${t.left} left` : ""}</span></td>
                              <td className="num">{f.bytes}</td>
                              <td className="sx-text">{group ? markWords(f.text, set).map((p, j) => (p.hit ? <mark key={j}>{p.t}</mark> : <span key={j}>{p.t}</span>)) : f.text || <span className="muted">Empty</span>}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                  {rep.length > 0 && <p className="os">Repeated across fields (each repeat wastes space): {rep.map((r) => `${r.word} (${r.in.join(", ")})`).join("; ")}.</p>}
                </div>
              );
            })}
          </div>
        </details>
      ))}
    </section>
  );
}
