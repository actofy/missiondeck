"use client";

import { Fragment } from "react";
import { useEngine } from "@/lib/engine";
import { plural } from "@/lib/format";
import type { Card } from "@/lib/types";
import { metricName } from "@/lib/words";

export default function Reads({ card, using }: { card: Card; using: boolean }) {
  const t = useEngine().data.templates?.find((x) => x.id === card.template);
  const L = card.lines;
  const src = card.sheet?.source;
  const rows: [string, string][] = [];
  if (L.metric) rows.push(["Judged on", metricName(L.metric)]);
  if (L.baseline !== null) rows.push(["Stands at", String(L.baseline)]);
  if (L.pass !== null) rows.push(["Pass line", String(L.pass)]);
  if (L.stop !== null) rows.push(["Stop line", String(L.stop)]);
  if (L.min_sample) rows.push(["Needs", `at least ${L.min_sample} samples`]);
  if (L.decide_on) rows.push(["Decided on", L.decide_on]);
  return (
    <>
      <h3 className="lab">What it reads</h3>
      {src && (
        <div className="box">
          <p className="row"><b>{src.pattern.template}</b><span className="qtag warn">read only</span></p>
          {src.pattern.why && <p className="muted" style={{ fontSize: 13 }}>{src.pattern.why}</p>}
          <p className="os">{plural(src.reels.length, "source reel")} from {plural(src.pattern.accounts, "account")}.</p>
        </div>
      )}
      {rows.length > 0 && <dl className="kv">{rows.map(([a, b]) => <Fragment key={a}><dt>{a}</dt><dd>{b}</dd></Fragment>)}</dl>}
      {card.basis && <p className="os">Basis: {card.basis}</p>}
      {card.cites.length > 0 && (
        <ul className="ul">{card.cites.map((c, i) => <li key={i}>{/^https?:\/\//.test(c) ? <a href={c} target="_blank" rel="noopener noreferrer">{c}<span className="sr"> (opens in a new tab)</span></a> : c}</li>)}</ul>
      )}
      {!src && rows.length === 0 && card.cites.length === 0 && !card.basis && <p className="empty">This card names nothing it reads. The brief on the Plan tab says why it exists.</p>}
      <h3 className="lab">Connections <span>this template uses</span></h3>
      {!t || t.connections.length === 0 ? <p className="empty">{t ? "It needs no connection." : "No template is named on this card."}</p> : (
        <ul className="conns">
          {t.connections.map((c) => {
            const use = using && c.state === "live";
            return (
              <li key={c.id} className={`conn c-${c.state}${use ? " use" : ""}`}>
                <span className="d" aria-hidden="true" />
                <span className="cn">{c.name}<i>{c.state}</i></span>
                <span className="cs">{use ? "in use now · " : ""}{c.note}{c.any_of ? " (any one of these)" : ""}</span>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
