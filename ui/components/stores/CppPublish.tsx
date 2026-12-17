"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useAction } from "@/lib/act-client";
import { lastLine, OPEN, readPublish, type PublishView } from "@/lib/cpp-publish";
import { StatusLine } from "../engine/parts";

// Publish: what would go to App Store Connect, then one waiting card for exactly that list. The write itself runs from a Claude session.
export default function CppPublish({ app, onClose }: { app: string; onClose: () => void }) {
  const [view, setView] = useState<PublishView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const { busy, note, run } = useAction();
  const reload = useCallback(() => setTick((n) => n + 1), []);
  useEffect(() => {
    if (!app) return;
    let cancel = false;
    fetch(`/api/engine/cpp/publish?app=${encodeURIComponent(app)}`, { cache: "no-store" })
      .then(async (res) => { if (!res.ok) throw new Error(String(res.status)); return res.json(); })
      .then((body) => { if (!cancel) { setView(readPublish(body)); setError(null); } })
      .catch(() => { if (!cancel) setError("What Publish would send could not be read. Nothing was sent."); });
    return () => { cancel = true; };
  }, [app, tick]);

  const make = async () => {
    if (!view?.fingerprint) return;
    await run("publish", "cpp_publish", "-", { app, fingerprint: view.fingerprint },
      (d) => `Card ${String(d.id || "")} is in the Queue. Say yes there; it then waits for a Claude session to run the write.`);
    reload();
  };
  const open = view?.last && OPEN.has(view.last.status);
  const shots = view ? view.pages.reduce((n, p) => n + p.iphone + p.ipad, 0) : 0;

  return (
    <section className="sx-card" aria-labelledby="cpp-publish-h">
      <div className="sx-top">
        <h2 id="cpp-publish-h">Publish to App Store Connect</h2>
        <button type="button" className="qbtn ghost" onClick={onClose}>Close</button>
      </div>
      {error && <p role="alert" className="sx-note">{error}</p>}
      {!view && !error && <p role="status" className="os">Reading what would be sent…</p>}
      {view?.last && (
        <div className="sx-quote" role="status">
          <p>{lastLine(view.last)} <Link href="/queue">Open the Queue</Link></p>
          {view.last.handoff && <pre className="code" aria-label="The brief's path">{view.last.handoff}</pre>}
          {view.last.pages.length > 0 && (
            <div className="sx-scroll">
              <table>
                <thead><tr><th>Page</th><th>Result</th><th>Detail</th></tr></thead>
                <tbody>{view.last.pages.map((r) => <tr key={r.name}><td>{r.name}</td><td>{r.result}</td><td>{r.detail}</td></tr>)}</tbody>
              </table>
            </div>
          )}
        </div>
      )}
      {view && (
        <>
          {view.pages.length === 0 ? <p className="empty">Nothing to publish right now.</p> : (
            <>
              <p className="os">
                {view.pages.length} pages get new en-US screenshots ({shots} in all) from CPP Studio. Promotional text, deep links, keywords and page names stay as they are.
              </p>
              <div className="sx-scroll">
                <table>
                  <thead><tr><th>Page</th><th>Design</th><th>App Store Connect now</th><th>Change</th><th>iPhone</th><th>iPad</th></tr></thead>
                  <tbody>
                    {view.pages.map((p) => (
                      <tr key={p.page_id}>
                        <td>{p.name}</td><td>{p.family} · {p.design} · {p.review.replace(/-/g, " ")}</td><td>{p.storeVersion}</td><td>{p.action}</td><td>{p.iphone}</td><td>{p.ipad}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
          {view.skipped.length > 0 && (
            <div className="sx-sec">
              <p className="os"><strong>Not changed</strong></p>
              <ul className="sx-ev">{view.skipped.map((s) => <li key={s.name}><strong>{s.name}</strong><span>{s.why}</span></li>)}</ul>
            </div>
          )}
          {view.notes.length > 0 && <ul className="sx-note">{view.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
          <div className="row">
            <button type="button" className="qbtn primary" disabled={!view.fingerprint || busy !== null || !!open} onClick={() => void make()}>
              {busy ? "Making the card…" : `Make the publish card (${view.pages.length} pages)`}
            </button>
            <span className="os">{open ? "A publish card is already open." : "Nothing is sent yet: the card waits for your yes, then for a Claude session."}</span>
          </div>
          <StatusLine note={note} />
        </>
      )}
    </section>
  );
}
