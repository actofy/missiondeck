"use client";

import { useMemo } from "react";
import type { Keyword } from "@/lib/stores";
import { Lab } from "../queue/bits";
import { Src } from "./bits";

const change = (n: number | null) => (n === null ? "No earlier reading" : n > 0 ? `▲ up ${n}` : n < 0 ? `▼ down ${-n}` : "No change");

export default function Keywords({ list }: { list: Keyword[] }) {
  const sorted = useMemo(() => [...list].sort((a, b) => (a.rank ?? 9999) - (b.rank ?? 9999)), [list]);
  const row = (k: Keyword, i: number) => (
    <tr key={`${k.term}-${k.country}-${i}`}>
      <td>{k.term}</td><td className="mono">{k.country}</td>
      <td className="num">{k.rank === null ? "Not in the top results" : `#${k.rank}`}{k.rank !== null && k.rank >= 11 && k.rank <= 50 ? <span className="os">Within reach: ranked 11 to 50</span> : null}</td>
      <td>{change(k.change)}</td><td className="num">{k.results ?? ""}</td><td><Src source={k.source} at={k.at} /></td>
    </tr>
  );
  return (
    <section className="sx-sec">
      <Lab note={`${list.length} tracked`}>Keywords and ranks</Lab>
      {list.length === 0 ? <p className="empty">No keyword ranks have been read yet.</p> : (
        <div className="sx-scroll">
          <table>
            <thead><tr><th>Keyword</th><th>Country</th><th>Rank</th><th>Change</th><th>Results checked</th><th>Source</th></tr></thead>
            <tbody>{sorted.slice(0, 25).map(row)}</tbody>
          </table>
          {sorted.length > 25 && <details><summary>Show the other {sorted.length - 25}</summary><table><tbody>{sorted.slice(25).map(row)}</tbody></table></details>}
        </div>
      )}
    </section>
  );
}
