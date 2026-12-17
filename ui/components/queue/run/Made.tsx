"use client";

import { madeOf } from "@/lib/agent";
import type { Read } from "@/lib/chart";
import { useEngine } from "@/lib/engine";
import { plural, safeUrl, stamp, usd } from "@/lib/format";
import type { Placed } from "@/lib/queue";
import type { Card, RunEvent } from "@/lib/types";
import { label, lineFacts } from "@/lib/words";
import { ExtLink } from "../../engine/parts";
import { IcBad, IcOk, IcTodo } from "../bits";
import Chart from "./Chart";

export default function Made({ card, placed, events }: { card: Card; placed: Placed; events: RunEvent[] }) {
  const made = madeOf(events);
  const { engineUrl } = useEngine();
  const reels = card.pipeline?.reels ?? [];
  const done = placed.phase === "done" || placed.bucket === "results";
  const reads: Read[] = reels.flatMap((r) => r.posts.filter((p) => p.watch_ratio !== null && /watch|ratio/.test(card.lines.metric ?? "")).map((p) => ({ label: `${r.book ?? r.id} · ${label(p.channel)}`, value: p.watch_ratio as number })));
  const when_ = card.sheet?.posting?.when;
  const deliveries = card.publishes.map((p) => {
    const booked = reels.some((r) => r.booked.length > 0 || r.posts.length > 0);
    return { text: `${p.count} on ${label(p.channel)}${card.days > 1 ? " a day" : ""}${when_ ? `, ${stamp(when_)}` : ""}`, state: done || booked ? "done" : "todo" };
  });
  const facts = lineFacts(card);
  return (
    <>
      <h3 className="lab">What it is making {reels.length > 0 && <span>{plural(reels.length, "reel")}</span>}</h3>
      {reels.length > 0 && (
        <>
          <div className="film" style={{ gridTemplateColumns: "repeat(auto-fill,minmax(64px,1fr))" }}>
            {reels.map((r, i) => (
              <div className={`frame${r.poster ? "" : " pending"}`} key={r.id} role="img" aria-label={`Reel ${i + 1}: ${r.hook ?? "no opening yet"}. ${r.stage}`}>
                {/* eslint-disable-next-line @next/next/no-img-element */}
                {r.poster && <img src={`${engineUrl}/media/${encodeURIComponent(r.id)}/poster`} alt="" loading="lazy" decoding="async" style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }} />}
                <span className="fi">{i + 1} · {r.stage.toUpperCase()}</span>
              </div>
            ))}
          </div>
          <ul className="deliv">
            {reels.map((r, i) => (
              <li key={r.id} style={{ gridTemplateColumns: "1fr" }}>
                <span><b>{i + 1}.</b> {r.hook ? `“${r.hook}”` : "No opening yet"}
                  {r.checks.length > 0 && <ul className="checks" style={{ marginTop: 4 }}>{r.checks.map((c) => <li key={c.name} className={c.ok ? "" : "warn"}>{c.ok ? <IcOk /> : <IcBad />}<span><span className="sr">{c.ok ? "Passed: " : "Needs your eye: "}</span>{c.name}{c.value ? `: ${c.value}` : ""}{c.note ? ` (${c.note})` : ""}</span></li>)}</ul>}
                  {r.booked.length > 0 && <span className="os">Booked: {r.booked.map((b) => `${label(b.channel)}${b.when ? ` ${stamp(b.when)}` : ""}`).join("; ")}</span>}
                  {r.posts.map((p, k) => <span key={k} className="os">Posted on {label(p.channel)}{p.views !== null ? `: ${p.views} views` : ""}{p.watch_ratio !== null ? `, ${Math.round(p.watch_ratio * 100)}% watched` : ""}</span>)}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {made && (
        <div className="box">
          <span className="lab">The agent&apos;s draft PR</span>
          <p className="row"><ExtLink href={safeUrl(made.pr_url) ?? ""}>Open the draft PR</ExtLink><span className="qtag">draft, not merged</span></p>
          {made.branch && <p className="os">Branch <span className="mono">{made.branch}</span></p>}
          <p className="os">{made.files.length ? `${plural(made.files.length, "file")} changed:` : made.count ? `${plural(made.count, "file")} changed.` : "The engine did not list the files."}</p>
          {made.files.length > 0 && <ul className="ul">{made.files.map((f) => <li key={f} className="mono" style={{ overflowWrap: "anywhere" }}>{f}</li>)}</ul>}
          {made.cost_usd !== null && <p className="os">The agent cost {usd(made.cost_usd)}.</p>}
          <p className="os">The app never merges. Merging is yours.</p>
        </div>
      )}
      {card.handoff_path && (
        <div className="box"><span className="lab">The brief</span><pre className="code" style={{ margin: 0 }}>{card.handoff_path}</pre><p className="os">The coding agent receives this brief. Any draft pull request and check results appear in this run.</p></div>
      )}
      {reels.length === 0 && !card.handoff_path && !made && <p className="empty">{done ? "It made nothing that is kept here." : "Nothing is made before your yes."}</p>}
      {card.checks.length > 0 && (
        <>
          <h3 className="lab">Checks</h3>
          <ul className="checks">{card.checks.map((c, i) => <li key={i} className={done ? "" : "todo"}>{done ? <IcOk /> : <IcTodo />}<span><span className="sr">{done ? "Passed: " : "Not run yet: "}</span>{c}</span></li>)}</ul>
        </>
      )}
      {deliveries.length > 0 && (
        <>
          <h3 className="lab">Delivery</h3>
          <ul className="deliv">{deliveries.map((d, i) => <li key={i} className={d.state === "done" ? "" : "todo"}>{d.state === "done" ? <IcOk /> : <IcTodo />}<span><span className="sr">{d.state === "done" ? "Done: " : "Not yet: "}</span>{d.text}</span></li>)}</ul>
        </>
      )}
      {(card.lines.pass !== null || card.lines.stop !== null) && (
        <>
          <h3 className="lab">Results {reads.length === 0 && <span>no reads yet</span>}</h3>
          <Chart card={card} reads={reads} />
          {facts.length > 0 && <p className="os">{facts.join(" ")}</p>}
        </>
      )}
    </>
  );
}
