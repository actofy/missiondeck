"use client";

import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { usd } from "@/lib/format";
import { cardLink, templateLink } from "@/lib/tabs";
import { STORE_NAME, type Suggestion } from "@/lib/stores";
import { StatusLine } from "../engine/parts";
import { Src } from "./bits";


export default function Suggested({ list, app, onMore, busyAll }: { list: Suggestion[]; app: string; onMore: () => void; busyAll: boolean }) {
  const { busy, note, run } = useAction();
  const [made, setMade] = useState<Record<string, string>>({});
  const card = (s: Suggestion) =>
    run(s.id, "suggestion_card", s.id, { app }, (d) => {
      const m = typeof d.mission_id === "string" ? d.mission_id : "";
      if (m) setMade((x) => ({ ...x, [s.id]: m }));
      return m ? "The card is waiting in the Queue for your yes. Nothing has run." : "The card was made.";
    });
  const dismiss = (s: Suggestion) => run(s.id, "suggestion_dismiss", s.id, { app }, () => "Set aside. It can come back if the numbers still say so.");
  return (
    <section className="sx-card" aria-labelledby="sx-sug-h">
      <div className="sx-top"><h2 id="sx-sug-h">Suggested next</h2><button type="button" className="qbtn" disabled={busyAll} onClick={onMore}>Find more (uses the model, price first)</button></div>
      <p className="os">Each one comes from the numbers below. Making a card puts it in the Queue to wait for your yes; nothing runs and nothing goes to a store.</p>
      {list.length === 0 && <p className="empty">Nothing is suggested right now. Read the stores again, or fetch with the agent, to look for more.</p>}
      <ul className="sx-sug" aria-label="Suggestions">
        {list.map((s) => (
          <li key={s.id}>
            <div className="row">{s.store && <span className="qtag">{STORE_NAME[s.store]}</span>}<strong>{s.title}</strong></div>
            {s.why && <p className="muted">{s.why}</p>}
            {s.evidence.length > 0 && (
              <ul className="sx-ev" aria-label="Evidence">
                {s.evidence.map((e, i) => <li key={i}><span className="muted">{e.metric}</span><b className="num">{e.value}</b><Src source={e.source} at={e.at} /></li>)}
              </ul>
            )}
            {s.impact && <p><span className="lab">Expected impact</span><br />{s.impact}</p>}
            <div className="row">
              {s.template && <a className="tchip mono" href={templateLink(s.template)}>{s.template}</a>}
              <span className="qtag">{s.quote_usd === null ? "Quote not given" : s.quote_usd === 0 ? "Free to make" : `About ${usd(s.quote_usd)} to make`}</span>
            </div>
            <div className="row">
              {made[s.id] || s.card
                ? <a className="qbtn primary" href={cardLink(made[s.id] || s.card)}>Open the card in the Queue</a>
                : <button type="button" className="qbtn primary" disabled={!app || busy !== null} onClick={() => void card(s)}>{busy === s.id ? "Working…" : "Make a card"}</button>}
              <button type="button" className="qbtn ghost" disabled={!app || busy !== null} onClick={() => void dismiss(s)}>Not now</button>
            </div>
          </li>
        ))}
      </ul>
      <StatusLine note={note} />
    </section>
  );
}
