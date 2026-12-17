"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { acceptFor, CAP_WORDS, liveChoices, mediaKind, rowWords, RUNS_WORDS, scriptOf, testSummary, tryUrl, type LiveChoice } from "@/lib/flowtest";
import { usdFine } from "@/lib/format";
import { show } from "@/lib/pipeline";
import type { FlowIn, FlowTest, PaidCall, TestMedia, TestRow } from "@/lib/types";
import { Trace } from "./TryPanel";
import "./pipeline.css";

// What a test runs: the flow as it stands in the editor, a saved template by id, or a built-in template made of units.
export type TestSource = { flow: FlowIn } | { recipe: string } | { builtin: string };
type Opts = { mode: "rehearse" | "live"; live?: string[]; accept_usd?: number; brief?: { angle: string } };

// One test at a time for a screen: start it (the engine answers at once and runs it in the background), read its progress every second while
// it runs, stop it. The last test stays shown until another starts.
export function useFlowTest(app: string) {
  const [test, setTest] = useState<FlowTest | null>(null);
  const { busy, note, run } = useAction();
  const reading = useRef(false);
  const id = test?.id;
  const running = test?.state === "running";
  useEffect(() => {
    if (!id || !running) return;
    let live = true;
    const read = async () => {
      if (reading.current) return;
      reading.current = true;
      try {
        const res = await fetch(`/api/engine/flows/tests/${encodeURIComponent(id)}?app=${encodeURIComponent(app)}`, { cache: "no-store" });
        const body = (await res.json().catch(() => null)) as FlowTest | null;
        if (live && res.ok && body?.id === id) setTest(body);
      } catch {
        // the engine did not answer this time: the next read tries again
      } finally {
        reading.current = false;
      }
    };
    const h = setInterval(read, 1000);
    return () => { live = false; clearInterval(h); };
  }, [app, id, running]);
  const start = useCallback((source: TestSource, o: Opts) => run(o.mode === "live" ? "test-live" : "test", "flow_test", "", { app, ...source, ...o }, (r) => {
    const t = r.test as FlowTest;
    setTest(t);
    return t.mode === "live" ? `Live test started: at most ${usdFine(t.worst_usd)}. Each step shows below as it runs.` : "Test started on stand-ins, for $0. Each step shows below as it runs.";
  }), [app, run]);
  const stop = useCallback(() => {
    if (!id) return;
    void run("stop", "flow_test_stop", id, { app }, (r) => {
      setTest(r.test as FlowTest);
      return "Stopping after the call running now.";
    });
  }, [app, id, run]);
  return { test, start, stop, busy, note };
}
export type FlowTestState = ReturnType<typeof useFlowTest>;

// The test controls and the run itself: start on stand-ins for $0 or live (pick what calls its provider, see the worst cost, accept it), then
// every step as it starts, runs and ends, with what it made.
export default function TestPanel({ app, source, ft, blocked, stale }: {
  app: string;
  source: TestSource | null; // null: nothing to test yet
  ft: FlowTestState;
  blocked?: string | null; // why it cannot be tested now (a problem to fix first)
  stale?: boolean; // the flow changed since this test started
}) {
  const [angle, setAngle] = useState("");
  const [choices, setChoices] = useState<LiveChoice[] | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const quote = useAction();
  const { test, start, stop, busy, note } = ft;
  const running = test?.state === "running";
  const off = !source || !!blocked || !!busy || running;
  const brief = angle.trim() ? { brief: { angle: angle.trim() } } : {};
  const accept = choices ? acceptFor(choices, chosen) : 0;
  const askLive = () => {
    if (!source) return;
    void quote.run("quote", "flow_check", "", { app, ...source }, (r) => {
      const c = liveChoices((r.calls ?? []) as PaidCall[]);
      setChoices(c);
      setChosen(c.map((x) => x.cap));
      return c.length ? "Pick what calls its provider. The rest run on stand-ins." : "This template calls no model: a test on stand-ins is the real thing.";
    });
  };
  return (
    <div className="ft" aria-label="Test this template">
      <div className="ft-ctl">
        <label className="ft-ask">Ask it for <span className="os">(the reel&apos;s angle; empty: the workspace&apos;s first book as it is)</span>
          <input type="text" value={angle} maxLength={300} placeholder="e.g. Stop waiting to feel ready" onChange={(e) => setAngle(e.target.value)} disabled={running} />
        </label>
        <div className="row">
          <button type="button" className="qbtn primary" disabled={off} onClick={() => source && void start(source, { mode: "rehearse", ...brief })}>
            {busy === "test" ? "Starting…" : "Test · $0"}
          </button>
          <button type="button" className="qbtn" disabled={off || !!quote.busy} onClick={askLive}>{quote.busy ? "Reading the costs…" : "Live test…"}</button>
          {running && <button type="button" className="qbtn ghost" disabled={busy === "stop"} onClick={stop}>{busy === "stop" ? "Stopping…" : "Stop"}</button>}
        </div>
        {blocked && <p className="os">{blocked}</p>}
        <p className="os">The brief and the source decode are stand-ins, and booking is a stand-in that books and posts nothing. Each step between runs for real: code always, models on stand-ins for $0, or live.</p>
        {choices && choices.length > 0 && !running && (
          <fieldset className="ft-live">
            <legend>Run live</legend>
            {choices.map((c) => (
              <label key={c.cap} className="check">
                <input type="checkbox" checked={chosen.includes(c.cap)} onChange={(e) => setChosen(e.target.checked ? [...chosen, c.cap] : chosen.filter((x) => x !== c.cap))} />
                <span><b>{c.label}</b> · {c.who} · {c.paid ? `at most ${usdFine(c.usd)}` : "inside the monthly Claude limit"}</span>
              </label>
            ))}
            <div className="row">
              <button type="button" className="qbtn primary" disabled={off || !chosen.length}
                onClick={() => source && void start(source, { mode: "live", live: chosen, accept_usd: accept, ...brief })}>
                {busy === "test-live" ? "Starting…" : `Run the live test · up to ${usdFine(accept)}`}
              </button>
              <button type="button" className="qbtn ghost" onClick={() => setChoices(null)}>Cancel</button>
            </div>
            <p className="os">Unticked steps run on stand-ins. The test stops before it would spend more than you accept.</p>
          </fieldset>
        )}
        <div role="status">
          {quote.note && !quote.note.ok && <p className="pl-note bad">{quote.note.text}</p>}
          {note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}
        </div>
      </div>
      {test && <TestView app={app} t={test} stale={stale} />}
    </div>
  );
}

// A test as it runs: one line for the whole, then each row with its state, how it ran and what it made.
export function TestView({ app, t, stale }: { app: string; t: FlowTest; stale?: boolean }) {
  const { engineUrl } = useEngine();
  const done = t.state !== "running";
  return (
    <section className={`ft-run ${t.state}`} aria-label={`Test ${t.mode === "live" ? "live" : "on stand-ins"}${t.name ? ` of ${t.name}` : ""}`} aria-busy={!done}>
      <header className="ft-head">
        <span className={`qpill ${t.state === "done" ? (t.checked && !t.checked.passed ? "gate" : "ok") : t.state === "stopped" ? "gate" : "live"}`}>
          {t.state === "running" ? "● Running" : t.state === "done" ? "✓ Done" : "■ Stopped"}
        </span>
        <span className="qpill">{t.mode === "live" ? `live: ${t.live.map((c) => CAP_WORDS[c] ?? c).join(", ")}` : "stand-ins · $0"}</span>
        {t.mode === "live" && <span className="qpill">spent {usdFine(t.spent_usd)} of {usdFine(t.accept_usd)}</span>}
        <p role="status" aria-live="polite">{testSummary(t)}</p>
      </header>
      {stale && <p className="os">The template changed after this test started; the canvas no longer shows it.</p>}
      <ol className="ft-rows">
        {t.rows.map((r) => <Row key={r.key} app={app} t={t} r={r} engineUrl={engineUrl} />)}
      </ol>
      {t.video && (
        <div className="ft-reel">
          <video controls preload="metadata" src={tryUrl(engineUrl, app, t.id, t.video)} aria-label="The reel the test made" />
          {t.checked && <p className={`pl-note ${t.checked.passed ? "ok" : "bad"}`}>{t.checked.passed ? "The reel passed every check." : `Held: ${t.checked.reasons.join("; ")}`}</p>}
        </div>
      )}
      {done && <Trace trace={t.trace} />}
    </section>
  );
}

function Row({ app, t, r, engineUrl }: { app: string; t: FlowTest; r: TestRow; engineUrl: string }) {
  const open = r.state === "running" || r.state === "error" || (r.state === "done" && (r.out !== undefined || !!r.media?.length || r.key === "input"));
  const script = scriptOf(r.out);
  return (
    <li className={`ft-row s-${r.state}`} aria-current={r.state === "running" ? "step" : undefined}>
      <div className="ft-line">
        <span className="ft-dot" aria-hidden="true" />
        <span className="ft-n">{r.n != null ? String(r.n).padStart(2, "0") : r.key === "input" ? "in" : "out"}</span>
        <b className="ft-t">{r.label}</b>
        <span className={`ft-runs r-${r.runs.replace(" ", "-")}`}>{RUNS_WORDS[r.runs]}</span>
        <span className="ft-w">{rowWords(r)}{r.usd ? ` · ${usdFine(r.usd)}` : ""}</span>
      </div>
      {r.items && r.state === "running" && <progress className="ft-bar" max={r.items.of || 1} value={r.items.done} aria-label={`${r.label}: ${r.items.done} of ${r.items.of}`} />}
      {open && (
        <div className="ft-out">
          {r.error && <p className="pl-err">{r.error}</p>}
          {r.key === "input" && <BriefLine brief={t.brief} />}
          {r.unit === "decode_source" && r.state === "done" && <p className="os">A stand-in decode: one plain example of a source reel&apos;s shape. The Market tab was not read.</p>}
          {script && <Script s={script} />}
          {r.media && r.media.length > 0 && <Media app={app} id={t.id} media={r.media} engineUrl={engineUrl} />}
          {r.unit === "check_reel" && r.state === "done" && <CheckLine out={r.out} />}
          {r.key === "book" && r.state === "done" && <Booking out={r.out} />}
          {r.state === "done" && r.out !== undefined && r.key !== "book" && (
            <details>
              <summary>What came out</summary>
              <pre className="pl-pre">{show(r.out)}</pre>
            </details>
          )}
        </div>
      )}
    </li>
  );
}

function BriefLine({ brief }: { brief: Record<string, unknown> }) {
  const b = brief as { book?: string | null; chapter?: number | null; topic?: string; angle?: string; hook?: string; channels?: string[] };
  return (
    <p className="os">
      {b.book ? <>Book <b>{b.book}</b>{b.chapter ? `, chapter ${b.chapter}` : ""}</> : <>No book: {b.topic || "a subject of its own"}</>}
      {b.angle ? <> · angle “{b.angle}”</> : null}{b.hook ? ` · ${b.hook} hook` : ""}{b.channels?.length ? ` · for ${b.channels.join(", ")}` : ""}
    </p>
  );
}

function Script({ s }: { s: NonNullable<ReturnType<typeof scriptOf>> }) {
  return (
    <div className="ft-script">
      <p><b>Hook:</b> {s.hook}</p>
      <ol>
        {s.scenes.map((x, i) => (
          <li key={i}><b>{x.on_screen}</b> — “{x.narration}” <span className="os">picture: {x.image_prompt}</span></li>
        ))}
      </ol>
      {s.posts.length > 0 && <ul className="ul">{s.posts.map((p) => <li key={p.channel}><b>{p.channel}</b>: {p.title ? `${p.title} · ` : ""}{p.caption}</li>)}</ul>}
    </div>
  );
}

function Media({ app, id, media, engineUrl }: { app: string; id: string; media: TestMedia[]; engineUrl: string }) {
  return (
    <ul className="ft-media">
      {media.map((m) => {
        const url = tryUrl(engineUrl, app, id, m.path);
        const kind = mediaKind(m.path);
        const label = `${m.item != null ? `Item ${m.item + 1}: ` : ""}${m.path}`;
        return (
          <li key={m.path} className={`k-${kind}`}>
            {kind === "picture" ? (
              // eslint-disable-next-line @next/next/no-img-element -- the engine serves the test's own file
              <img src={url} alt={m.text ? `Picture: ${m.text}` : label} loading="lazy" />
            ) : kind === "sound" ? <audio controls preload="none" src={url} aria-label={`Narration: ${label}`} />
              : kind === "video" ? <video controls preload="metadata" src={url} aria-label={`Video: ${label}`} /> : null}
            {m.text && kind !== "picture" && <span className="ft-say">“{m.text}”</span>}
            <a href={url} target="_blank" rel="noopener noreferrer" className="mono">{m.item != null ? `#${m.item + 1}` : m.path.split("/").pop()}<span className="sr"> (opens in a new tab)</span></a>
          </li>
        );
      })}
    </ul>
  );
}

function CheckLine({ out }: { out: unknown }) {
  const c = out as { passed?: boolean; reasons?: string[] } | undefined;
  if (!c || typeof c.passed !== "boolean") return null;
  return <p className={`pl-note ${c.passed ? "ok" : "bad"}`}>{c.passed ? "Passed every check." : `Held: ${(c.reasons ?? []).join("; ")}`}</p>;
}

function Booking({ out }: { out: unknown }) {
  const b = out as { would_book?: { channel: string; caption: string; title?: string }[]; note?: string } | undefined;
  if (!b) return null;
  return (
    <div>
      <p className="os">{b.note}</p>
      {b.would_book && b.would_book.length > 0 && (
        <ul className="ul">{b.would_book.map((x) => <li key={x.channel}>Would book on <b>{x.channel}</b>: {x.title ? `${x.title} · ` : ""}{x.caption}</li>)}</ul>
      )}
    </div>
  );
}
