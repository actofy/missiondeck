"use client";

import { useZone } from "@/lib/engine";
import { day, usd, when } from "@/lib/format";
import type { Placed } from "@/lib/queue";
import type { Learn } from "@/lib/types";
import { label } from "@/lib/words";
import { useLearn } from "./useLearn";

const SOURCE: Record<string, string> = { rule: "rule", fact: "fact", owner: "from you" };
const pct = (v: number | null) => (v === null ? "no reading" : `${Math.round(v)}%`);

function Bars({ rows, mark, max }: { rows: { name: string; v: number; word: string }[]; mark?: number | null; max: number }) {
  return (
    <div className="bars">
      {rows.map((r) => (
        <div className="br" key={r.name}>
          <span>{r.name}</span>
          <span className="bar"><i style={{ width: `${Math.max(0, Math.min(100, (r.v / max) * 100))}%` }} />{mark != null && <span className="mark" style={{ left: `${(mark / max) * 100}%` }} />}</span>
          <span className="sw num">{r.word}</span>
        </div>
      ))}
    </div>
  );
}

const tired = (uses: number, max: number) => (uses === 0 ? "Fresh" : uses >= max ? "Tired" : "Cooling");

function Body({ learn, zone }: { learn: Learn; zone: string }) {
  const stamp = (iso: string | null) => (iso && !Number.isNaN(Date.parse(iso)) ? when(iso, zone) : "");
  const rot = learn.rotation;
  const j = learn.judge;
  const maxOpen = rot ? Math.max(6, ...rot.openings.map((o) => o.uses_14d), ...rot.endings.map((o) => o.uses_14d)) : 6;
  const maxDays = rot ? Math.max(9, ...rot.books.map((b) => b.days_since ?? 0)) : 9;
  return (
    <div className="learn">
      <section className="box">
        <h3 className="lab">What this lane knows <span>{label(learn.lane)}</span></h3>
        {learn.rules.length === 0 ? <p className="empty">Nothing is written down for this lane yet. A rule you leave on a reel, or a result, adds one.</p> : (
          <ul className="rules">
            {learn.rules.map((r, i) => (
              <li key={i}><span>{r.text}</span><span className="src"><span className={`qtag ${r.kind === "owner" ? "real" : ""}`}>{SOURCE[r.kind] ?? r.kind}</span>{r.source}{r.at ? ` · ${stamp(r.at)}` : ""}</span></li>
            ))}
          </ul>
        )}
      </section>

      {j && (
        <section className="box">
          <h3 className="lab">Can it pick the winning opening? <span>{j.state}</span></h3>
          <Bars max={100} mark={j.needed_pct} rows={[
            ...(j.correct_pct !== null ? [{ name: "Picks the right one", v: j.correct_pct, word: pct(j.correct_pct) }] : []),
            ...(j.steady_pct !== null ? [{ name: "Gives the same answer twice", v: j.steady_pct, word: pct(j.steady_pct) }] : []),
          ]} />
          {j.correct_pct === null && j.steady_pct === null && <p className="empty">No exam has been run yet.</p>}
          <p className="os">{j.needed_pct !== null ? `The green mark is the ${pct(j.needed_pct)} needed to pass. ` : ""}{j.pairs !== null ? `${j.pairs} pairs read. ` : ""}{j.note ?? ""}</p>
        </section>
      )}

      {rot && (
        <section className="box">
          <h3 className="lab">Rotation, last 14 days</h3>
          <p className="os">Books: days since the last post</p>
          {rot.books.length === 0 ? <p className="empty">No book has posted yet.</p> : (
            <Bars max={maxDays} rows={rot.books.map((b) => ({ name: b.book, v: b.days_since ?? 0, word: b.days_since === null ? "Not posted" : b.rests_until ? `Rests until ${day(b.rests_until.slice(0, 10))}` : "Fresh" }))} />
          )}
          <p className="os">Opening types: uses in 14 days</p>
          {rot.openings.length === 0 ? <p className="empty">No openings counted yet.</p> : <Bars max={maxOpen} rows={rot.openings.map((o) => ({ name: label(o.type), v: o.uses_14d, word: `${o.uses_14d} · ${tired(o.uses_14d, maxOpen)}` }))} />}
          <p className="os">Endings: uses in 14 days</p>
          {rot.endings.length === 0 ? <p className="empty">No endings counted yet.</p> : <Bars max={maxOpen} rows={rot.endings.map((o) => ({ name: o.text, v: o.uses_14d, word: `${o.uses_14d} · ${tired(o.uses_14d, maxOpen)}` }))} />}
        </section>
      )}

      <section className="box">
        <h3 className="lab">Models this kind of card used</h3>
        {learn.models.length === 0 ? <p className="empty">No model has been called for this kind of card yet.</p> : (
          <div className="tablewrap">
            <table className="tt" style={{ minWidth: 420 }}>
              <thead><tr><th>Model</th><th>Role</th><th>Calls</th><th>Spent</th><th>Last</th></tr></thead>
              <tbody>
                {learn.models.map((m, i) => (
                  <tr key={`${m.model}${m.role}${i}`}><td><b>{m.model}</b></td><td className="muted">{m.role ?? ""}</td><td className="num">{m.calls}</td><td className="num">{usd(m.spent_usd)}</td><td className="muted">{stamp(m.last_at)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="box">
        <h3 className="lab">Recent results</h3>
        {learn.results.length === 0 ? <p className="empty">No card of this kind has finished yet.</p> : (
          <ul className="sess">
            {learn.results.map((r) => (
              <li key={r.mission_id}><span className={`qtag ${r.verdict && /win|pass|good/i.test(r.verdict) ? "real" : ""}`}>{r.verdict ? label(r.verdict) : "Finished"}</span><span>{r.title}{r.summary ? `. ${r.summary}` : ""} <span className="os" style={{ display: "inline" }}>· {usd(r.spent_usd)}{r.at ? ` · ${stamp(r.at)}` : ""}</span></span></li>
            ))}
          </ul>
        )}
      </section>

      {learn.cadence.length > 0 && (
        <section className="box wide">
          <h3 className="lab">How a card feeds memory</h3>
          <ol className="cad">{learn.cadence.map((x, i) => <li key={i} style={{ display: "contents" }}>{i > 0 && <span className="arrow" aria-hidden="true" style={{ color: "var(--faint)" }}>→</span>}<span style={{ padding: "4px 9px", border: "1px solid var(--card-line)", borderRadius: 20, color: "var(--nav)", background: "var(--panel)" }}>{x}</span></li>)}</ol>
        </section>
      )}
    </div>
  );
}

export default function LearnView({ placed }: { placed: Placed }) {
  const zone = useZone();
  const { learn, done } = useLearn(placed.card.id);
  if (!done) return <div className="pad"><p role="status" className="empty">Reading what this kind of card has learned…</p></div>;
  if (!learn) return <div className="pad"><p className="empty">Nothing learned yet for this kind of card.</p></div>;
  return <Body learn={learn} zone={zone} />;
}
