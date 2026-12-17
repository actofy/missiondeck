"use client";

import Link from "next/link";
import { safeUrl } from "@/lib/format";
import { ago, boardHref, openAttr, tabWord, type BoardId, type LanePanel, type LaneParts, type LaneRow, type Open, type WbBoardTab } from "@/lib/whiteboard";
import { Glyph } from "./bits";

// Every part of the board says what it is on hover (data-tip) and, where it has a panel, opens it on click or Enter (data-open).
type PartAttrs = { "data-tip": string; "data-open"?: string; tabIndex?: number; role?: string };
export const partAt = (o: Open | null, tip: string): PartAttrs => (o ? { "data-tip": tip, "data-open": openAttr(o), tabIndex: 0, role: "button" } : { "data-tip": tip });

const INPUT_WORD: Record<string, string> = { live: "live", locked: "key", off: "off", idle: "idle", stale: "stale" };

// ---- the board tabs: one whiteboard per lane, each with its own dot and counts ---------------------------------------------

export function BoardTabs({ tabs, board, onPick }: { tabs: WbBoardTab[] | null | undefined; board: BoardId; onPick: (id: BoardId) => void }) {
  if (!tabs || tabs.length < 2) return null;
  return (
    <nav className="wb-boards" aria-label="Whiteboards">
      {tabs.map((t) => (
        <a key={t.id} href={boardHref(t.id)} className={`bt b-${t.id}${t.id === board ? " on" : ""}${t.stuck ? " stuck" : t.needs_you ? " you" : t.working ? " busy" : t.quiet ? " quiet" : ""}`}
          aria-current={t.id === board ? "page" : undefined}
          title={`${t.title} · ${t.sub}: ${tabWord(t)}${t.last_at ? ` · last moved ${t.last_at.slice(0, 16).replace("T", " ")} UTC` : ""}`}
          onClick={(e) => {
            if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
            e.preventDefault();
            onPick(t.id);
          }}>
          <i />
          <span className="bn">{t.title}<small>{t.sub}</small></span>
          <span className="bw">{tabWord(t)}</span>
        </a>
      ))}
    </nav>
  );
}

// ---- the centre column's lane parts ---------------------------------------------------------------------------------------

export function LaneInputs({ inputs }: { inputs: LaneParts["inputs"] }) {
  if (!inputs) return <div className="none">Couldn&apos;t read this lane&apos;s sources.</div>;
  if (!inputs.length) return <div className="none">No sources set up.</div>;
  return (
    <div className="sig">
      {inputs.map((s) => (
        <span key={s.id} className={`s ${s.state === "live" ? "live" : s.state === "locked" ? "missing" : s.state === "off" ? "idle" : s.state}`} {...partAt(null, `${s.label}: ${s.state}${s.note ? ` · ${s.note}` : ""}`)}>
          <Glyph id={s.id} title="" />
          <span>{INPUT_WORD[s.state] ?? s.state}</span>
        </span>
      ))}
    </div>
  );
}

export function LaneContext({ context }: { context: LaneParts["context"] }) {
  const wids = ["ctx-ws", "ctx-ch", "ctx-pr"];
  return (
    <>
      {(context ?? []).slice(0, 3).map((c, i) => (
        <section key={c.title} className={`p${i === 2 ? " dark" : ""}`} data-wid={wids[i]} data-zoom>
          <div className="lab">{c.title}</div>
          <div className="kvs row lane-kv">{c.items.map((s) => <div key={s.label} {...partAt(null, s.tip)}><b>{s.value}</b><span>{s.label}</span></div>)}</div>
          <Link className="cap lnk" href={c.href}>Open →</Link>
        </section>
      ))}
      {!context && <section className="p" data-wid="ctx-ws"><div className="none">Couldn&apos;t read this lane.</div></section>}
    </>
  );
}

export function LaneOutlet({ outlet }: { outlet: LaneParts["outlet"] }) {
  return (
    <section className="p" data-wid="post" data-zoom>
      <div className="lab">{outlet?.title ?? "Where the work leaves"}</div>
      {outlet ? <ul className="lrows">{outlet.lines.map((r, i) => <RowView key={i} r={r} />)}</ul> : <div className="none">Couldn&apos;t read this.</div>}
    </section>
  );
}

export function LaneStatus({ status }: { status: LaneParts["status"] }) {
  return (
    <section className="p dark shell" data-wid="shell" data-zoom>
      <div className="dots"><i style={{ background: "#ff5f57" }} /><i style={{ background: "#febc2e" }} /><i style={{ background: "#28c840" }} /></div>
      <div className="cmd">{status?.cmd ?? "$ cc status"}</div>
      {status ? status.rows.map((s) => <div key={s.label} className="kv" {...partAt(null, s.tip)}><span>{s.label}</span><b>{s.value}</b></div>) : <div className="none">Couldn&apos;t read this.</div>}
    </section>
  );
}

export function LanePauses({ pauses }: { pauses: LaneParts["pauses"] }) {
  return (
    <section className="p" data-wid="pause" data-zoom>
      <div className="lab">What pauses this loop</div>
      <div className="pause">
        {(pauses ?? []).map((p) => <div key={p.text} className={p.on ? "on" : ""} {...partAt(null, `${p.on ? "True now" : "Not now"}: ${p.text.toLowerCase()} · ${p.small}`)}><i />{p.text}<small>{p.small}</small></div>)}
        {!pauses && <div className="none">Couldn&apos;t read this.</div>}
      </div>
    </section>
  );
}

// ---- a side panel the lane answers: rows, a log or a few numbers -----------------------------------------------------------

export function LanePanelView({ wid, p, now }: { wid: string; p: LanePanel; now: number }) {
  const n = (p.rows ?? p.lines ?? p.items ?? []).length;
  return (
    <section className={`p${p.kind === "log" ? " dark" : ""}`} data-wid={wid} data-zoom>
      <div className="lab" data-tip={`${p.title} · click the title to zoom, Esc to go back`}>{p.title}{p.href && <Link className="go" href={p.href} aria-label={`Open ${p.title}`}>↗</Link>}</div>
      {n === 0 ? <div className="none">{p.empty || "Nothing yet."}</div> : p.kind === "log" ? (
        <div className="term">{p.lines!.map((l, i) => <div key={`${l.at}${i}`} {...partAt(null, `${l.title} · ${ago(l.at, now)} · ${l.text}`)}><span className="k">{l.title}</span> {l.text}</div>)}</div>
      ) : p.kind === "stats" ? (
        <div className="kvs row lane-kv">{p.items!.map((s) => <div key={s.label} {...partAt(null, s.tip)}><b>{s.value}</b><span>{s.label}</span></div>)}</div>
      ) : (
        <ul className="lrows">{p.rows!.map((r, i) => <RowView key={i} r={r} />)}</ul>
      )}
    </section>
  );
}

function RowView({ r }: { r: LaneRow }) {
  const url = safeUrl(r.url ?? null);
  const open: Open | null = r.mission_id ? { k: "card", id: r.mission_id } : null;
  const tip = `${r.text}${r.meta ? ` · ${r.meta}` : ""}`;
  const body = <><span className="t">{r.text}</span>{r.meta && <span className="m">{r.meta}</span>}</>;
  return (
    <li className={r.state ?? ""} {...partAt(open, tip)}>
      {r.href ? <Link href={r.href}>{body}</Link> : body}
      {url && <a className="ext" href={url} target="_blank" rel="noreferrer" aria-label="Open the page">↗</a>}
    </li>
  );
}
