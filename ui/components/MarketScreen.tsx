"use client";

import Link from "next/link";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useEngine } from "@/lib/engine";
import { normalizeMarket } from "@/lib/market";
import Lanes from "./market/Lanes";
import MakeSection from "./market/MakeSection";
import OurReels from "./market/OurReels";
import EvidenceMap from "./market/EvidenceMap";
import Leaderboard from "./market/Leaderboard";
import WorkflowEngine from "./market/WorkflowEngine";
import PatternsSection from "./PatternsScreen";

// The market's detailed views, one tab each, under the lanes. A tab is drawn the first time it is opened and kept after that.
const PARTS = [
  ["trend", "Market reels"],
  ["patterns", "Patterns"],
  ["ours", "Our reels & gaps"],
  ["accounts", "Accounts"],
  ["engine", "How it runs"],
  ["make", "Make a card"],
] as const;
type Part = (typeof PARTS)[number][0];
const isPart = (v: string): v is Part => PARTS.some(([id]) => id === v);
const partOf = (id: string): Part | null => {
  if (isPart(id)) return id;
  if (id.startsWith("make-")) return "make";
  const p = document.getElementById(id)?.closest<HTMLElement>("[data-part]")?.dataset.part ?? "";
  return isPart(p) ? p : null;
};

function MarketData({ market, app }: { market: ReturnType<typeof normalizeMarket>; app: string }) {
  const [on, setOn] = useState<Part>("trend");
  const [seen, setSeen] = useState<Set<Part>>(() => new Set<Part>(["trend"]));
  const bar = useRef<HTMLDivElement>(null);
  const open = useCallback((p: Part) => { setOn(p); setSeen((s) => (s.has(p) ? s : new Set(s).add(p))); }, []);

  useEffect(() => { // the address picks the tab: /market#patterns, /market#make-gap, or any id inside a tab
    const go = () => {
      const id = decodeURIComponent(window.location.hash.slice(1));
      const p = id ? partOf(id) : null;
      if (!p) return;
      open(p);
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const el = isPart(id) ? bar.current : document.getElementById(id) ?? bar.current;
        el?.scrollIntoView({ block: "start" });
      }));
    };
    go();
    window.addEventListener("hashchange", go);
    return () => window.removeEventListener("hashchange", go);
  }, [open]);

  const head = useRef<HTMLHeadingElement>(null);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => { // on a narrow screen the tabs scroll sideways: keep the open one in view, and again when the width changes
    const ul = list.current;
    if (!ul) return;
    const keep = () => {
      const t = ul.querySelector<HTMLElement>(`#tab-${on}`);
      if (t && ul.scrollWidth > ul.clientWidth) ul.scrollLeft = Math.max(0, t.offsetLeft - 16); // at once: a smooth scroll is cut short by the page scroll to the tab
    };
    keep();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(keep);
    ro.observe(ul);
    return () => ro.disconnect();
  }, [on]);
  const pick = (p: Part) => {
    open(p);
    history.replaceState(null, "", `#${p}`);
    // Scrolled down inside a long tab: start the new one at its top, under the bar.
    if ((head.current?.getBoundingClientRect().top ?? 0) < 0) requestAnimationFrame(() => head.current?.scrollIntoView({ block: "start" }));
  };
  const onKey = (e: React.KeyboardEvent) => { // left and right move between tabs
    const i = PARTS.findIndex(([id]) => id === on);
    const next = e.key === "ArrowRight" ? (i + 1) % PARTS.length : e.key === "ArrowLeft" ? (i - 1 + PARTS.length) % PARTS.length : -1;
    if (next < 0) return;
    e.preventDefault();
    pick(PARTS[next][0]);
    document.getElementById(`tab-${PARTS[next][0]}`)?.focus();
  };
  const panel = (p: Part, node: React.ReactNode) => (
    <div key={p} id={`panel-${p}`} role="tabpanel" aria-labelledby={`tab-${p}`} data-part={p} hidden={on !== p} className="min-w-0 pt-6">
      {seen.has(p) ? node : null}
    </div>
  );

  return (
    <section aria-labelledby="market-data-h" className="span-all mt-6 flex min-w-0 flex-col">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <h2 ref={head} id="market-data-h" className="font-display text-lg font-semibold">Market data</h2>
        <p className="text-[13px] text-muted">Everything the lanes are built on: the reels, the patterns, our own reels, the accounts and the loop.</p>
      </div>
      <div ref={bar} className="sticky top-0 z-30 -mx-1 mt-3 scroll-mt-2 border-b border-card-line bg-bg/90 px-1 backdrop-blur">
        <div ref={list} role="tablist" aria-label="Market data" onKeyDown={onKey} className="relative flex gap-1 overflow-x-auto [scrollbar-width:none]">
          {PARTS.map(([id, text]) => (
            <button key={id} id={`tab-${id}`} type="button" role="tab" aria-selected={on === id} aria-controls={`panel-${id}`} tabIndex={on === id ? 0 : -1}
              onClick={() => pick(id)}
              className={`-mb-px shrink-0 border-b-2 px-3 py-2.5 text-[13px] transition-colors ${on === id ? "border-accent font-medium text-ink" : "border-transparent text-muted hover:text-ink"}`}>
              {text}
            </button>
          ))}
        </div>
      </div>
      {panel("trend", <EvidenceMap market={market} app={app} />)}
      {panel("patterns", <PatternsSection />)}
      {panel("ours", <OurReels />)}
      {panel("accounts", <Leaderboard market={market} />)}
      {panel("engine", <div id="engine"><WorkflowEngine graph={market.graph} trace={market.trace} sources={market.sources} tag="workflow engine" title="How the market loop runs"
        blurb="Each step of the loop, its tool and its state. Inspect it while the backend keeps running." /></div>)}
      {panel("make", <MakeSection />)}
    </section>
  );
}

export default function MarketScreen() {
  const { data, app: chosen } = useEngine();
  const market = useMemo(() => normalizeMarket(data.market), [data.market]);
  const app = market.app || chosen;
  return (
    <>
      <header className="view-head span-all !border-b-0 !pb-0">
        <div><h1>Market</h1><p>Each lane is one market we watch. Run it live, ask for a suggestion, and send the best card to the Queue.</p></div>
        <Link href="/prompts?area=market" className="shrink-0 self-end text-[13px]">View prompts</Link>
      </header>
      <section aria-label="Market lanes" id="lanes" className="span-all scroll-mt-20"><Lanes /></section>
      <MarketData market={market} app={app} />
    </>
  );
}
