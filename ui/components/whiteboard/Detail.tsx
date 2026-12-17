"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useEngine } from "@/lib/engine";
import { compact, safeUrl, spentUsd } from "@/lib/format";
import { cardLink, historyLink } from "@/lib/tabs";
import type { Connection } from "@/lib/types";
import { POST_WORD, SOURCE_WORD, ago, clock, hoursWord, mood, since, type AgentState, type WbAgent, type WbCardView, type WbDay, type WbSource } from "@/lib/whiteboard";
import { useRead } from "../queue/pipeline/useRead";
import { Glyph, Robot } from "./bits";
import { AgentNow, stateWord } from "./HoverCard";

// The side panel: one part of the board at a time. Esc, the close button or a click outside closes it. Focus moves into it and Tab stays inside.
export function Drawer({ label, onClose, children }: { label: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    return () => back?.focus?.();
  }, []);
  useEffect(() => {
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        if ((e.target as HTMLElement)?.closest?.("dialog,[role=dialog]")) return; // a confirm inside the panel closes first
        onClose();
        return;
      }
      if (e.key !== "Tab" || !ref.current) return;
      const f = [...ref.current.querySelectorAll<HTMLElement>("a[href],button:not([disabled]),input:not([disabled]),[tabindex='0']")];
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && (document.activeElement === first || document.activeElement === ref.current)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    const out = (e: MouseEvent) => {
      const t = e.target as HTMLElement;
      if (ref.current && !ref.current.contains(t) && !t.closest("[data-agent],[data-day],[data-source],[data-open],dialog,[role=dialog]")) onClose();
    };
    window.addEventListener("keydown", esc);
    window.addEventListener("mousedown", out);
    return () => {
      window.removeEventListener("keydown", esc);
      window.removeEventListener("mousedown", out);
    };
  }, [onClose]);
  return <aside ref={ref} className="drawer" aria-label={label} tabIndex={-1}>{children}</aside>;
}

export const Close = ({ onClose }: { onClose: () => void }) => <button className="x" onClick={onClose} aria-label="Close">×</button>;

export function AgentDetail({ agent, shown, names, stop, now, card, cardGone, missionId, onTrace, onClose, actions }: {
  agent: WbAgent; shown: AgentState | "unknown"; names: Record<string, string>; stop: boolean; now: number;
  card: WbCardView | null; cardGone: boolean; missionId: string | null; onTrace: (id: string | null) => void; onClose: () => void; actions?: ReactNode;
}) {
  const cards = [...agent.working, ...agent.cards.filter((c) => !agent.working.some((w) => w.mission_id === c.mission_id))];
  return (
    <Drawer label={`${agent.name}: detail`} onClose={onClose}>
      <div className="dh">
        <Robot mood={mood(shown, stop)} />
        <div><h2>{agent.name}</h2><div className="tr">{agent.steps.join(" · ")}</div></div>
        <span className={`ts ${shown}`}>{stateWord(shown)}</span>
        <Close onClose={onClose} />
      </div>
      <div className="dstats">
        <span><b>{agent.working.length}</b> running</span><span><b>{agent.queued}</b> queued</span><span><b>{agent.later}</b> later</span>
        <span><b>{agent.done_24h}</b> done</span><span className={agent.failed_24h ? "bad" : ""}><b>{agent.failed_24h}</b> failed</span><span><b>{spentUsd(agent.spent_24h_usd)}</b> today</span>
      </div>
      <AgentNow agent={agent} shown={shown} now={now} />
      {actions}
      {cards.length > 0 && (
        <>
          <div className="tl">Cards at this agent</div>
          <ul className="dcards">
            {cards.map((c) => {
              const w = agent.working.find((x) => x.mission_id === c.mission_id);
              return (
                <li key={`${c.mission_id}-${c.step}`} className={c.mission_id === missionId ? "on" : ""}>
                  <button onClick={() => onTrace(c.mission_id)}>
                    <span className="t">{c.title}</span>
                    <span className="m">{c.state}{w ? ` · ${clock(since(w.started_at, now))}` : ""} · {c.step}</span>
                  </button>
                </li>
              );
            })}
            {agent.more_cards > 0 && <li className="more">and {agent.more_cards} more</li>}
          </ul>
        </>
      )}
      {cardGone && missionId && (
        <div className="twhy">This card has finished or left this workspace. <Link href={historyLink(missionId)}>See its history →</Link></div>
      )}
      {card && <CardPath card={card} names={names} me={agent.id} now={now} />}
    </Drawer>
  );
}

function CardPath({ card, names, me, now }: { card: WbCardView; names: Record<string, string>; me: string; now: number }) {
  return (
    <>
      <div className="tl">{card.title}: its path</div>
      <ol className="path">
        {card.steps.map((s, i) => (
          <li key={i} className={`${s.status}${s.agent === me ? " me" : ""}`}><span className="dot" />{s.agent ? names[s.agent] ?? s.step : s.step}<span className="m">{s.status}</span></li>
        ))}
      </ol>
      <div className="tl">Log</div>
      <div className="dlog">
        {card.lines.length === 0 && <div className="m">No lines yet.</div>}
        {card.lines.map((l, i) => (
          <div key={i} className={l.agent === me ? "me" : ""}>
            <span className="at">{ago(l.at, now)}</span><span className="k">{l.kind}</span><span className="txt">{l.text}</span>{l.cost_usd > 0 && <span className="c">{spentUsd(l.cost_usd)}</span>}
          </div>
        ))}
      </div>
      <Link className="go" href={cardLink(card.mission_id)}>Open this card in the Queue →</Link>
    </>
  );
}

const timeIn = (iso: string | null, tz: string) => (iso ? new Intl.DateTimeFormat("en-US", { timeZone: tz, hour: "numeric", minute: "2-digit" }).format(new Date(iso)) : "");
export const dayIn = (day: string) => new Intl.DateTimeFormat("en-US", { weekday: "long", month: "short", day: "numeric", timeZone: "UTC" }).format(new Date(`${day}T12:00:00Z`));
type Post = WbDay["posts"][number];

// One calendar day. Rows that change while it is open update in place; a post that leaves meanwhile stays, struck through, until it closes.
export function DayDetail({ day, onClose, onTrace, onCard, confirm }: { day: string; onClose: () => void; onTrace: (id: string | null) => void; onCard?: (id: string) => void; confirm?: ReactNode }) {
  const { app, onRuns } = useEngine();
  const { data, error, reload } = useRead<WbDay>(app ? `/api/engine/whiteboard/day/${day}?app=${encodeURIComponent(app)}` : null);
  useEffect(() => onRuns(reload), [onRuns, reload]);
  const rows = useMemo(() => (data && data.day === day ? data.posts : []), [data, day]);
  // Every post this drawer has shown for this day, so one that leaves while it is open stays visible as removed.
  const [known, setKnown] = useState<{ day: string; rows: Post[]; posts: Post[] }>({ day, rows: [], posts: [] });
  if (known.day !== day || known.rows !== rows) {
    const keep = known.day === day ? known.posts.filter((p) => !rows.some((r) => r.post_id === p.post_id)) : [];
    setKnown({ day, rows, posts: [...keep, ...rows] });
  }
  const gone = known.posts.filter((p) => !rows.some((r) => r.post_id === p.post_id)).map((p): Post => ({ ...p, state: "removed" }));
  const all = [...rows, ...gone];
  return (
    <Drawer label={`Posts on ${day}`} onClose={onClose}>
      <div className="dh">
        <div><h2>{dayIn(day)}</h2><div className="tr">{data && data.day === day ? `${data.total} post${data.total === 1 ? "" : "s"} · ${data.timezone}` : "Reading…"}</div></div>
        <Close onClose={onClose} />
      </div>
      {error && <div className="twhy">{error}{data ? " Showing the last read." : ""}</div>}
      {data && data.day === day && all.length === 0 && <div className="none">No posts on this day.</div>}
      {confirm && all.some((p) => p.state === "confirming" || p.state === "unconfirmed") && confirm}
      <ul className="dposts">
        {all.map((p) => {
          const url = safeUrl(p.url);
          return (
            <li key={p.post_id} className={p.state}>
              <Glyph id={p.channel} small />
              <div className="t">
                <span className="nm" title={p.title}>{p.title}</span>
                <span className="m">{p.channel} · {timeIn(p.at, data?.timezone ?? "UTC")} · <b className={`ps ${p.state}`}>{POST_WORD[p.state]}</b></span>
                {p.state === "posted" && <span className="m">{p.views === null ? "Waiting for numbers" : `${compact(p.views)} views${p.watch_ratio !== null ? ` · ${Math.round(p.watch_ratio * 100)}% watched` : ""}`}</span>}
                {p.state === "unconfirmed" && <span className="m warn">Still not read back {data?.unconfirmed_after_h ?? 26} h after its time. Press Confirm now; if it stays, look at Postiz.</span>}
                {p.state === "failed" && <span className="m warn">The provider reported this post failed. It was not published.</span>}
              </div>
              <div className="go-col">
                {url && <a href={url} target="_blank" rel="noreferrer">Open ↗</a>}
                {p.mission_id && <><button onClick={() => onTrace(p.mission_id)}>Trace</button>{onCard ? <button onClick={() => onCard(p.mission_id!)}>Card</button> : <Link href={cardLink(p.mission_id)}>Card →</Link>}</>}
              </div>
            </li>
          );
        })}
        {data && data.more > 0 && <li className="more">and {data.more} more</li>}
      </ul>
    </Drawer>
  );
}

type SourceRow = { slug: string; state: string; last_fetch: string | null; newest_day: string | null; age_hours: number | null; missing_key: string | null; words: string };

// One live signal: what it is, whether it is fresh, and what it needs. Keys are named, never shown; they are saved in the env file on this Mac.
export function SourceDetail({ source, now, onClose }: { source: WbSource; now: number; onClose: () => void }) {
  const { app, refresh } = useEngine();
  const q = app ? `?app=${encodeURIComponent(app)}` : null;
  const all = useRead<{ sources: SourceRow[] }>(q && `/api/engine/v2/sources${q}`);
  const conns = useRead<Connection[]>(q && `/api/engine/connections${q}`);
  const [checked, setChecked] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const row = all.data?.sources.find((r) => r.slug === source.slug);
  const state = row?.state ?? source.state;
  const key = row?.missing_key ?? null;
  const conn = key ? conns.data?.find((c) => c.id === key || c.name === key) : undefined;
  const check = async () => {
    setBusy(true);
    all.reload();
    conns.reload();
    await refresh();
    setChecked(Date.now());
    setBusy(false);
  };
  return (
    <Drawer label={`${source.slug}: source`} onClose={onClose}>
      <div className="dh">
        <Glyph id={source.slug} />
        <div><h2>{source.slug}</h2><div className="tr">live signal</div></div>
        <span className={`ts src-${state}`}>{SOURCE_WORD[state] ?? state}</span>
        <Close onClose={onClose} />
      </div>
      <div className="tl">Now</div>
      <div className="tc">{row?.words ?? source.words ?? "Reading…"}</div>
      <div className="dstats">
        <span><b>{state === "live" ? hoursWord(row?.age_hours ?? source.age_hours) : "—"}</b> since fetch</span>
        <span><b>{row?.last_fetch ? ago(row.last_fetch, now) : "never"}</b> last fetch</span>
        <span><b>{row?.newest_day ?? "—"}</b> newest day</span>
      </div>
      {key && (
        <>
          <div className="tl">What it needs</div>
          <div className="twhy">
            <b>{key}</b> is not saved. {conn?.fix ?? `Save ${key} in .env.`}
            {conn?.used_by.length ? <> Used by {conn.used_by.join(", ")}.</> : null}
          </div>
          <ol className="steps">
            <li>Open the <code>.env</code> file in the project folder on this Mac.</li>
            <li>Add a line: <code>{key}=your key</code>. The board never sees or stores the value.</li>
            <li>Save the file, then press Check again.</li>
          </ol>
        </>
      )}
      {!key && state === "missing" && <div className="twhy held">Its key is saved, but no fetch has been stored yet. It fills after its first scheduled read.</div>}
      {state === "idle" && <div className="twhy held">A collector exists and is not on a schedule. It is turned on in Settings.</div>}
      {state === "stale" && <div className="twhy">Its last fetch is older than twice its schedule. Check the key still works, then look at the timer.</div>}
      <div className="drow">
        <button className="btn-check" onClick={check} disabled={busy}>{busy ? "Checking…" : "Check again"}</button>
        {checked && !busy && <span className={`m ${state === "live" ? "ok" : "warn"}`}>{state === "live" ? "Checked: it is live." : `Checked: still ${SOURCE_WORD[state]?.toLowerCase() ?? state}.`}</span>}
      </div>
      {(all.error || conns.error) && <div className="none">{all.error ?? conns.error}</div>}
      <Link className="go" href="/settings">All connections in Settings →</Link>
    </Drawer>
  );
}
