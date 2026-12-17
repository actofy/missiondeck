"use client";

import { useMemo, type ReactNode } from "react";
import { useEngine } from "@/lib/engine";
import { EDITING_LAYOUT, normalizeEditing } from "@/lib/editing";
import { plural } from "@/lib/format";
import { AdsPart } from "../AdsScreen";
import Board from "../Board";
import { SecondCheck } from "../editing/EditingMaking";
import EditingPosting from "../editing/EditingPosting";
import EditingRules from "../editing/EditingRules";
import { SectionHead } from "../engine/parts";
import WorkflowEngine from "../market/WorkflowEngine";

function Part({ id, className = "", name, children }: { id: string; className?: string; name?: string; children: ReactNode }) {
  return (
    <section id={id} aria-labelledby={name ? undefined : `${id}-h`} aria-label={name} className={`flex min-w-0 scroll-mt-24 flex-col gap-4 ${className}`}>
      {children}
    </section>
  );
}

// The reel-making parts of the Queue (the board of reels, the loop, the rulebook, posting, ads), behind one button.
export default function ContentOps({ open, onToggle }: { open: boolean; onToggle: () => void }) {
  const { data } = useEngine();
  const ed = useMemo(() => normalizeEditing(data.editing), [data.editing]);
  const app = data.flow?.app || ed.app;
  return (
    <section className="span-all resource-drawer"><button type="button" aria-expanded={open} onClick={onToggle}>Content operations <span>{open ? "Hide" : "Show"}</span></button>
      {open && <div className="resource-body">
      <Part id="reels" name="Every reel, by stage" className="span-all gap-6">
        <Board />
        <div className="flex flex-col gap-3">
          <h2 className="heading">Second check</h2>
          <p className="reading text-sm text-muted">Every reel is measured before it ships.</p>
          <SecondCheck inspector={ed.inspector} />
        </div>
      </Part>

      <Part id="loop" className="4xl:col-span-2">
        <WorkflowEngine graph={ed.graph} trace={ed.trace} layout={EDITING_LAYOUT} showInputs={false} storeKey="cc-editing-graph-v1" tag="the loop" title="How a reel card runs" blurb="From our own results to the next reel, with every step as it runs." />
      </Part>

      <Part id="rules">
        <SectionHead id="rules-h" tag="rulebook" title={`${plural(ed.totals.rules, "rule")} from your comments.`} />
        <EditingRules rules={ed.rules} app={app} />
      </Part>

      <Part id="posting" className="5xl:col-span-2">
        <SectionHead id="posting-h" tag="posting" title="What is booked, and what we read afterwards." />
        <EditingPosting posting={ed.posting} />
      </Part>

      <Part id="ads" className="4xl:col-span-2 5xl:col-span-1">
        <SectionHead id="ads-h" tag="ads" title="Ads ladder" />
        <p className="reading text-base text-muted">Test, then repeat, then a paused ad draft. The two paid stages stay locked.</p>
        <AdsPart />
      </Part></div>}</section>
  );
}
