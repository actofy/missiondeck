"use client";

import { useMemo, useState } from "react";
import { useStoreLocation } from "@/lib/cpp-route";
import { useEngine } from "@/lib/engine";
import { usd } from "@/lib/format";
import { useQuote } from "@/lib/quote";
import { readStores, readSuggestions, shortDate, STORE_NAME } from "@/lib/stores";
import { StatusLine } from "./engine/parts";
import Answers from "./stores/Answers";
import Funnel from "./stores/Funnel";
import Keywords from "./stores/Keywords";
import Listing from "./stores/Listing";
import Pages from "./stores/Pages";
import Reviews from "./stores/Reviews";
import Sources from "./stores/Sources";
import Suggested from "./stores/Suggested";
import Summary from "./stores/Summary";
import Tags from "./stores/Tags";
import CppPublish from "./stores/CppPublish";
import CppStudio from "./stores/CppStudio";
import MascotLibrary from "./stores/MascotLibrary";
import StoreNav from "./stores/StoreNav";
import "./queue/design.css";
import "./stores/stores.css";
import "./stores/cpp.css";

type Ask = { kind: "fetch"; topic: string } | { kind: "more" };
type Priced = Ask & { usd: number };

export default function StoresScreen() {
  const loc = useStoreLocation();
  const { data, app: chosen } = useEngine();
  const app = data.flow?.app || chosen;
  const [publishing, setPublishing] = useState(false);
  return (
    <div className="qx span-all">
      <div className="sx">
        <StoreNav loc={loc} publishing={publishing} onPublish={() => setPublishing((v) => !v)} />
        {publishing && <CppPublish app={app} onClose={() => setPublishing(false)} />}
        {loc.view === "cpp" ? <CppStudio app={app} loc={loc} /> : loc.view === "mascots" ? <MascotLibrary app={app} /> : <StoresOverview />}
      </div>
    </div>
  );
}

function StoresOverview() {
  const { data, app: chosen } = useEngine();
  const app = data.flow?.app || chosen;
  const d = useMemo(() => readStores(data.stores), [data.stores]);
  const suggestions = useMemo(() => readSuggestions(data["stores/suggestions"]), [data]);
  const { quote, busy: working, note, run, ask: askPrice, accept, drop } = useQuote<Priced>();
  const busy = working !== null;
  const [topic, setTopic] = useState("");
  const topics = d ? d.stores.flatMap((s) => s.topics) : [];

  const read = () => run("read", "stores_refresh", "-", { app }, () => "Both stores were read again. Free; no model was used.");
  // Without the accepted price the engine only returns the quote; nothing runs.
  const call = (p: Ask) => ({ op: p.kind === "fetch" ? ("stores_fetch" as const) : ("stores_more" as const), body: p.kind === "fetch" ? { app, topic: p.topic } : { app } });
  const ask = (p: Ask) => {
    const { op, body } = call(p);
    return askPrice(op, "-", body, (r) => {
      const q = r.needs === "accept" ? (r.quote as { max_usd?: unknown } | undefined) : undefined;
      return typeof q?.max_usd === "number" ? { ...p, usd: q.max_usd } : null;
    }, (r) => (r.needs === "accept" ? "The engine did not give a price, so nothing was sent." : "Started."));
  };
  const go = () => {
    if (!quote) return;
    const { op, body } = call(quote);
    return accept(op, "-", { ...body, accept_usd: quote.usd }, () => (quote.kind === "fetch" ? "The agent is reading. This page updates when it finishes." : "New suggestions were added."));
  };
  const chosenTopic = topic || topics[0]?.id || "";

  return (
    <>
        <div className="sx-top">
          <p className="muted">Everything about how the app is found in both stores: live text, ranks, pages, reviews, and what to do next.</p>
          <div className="row">
            <button type="button" className="qbtn primary" disabled={!app || busy} onClick={() => void read()}>Read the stores now</button>
            {topics.length > 0 && (
              <>
                <label className="sr-only" htmlFor="sx-topic">What the agent should read</label>
                <select id="sx-topic" className="qbtn" value={chosenTopic} onChange={(e) => setTopic(e.target.value)}>{topics.map((t) => <option key={t.id} value={t.id}>{t.what}</option>)}</select>
              </>
            )}
            <button type="button" className="qbtn" disabled={!app || busy || quote !== null || !chosenTopic} onClick={() => void ask({ kind: "fetch", topic: chosenTopic })}>Fetch with the agent</button>
          </div>
        </div>
        <p className="os">Reading is free. The agent reads what no direct path reaches (such as App Store tags) and costs money, so its price comes first{d ? `; up to ${usd(d.agent.max_usd)} each, ${usd(d.agent.room_usd)} left this month` : ""}. {d?.refreshedAt ? `Last read ${shortDate(d.refreshedAt)}.` : ""}</p>
        {quote !== null && (
          <div className="sx-quote" role="group" aria-label="Price to accept">
            <p>{quote.kind === "fetch" ? "The agent will read public pages and search the web, read only." : "The model will look over the numbers for ideas the rules cannot see."} It will cost at most <b>{usd(quote.usd)}</b>.</p>
            <div className="row">
              <button type="button" className="qbtn primary" disabled={busy} onClick={() => void go()}>Accept {usd(quote.usd)} and run</button>
              <button type="button" className="qbtn ghost" onClick={drop}>Cancel</button>
            </div>
          </div>
        )}
        <StatusLine note={note} />

        {d === null ? (
          <p role="status" className="sx-note">The stores have not been read yet. Press &ldquo;Read the stores now&rdquo;.</p>
        ) : (
          <>
            {d.refreshNote && <p className="os">{d.refreshNote}</p>}
            <div className="sx-strip">{d.stores.map((s) => <Summary key={s.id} s={s} fetchBtn={s.sources.some((x) => x.state !== "ok")} />)}</div>
            <Suggested list={suggestions} app={app} busyAll={busy || quote !== null} onMore={() => void ask({ kind: "more" })} />
            <div className="sx-cols">
              {d.stores.map((s) => (
                <section key={s.id} className="sx-card" aria-label={STORE_NAME[s.id]}>
                  <h2>{STORE_NAME[s.id]}</h2>
                  <Sources s={s} onFetch={(t) => void ask({ kind: "fetch", topic: t })} busy={busy || quote !== null} />
                  <Listing s={s} />
                  <Keywords list={s.keywords} />
                  <Funnel s={s} />
                  <Pages s={s} />
                  <Reviews s={s} />
                  <Tags s={s} />
                </section>
              ))}
            </div>
            <Answers d={d} />
          </>
        )}
    </>
  );
}
