"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { act, type Op } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { safeUrl } from "@/lib/format";
import { findCard } from "@/lib/queue";
import { cardLink, historyLink } from "@/lib/tabs";
import {
  SOURCE_WORD, ago, hoursWord, type BoardMode, type KeyOrigin, type KeyTest, type Open, type PartRow, type WbAgent, type WbCardView, type WbPart, type WbSourceView,
} from "@/lib/whiteboard";
import "../queue/design.css";
import { useRead } from "../queue/pipeline/useRead";
import Turn from "../queue/Turn";
import { useRun } from "../queue/useRun";
import { Glyph } from "./bits";
import { Close, Drawer } from "./Detail";

const ON_THIS_MAC = () => typeof window !== "undefined" && ["127.0.0.1", "localhost", "[::1]"].includes(window.location.hostname);

// What the board may not do right now, in words; null when it may act.
export function blockedBy(mode: BoardMode): string | null {
  if (mode === "down") return "The engine is not answering. Nothing can be sent until it is back.";
  if (mode === "reconnecting") return "Reconnecting to the engine. Wait a moment before pressing anything.";
  return null;
}

// ---- one part of the board ---------------------------------------------------------------------------------------------

export function PartDetail({ kind, partKey, mode, onOpen, onClose }: { kind: string; partKey: string | null; mode: BoardMode; onOpen: (o: Open) => void; onClose: () => void }) {
  const { app, onRuns } = useEngine();
  const url = app ? `/api/engine/whiteboard/part/${kind}?app=${encodeURIComponent(app)}${partKey ? `&key=${encodeURIComponent(partKey)}` : ""}` : null;
  const { data, error, reload } = useRead<WbPart>(url);
  useEffect(() => onRuns(reload), [onRuns, reload]);
  const page = data && data.kind === kind && (data.key ?? null) === partKey ? data : null;
  return (
    <Drawer label={`${page?.title ?? kind}: detail`} onClose={onClose}>
      <div className="dh">
        <div><h2>{page?.title ?? "Reading…"}</h2><div className="tr">{page?.sub ?? ""}</div></div>
        <Close onClose={onClose} />
      </div>
      {error && <div className="twhy">{error === "Not found." ? "This part has nothing to show here." : error}{page ? " Showing the last read." : ""} <button className="retry" onClick={reload}>Retry</button></div>}
      {!page && !error && <div className="shimmer" aria-label="Reading" />}
      {page && (
        <>
          {page.stats.length > 0 && <div className="dstats">{page.stats.map((s) => <span key={s.label}><b>{s.value}</b> {s.label}</span>)}</div>}
          {page.key_info && <KeyBox info={page.key_info} mode={mode} onChanged={reload} />}
          {page.actions.map((a) => (a.op === "provider_budget" && page.provider ? <Budget key={a.op} provider={page.provider} cap={page.cap_usd ?? 0} mode={mode} onDone={reload} /> : <ActButton key={a.op} action={a} mode={mode} />))}
          {page.sections.map((sec) => (
            <div key={sec.title}>
              <div className="tl">{sec.title}</div>
              {sec.rows.length === 0 ? <div className="none">{sec.empty}</div> : (
                <ul className="prows">{sec.rows.map((r, i) => <PartRowView key={i} r={r} onOpen={onOpen} />)}</ul>
              )}
            </div>
          ))}
          {page.note && <div className="cap">{page.note}</div>}
        </>
      )}
    </Drawer>
  );
}

function PartRowView({ r, onOpen }: { r: PartRow; onOpen: (o: Open) => void }) {
  const url = safeUrl(r.url ?? null);
  const open: Open | null = r.mission_id ? { k: "card", id: r.mission_id } : r.agent ? { k: "agent", id: r.agent } : r.provider ? { k: "part", kind: "provider", key: r.provider } : null;
  const body = <><span className="t">{r.text}</span>{r.meta && <span className="m">{r.meta}</span>}</>;
  return (
    <li className={r.state ?? ""}>
      {open ? <button onClick={() => onOpen(open)}>{body}</button> : <div>{body}</div>}
      {url && <a href={url} target="_blank" rel="noreferrer">Open ↗</a>}
    </li>
  );
}

// A command the part lists. Its cost is said before it runs; a free one says "free".
export function ActButton({ action, mode }: { action: { op: string; label: string; cost: string }; mode: BoardMode }) {
  const { app, refresh } = useEngine();
  const [state, setState] = useState<{ busy: boolean; note: string | null; ok: boolean }>({ busy: false, note: null, ok: true });
  const blocked = blockedBy(mode);
  const go = async () => {
    setState({ busy: true, note: null, ok: true });
    const r = await act(action.op as Op, "-", { app });
    setState({ busy: false, ok: r.ok, note: r.ok ? (action.op === "market_pull" ? "A priced card was made. It waits for your yes in the Queue." : "Started. The board updates when it finishes.") : r.plain });
    await refresh();
  };
  return (
    <div className="drow">
      <button className="btn-check" onClick={go} disabled={state.busy || !!blocked}>{state.busy ? "Sending…" : action.label}</button>
      <span className="m">{blocked ?? state.note ?? action.cost}</span>
    </div>
  );
}

function Budget({ provider, cap, mode, onDone }: { provider: string; cap: number; mode: BoardMode; onDone: () => void }) {
  const { refresh } = useEngine();
  const [value, setValue] = useState(String(cap));
  const [state, setState] = useState<{ busy: boolean; note: string | null; ok: boolean }>({ busy: false, note: null, ok: true });
  const blocked = blockedBy(mode);
  const n = Number(value);
  const valid = value.trim() !== "" && Number.isFinite(n) && n >= 0 && /^\d{1,12}(\.\d{1,2})?$/.test(value.trim());
  const save = async () => {
    setState({ busy: true, note: null, ok: true });
    const r = await act("provider_budget", provider, { cap_usd: n });
    setState({ busy: false, ok: r.ok, note: r.ok ? `Budget set to $${n.toFixed(2)} a month.` : r.plain });
    onDone();
    await refresh();
  };
  return (
    <div className="kbox">
      <div className="tl">Monthly budget</div>
      <div className="drow">
        <span className="usd">$</span>
        <input aria-label="Monthly budget in dollars" inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} disabled={state.busy || !!blocked} />
        <button className="btn-check" onClick={save} disabled={!valid || state.busy || !!blocked || n === cap}>{state.busy ? "Saving…" : "Set budget"}</button>
      </div>
      <span className={`m ${state.ok ? "" : "warn"}`}>{blocked ?? state.note ?? (valid ? (n === 0 ? "Zero turns this provider off." : "Free to change. Spend stops at the budget.") : "Enter dollars, at most two decimals.")}</span>
    </div>
  );
}

// ---- a key: where it comes from, and saving and testing it on this Mac ---------------------------------------------------

export function KeyBox({ info, mode, onChanged }: { info: KeyOrigin; mode: BoardMode; onChanged: () => void }) {
  const { refresh } = useEngine();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState<null | "save" | "test" | "remove">(null);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const [test, setTest] = useState<KeyTest | null>(null);
  const blocked = blockedBy(mode);
  const local = ON_THIS_MAC();
  useEffect(() => () => setValue(""), []); // nothing typed outlives the panel
  const run = async (what: "save" | "test" | "remove") => {
    setBusy(what);
    setNote(null);
    if (what !== "test") setTest(null);
    const r = await act(what === "save" ? "key_save" : what === "test" ? "key_test" : "key_remove", info.name, what === "save" ? { value } : {});
    if (what === "save") setValue("");
    setBusy(null);
    if (!r.ok) setNote({ ok: false, text: r.plain });
    else if (what === "test") setTest(r.data as unknown as KeyTest);
    else setNote({ ok: true, text: what === "save" ? "Saved. Not tested yet." : "Removed from this app." });
    onChanged();
    await refresh();
  };
  const tested = test && (
    <div className={`m ${test.state === "ok" ? "ok" : test.state === "refused" ? "bad" : "warn"}`}>
      {test.state === "refused" ? `${test.note} The key stays saved; replace it.` : test.note}
    </div>
  );
  if (info.kind === "file")
    return (
      <div className="kbox">
        <div className="tl">Key file · {info.name}</div>
        <div className="m">{info.what}. This key is a file on this Mac, named in <code>.env</code>. A file is mounted when the app starts, so it is set there, not here.</div>
      </div>
    );
  return (
    <div className="kbox">
      <div className="tl">Key · {info.name}</div>
      <div className="m">{info.what}. {info.origin === "env" ? <>Set in <code>.env</code>. Change it there.</> : info.origin === "board" ? `Saved here${info.saved_at ? ` on ${new Date(info.saved_at).toLocaleDateString([], { day: "numeric", month: "short" })}` : ""}. The app never shows it again.` : "Not saved."}</div>
      {info.can_save && (local ? (
        <form className="drow" onSubmit={(e) => { e.preventDefault(); void run("save"); }} autoComplete="off">
          <input type="password" autoComplete="new-password" spellCheck={false} aria-label={`${info.name} value`} placeholder={info.origin === "board" ? "Paste a new key to replace it" : "Paste the key"}
            value={value} onChange={(e) => setValue(e.target.value)} disabled={!!busy || !!blocked} data-1p-ignore data-lpignore="true" />
          <button className="btn-check" type="submit" disabled={value.trim().length < 8 || !!busy || !!blocked}>{busy === "save" ? "Saving…" : info.origin === "board" ? "Replace" : "Save"}</button>
        </form>
      ) : <div className="m warn">Keys are saved on the Mac only. Open the app there to save this one.</div>)}
      <div className="drow">
        {info.origin !== "none" && <button className="btn-ghost" onClick={() => run("test")} disabled={!!busy || !!blocked}>{busy === "test" ? "Testing…" : "Test"}</button>}
        {info.origin === "board" && local && <button className="btn-ghost" onClick={() => run("remove")} disabled={!!busy || !!blocked}>{busy === "remove" ? "Removing…" : "Remove"}</button>}
        {!info.testable && info.origin !== "none" && <span className="m">No free test call: it is tested on its first real use.</span>}
      </div>
      {blocked && <div className="m warn">{blocked}</div>}
      {note && <div className={`m ${note.ok ? "ok" : "warn"}`}>{note.text}</div>}
      {tested}
    </div>
  );
}

// ---- one live signal -----------------------------------------------------------------------------------------------------

export function SourcePanel({ slug, now, mode, onClose }: { slug: string; now: number; mode: BoardMode; onClose: () => void }) {
  const { app, onRuns } = useEngine();
  const { data, error, reload } = useRead<WbSourceView>(app ? `/api/engine/whiteboard/source/${encodeURIComponent(slug)}?app=${encodeURIComponent(app)}` : null);
  useEffect(() => onRuns(reload), [onRuns, reload]);
  const s = data && data.slug === slug ? data : null;
  const [checked, setChecked] = useState<string | null>(null);
  const before = s?.state;
  const check = () => {
    setChecked(before ?? null);
    reload();
  };
  return (
    <Drawer label={`${slug}: source`} onClose={onClose}>
      <div className="dh">
        <Glyph id={slug} />
        <div><h2>{slug}</h2><div className="tr">live signal</div></div>
        {s && <span className={`ts src-${s.state}`}>{SOURCE_WORD[s.state] ?? s.state}</span>}
        <Close onClose={onClose} />
      </div>
      {error && <div className="twhy">{error} <button className="retry" onClick={reload}>Retry</button></div>}
      {!s && !error && <div className="shimmer" aria-label="Reading" />}
      {s && (
        <>
          <div className="tl">Now</div>
          <div className="tc">{s.words ?? ""}</div>
          <div className="dstats">
            <span><b>{s.state === "live" ? hoursWord(s.age_hours) : "—"}</b> since fetch</span>
            <span><b>{s.last_fetch ? ago(s.last_fetch, now) : "never"}</b> last fetch</span>
            <span><b>{s.newest_day ?? "—"}</b> newest day</span>
          </div>
          {s.state === "missing" && !s.missing_key && <div className="twhy held">Its key is there, but no fetch has been stored yet. It fills after its first scheduled read, or press Fetch now.</div>}
          {s.state === "idle" && <div className="twhy held">A collector exists and is not on a schedule. Schedules are set in Settings.</div>}
          {s.state === "stale" && <div className="twhy">Its last fetch is older than twice its schedule. Test the key, then fetch now.</div>}
          {s.key ? <KeyBox info={s.key} mode={mode} onChanged={reload} /> : <div className="m">This source needs no key.</div>}
          <div className="drow">
            <button className="btn-ghost" onClick={check}>Check again</button>
            {checked !== null && <span className={`m ${s.state === "live" ? "ok" : "warn"}`}>{s.state === "live" ? "Checked: it is live." : `Checked: still ${(SOURCE_WORD[s.state] ?? s.state).toLowerCase()}.`}</span>}
          </div>
          {s.state !== "idle" && <ActButton action={{ op: "numbers_refresh", label: "Fetch now", cost: "free: reads every number source once" }} mode={mode} />}
          <Link className="go" href="/settings">All connections in Settings →</Link>
        </>
      )}
    </Drawer>
  );
}

// ---- one card, and what the owner can do with it ---------------------------------------------------------------------------

export function CardActions({ id, mode }: { id: string; mode: BoardMode }) {
  const { data } = useEngine();
  const placed = findCard(data.queue, id);
  const { run } = useRun(id);
  const [seenSig, setSeenSig] = useState<{ id: string; sig: string | null }>({ id, sig: null });
  const sig = placed?.card.signature ?? null;
  if (seenSig.id !== id || (seenSig.sig === null && sig)) setSeenSig({ id, sig });
  const changed = seenSig.id === id && seenSig.sig !== null && sig !== null && sig !== seenSig.sig;
  const [done, setDone] = useState<string | null>(null);
  const blocked = blockedBy(mode);
  if (!data.queue) return <div className="m">Reading what you can do…</div>;
  if (!placed) return <div className="twhy">This card is not open any more. <Link href={historyLink(id)}>See its history →</Link></div>;
  const none = !placed.card.actions?.length;
  return (
    <div className="cact">
      <div className="tl">What you can do</div>
      {changed && (
        <div className="twhy">This card changed while it was open. Showing the new version. <button className="retry" onClick={() => setSeenSig({ id, sig })}>OK</button></div>
      )}
      {blocked && <div className="twhy">{blocked}</div>}
      {mode === "worker_off" && <div className="m">The worker is off. What you press runs when it is back.</div>}
      {none ? <div className="m">Nothing to do here. It moves by itself.</div> : run ? (
        <fieldset className="qx" disabled={!!blocked || changed} style={{ border: 0, padding: 0, margin: 0 }}>
          <Turn placed={placed} run={run} onDone={(t) => setDone(t)} goPlan={() => (window.location.href = cardLink(id))} />
        </fieldset>
      ) : <div className="m">Reading the card…</div>}
      {done && <div className="m ok">{done}</div>}
    </div>
  );
}

export function CardDetail({ id, names, mode, now, onTrace, onOpen, onClose }: {
  id: string; names: Record<string, string>; mode: BoardMode; now: number; onTrace: (id: string) => void; onOpen: (o: Open) => void; onClose: () => void;
}) {
  const { app, onRuns } = useEngine();
  const { data, error, reload } = useRead<WbCardView>(app ? `/api/engine/whiteboard/card/${encodeURIComponent(id)}?app=${encodeURIComponent(app)}` : null);
  useEffect(() => onRuns(reload), [onRuns, reload]);
  const card = data && data.mission_id === id ? data : null;
  return (
    <Drawer label={`${card?.title ?? "Card"}: card`} onClose={onClose}>
      <div className="dh">
        <div><h2>{card?.title ?? (error ? "Card" : "Reading…")}</h2><div className="tr">{card ? card.status : ""}</div></div>
        <Close onClose={onClose} />
      </div>
      {error && !card && <div className="twhy">{error === "Not found." ? "This card is not in this workspace." : error}</div>}
      <CardActions id={id} mode={mode} />
      {card && (
        <>
          <div className="drow"><button className="btn-ghost" onClick={() => onTrace(id)}>Trace it on the board</button><Link className="go" href={cardLink(id)}>Open in the Queue →</Link></div>
          <div className="tl">Its path</div>
          <ol className="path">
            {card.steps.map((s, i) => (
              <li key={i} className={s.status}>
                <span className="dot" />
                {s.agent ? <button className="lnk" onClick={() => onOpen({ k: "agent", id: s.agent! })}>{names[s.agent] ?? s.step}</button> : s.step}
                <span className="m">{s.status}</span>
              </li>
            ))}
          </ol>
          <div className="tl">Log</div>
          <div className="dlog">
            {card.lines.length === 0 && <div className="m">No lines yet.</div>}
            {card.lines.map((l, i) => <div key={i}><span className="at">{ago(l.at, now)}</span><span className="k">{l.kind}</span><span className="txt">{l.text}</span></div>)}
          </div>
        </>
      )}
    </Drawer>
  );
}

// ---- confirm the posts now --------------------------------------------------------------------------------------------------

// "Checking…" while the board's own confirm step runs or waits (it is the Analytics loop's step), or for a moment after the press.
export function ConfirmNow({ measure, mode }: { measure: WbAgent | undefined; mode: BoardMode }) {
  const { app, refresh } = useEngine();
  const [sent, setSent] = useState<{ at: number; note: string | null; ok: boolean } | null>(null);
  const running = !!measure?.working.some((w) => w.step === "button.posts_confirm");
  const blocked = blockedBy(mode);
  const go = async () => {
    setSent({ at: Date.now(), note: null, ok: true });
    const r = await act("posts_confirm", "-", { app });
    setSent({ at: Date.now(), ok: r.ok, note: r.ok ? "Checking with Postiz and the platforms. The rows change when it finishes." : r.plain });
    await refresh();
  };
  return (
    <div className="drow">
      <button className="btn-check" onClick={go} disabled={running || !!blocked || (!!sent && sent.ok && sent.note === null)}>{running ? "Checking…" : "Confirm now"}</button>
      <span className={`m ${sent && !sent.ok ? "warn" : ""}`}>{blocked ?? sent?.note ?? "Free. Reads the receipts and the platforms' numbers once."}</span>
    </div>
  );
}
