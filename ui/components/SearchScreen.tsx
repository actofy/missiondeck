"use client";

import Link from "next/link";

import { useMemo, useSyncExternalStore } from "react";
import { parseStoreLocation, readBrowserLocation, storesOpen, subscribeBrowserLocation } from "@/lib/cpp";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { pctWhole, usd } from "@/lib/format";
import { normalizeSearch, SEARCH_LAYOUT, SEARCH_STEP_TARGETS } from "@/lib/search";
import StepStrip from "./engine/StepStrip";
import { Section, SectionHead, StatusLine } from "./engine/parts";
import { Counter } from "./market/bits";
import WorkflowEngine from "./market/WorkflowEngine";
import Mentions from "./search/Mentions";
import SearchGaps from "./search/SearchGaps";
import StoresScreen from "./StoresScreen";
import SearchMap from "./search/SearchMap";
import { DomainBoard, PagesTable, VisitsAndLatest } from "./search/SearchTables";

const target = (n: number) => SEARCH_STEP_TARGETS[Math.min(Math.max(n, 1), SEARCH_STEP_TARGETS.length) - 1];

// "Web · Stores": /search#stores opens the stores. CPP Studio and the mascot library stay inside that hash.
export default function SearchScreen() {
  const raw = useSyncExternalStore(subscribeBrowserLocation, readBrowserLocation, () => "");
  const stores = storesOpen(raw);
  const studio = parseStoreLocation(raw);
  const blurb = !stores ? "Track visibility across search and AI answers." : studio.view === "cpp" ? "Demo design concepts. Nothing here is published to a store." : studio.view === "mascots" ? "Demo’s original mascot poses, saved locally." : "How the app is found in the App Store and Google Play.";
  const go = (to: "web" | "stores") => {
    history.pushState(null, "", to === "stores" ? `${window.location.pathname}#stores` : window.location.pathname);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    window.dispatchEvent(new PopStateEvent("popstate"));
  };
  return (
    <>
      <header className="view-head span-all">
        <div><h1>Search</h1><p>{blurb}</p></div>
        <div className="view-tabs" role="group" aria-label="Where to look">
          <button type="button" aria-pressed={!stores} onClick={() => go("web")}>Web</button>
          <button type="button" aria-pressed={stores} onClick={() => go("stores")}>Stores</button>
        </div>
      </header>
      {stores ? <StoresScreen /> : <WebSearch />}
    </>
  );
}

function WebSearch() {
  const { data, app: chosen } = useEngine();
  const { busy, note, run: send } = useAction();
  const search = useMemo(() => normalizeSearch(data.search), [data.search]);
  const app = search.app || chosen;
  const { totals, run, sources } = search;
  const running = run.state === "running";

  const start = () => send("run", "search_run", "-", { app }, () => "The run has started. This screen updates as each step finishes.");

  return (
    <>
      <p className="span-all"><Link href="/prompts?area=search">View prompts</Link></p>

      <Section id="search-top" className="5xl:col-span-2">
        <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
          <SectionHead id="search-top-h" tag="coverage" title="Question coverage" />
          <ul aria-label="Totals" className="m-0 flex list-none flex-wrap items-center gap-2.5 p-0">
            <li className="pill !px-3 !py-1.5 font-mono"><b className="font-semibold"><Counter value={totals.questions} /></b> questions</li>
            <li className="pill !px-3 !py-1.5 font-mono"><b className="font-semibold"><Counter value={totals.answers} /></b> answers stored</li>
            <li className="pill !px-3 !py-1.5 font-mono"><b className="font-semibold">{totals.named_share !== null && totals.named_share !== undefined ? pctWhole(totals.named_share) : "Unknown"}</b> name us</li>
            <li className="pill !px-3 !py-1.5 font-mono"><b className="font-semibold"><Counter value={totals.pages} /></b> our pages</li>
          </ul>
        </div>

        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-card-line bg-panel p-3">
          <button type="button" className="btn bg-card" disabled={!app || busy !== null || running} aria-describedby="search-run-cost search-run-note" onClick={() => void start()}>
            {running ? "Running…" : busy !== null ? "Starting…" : "Run now"}
          </button>
          <p id="search-run-cost" className="reading min-w-0 flex-1 text-[13px] text-muted">
            A run asks each question twice with web search{run.max_usd > 0 ? ` and costs at most ${usd(run.max_usd)}` : ", and the engine has not set its limit yet"}.
            {running ? ` A run is going: ${usd(run.spent_usd)} so far.` : ""}
            {run.note ? ` ${run.note}` : ""}
          </p>
        </div>
        <StatusLine id="search-run-note" note={note} />
        {totals.last_run === null && totals.questions === 0 && <p className="rounded-lg border border-card-line bg-card p-3 text-sm text-muted">No run has happened yet. &ldquo;Run now&rdquo; asks the questions and fills this screen.</p>}

        <ul aria-label="Sources" className="m-0 flex list-none flex-wrap gap-2 p-0">
          {sources.length === 0 && <li className="text-[13px] text-muted">The engine has not listed its sources yet.</li>}
          {sources.map((s) => (
            <li key={s.id} className={`flex max-w-[min(100%,24rem)] flex-col gap-0.5 rounded-lg border bg-panel px-3 py-1.5 ${s.state === "locked" ? "border-dashed border-ctrl-line text-muted" : "border-card-line"}`}>
              <span className="flex items-center gap-1.5 text-[13px]">
                <span aria-hidden="true" className={`h-2 w-2 rounded-full ${s.state === "locked" ? "bg-amber" : "bg-green"}`} />
                {s.label}
                <span className={`font-mono text-[10px] ${s.state === "locked" ? "text-amber" : "text-green"}`}>{s.state}</span>
              </span>
              {s.note && <span className="text-[11px] leading-snug text-muted">{s.note}</span>}
            </li>
          ))}
        </ul>
      </Section>
      <details className="resource-drawer span-all"><summary>Search workflow</summary><StepStrip name="Search" steps={search.steps} targetFor={target} /></details>

      <Section id="search-map" className="4xl:col-span-2 5xl:col-span-1">
        <SectionHead id="search-map-h" tag="map" title="Who is named when someone asks." />
        {search.questions.length === 0 && <p className="rounded-xl border border-card-line bg-panel p-4 text-muted">No questions have been read yet.</p>}
        <SearchMap search={search} app={app} />
      </Section>

      <Section id="search-gaps">
        <SectionHead id="search-gaps-h" tag="gap grid" title="Where the answers name someone else." />
        <SearchGaps search={search} app={app} />
      </Section>

      <Section id="search-loop" labelledBy="workflow-title">
        <WorkflowEngine graph={search.graph} trace={search.trace} sources={sources} showInputs={false} layout={SEARCH_LAYOUT} storeKey="cc-search-graph-v1" tag="the loop" title="The search loop" blurb="From the sources we ask to the page we publish, with every step as it runs." />
      </Section>

      <Section id="search-leaderboard">
        <SectionHead id="search-leaderboard-h" tag="leaderboard" title="The domains answers cite most." />
        <DomainBoard domains={search.domains} />
      </Section>

      <Section id="search-mentions">
        <SectionHead id="search-mentions-h" tag="backlinks" title="Places that can link to us." />
        <p className="reading text-sm text-muted">
          A backlink is another site linking to ours. Search engines treat that link as a vote for the page. These are sites the answers already cite. You send the note or the post. Nothing is sent from here.
        </p>
        <Mentions app={app} mentions={search.mentions} />
      </Section>

      <Section id="search-pages">
        <SectionHead id="search-pages-h" tag="our pages" title="How ready each of our pages is to be quoted." />
        <PagesTable pages={search.pages} />
      </Section>

      <Section id="search-visits" className="4xl:col-span-1 5xl:col-span-3">
        <SectionHead id="search-visits-h" tag="visits and notes" title="Who arrives, and what changed." />
        <VisitsAndLatest visits={search.visits} latest={search.latest} />
      </Section>
    </>
  );
}
