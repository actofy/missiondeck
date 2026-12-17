"use client";

import { useEngine } from "@/lib/engine";
import { findingLine, type Finding } from "@/lib/improve";
import { useRead } from "./queue/pipeline/useRead";

type Improve = { suggestions: { id: string; flow: string; target: string; status: string }[]; empty: string };
type System = {
  proofs: Record<string, { state?: string }>;
  stopped: boolean;
  findings: Finding[];
  project: { frozen: boolean; words: string };
  empty: string;
};

export default function ImproveScreen() {
  const { app } = useEngine();
  const query = app ? `?app=${encodeURIComponent(app)}` : "";
  const improve = useRead<Improve>(app ? `/api/engine/v2/improve${query}` : null);
  const system = useRead<System>("/api/engine/v2/system");
  return (
    <>
      <div className="ops-hero span-all">
        <span className="eyebrow">Growth operations / {app || "…"}</span>
        <h1 className="font-display text-[34px] font-semibold leading-[1.15]">Improve</h1>
        <p className="reading text-base text-muted">One measured opportunity per row. System findings are for the owner.</p>
      </div>
      <section className="card span-all gap-3 p-6">
        <h2 className="heading">Suggestions</h2>
        {improve.error && <p className="text-muted">{improve.error}</p>}
        {improve.data && improve.data.suggestions.length === 0 && <p className="text-muted">{improve.data.empty}</p>}
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {(improve.data?.suggestions ?? []).map((row) => (
            <li key={row.id} className="flex justify-between gap-3 border-t border-line pt-2 first:border-0 first:pt-0">
              <span>{row.flow} · {row.target}</span><span className="tag">{row.status}</span>
            </li>
          ))}
        </ul>
      </section>
      <section className="card span-all gap-3 p-6">
        <h2 className="heading">System · owner only</h2>
        {system.data?.stopped && <p>Stop work is on. Nothing new starts.</p>}
        {system.data?.project?.words && <p>{system.data.project.words}</p>}
        {system.data && system.data.findings.length === 0 && Object.keys(system.data.proofs).length === 0 && (
          <p className="text-muted">{system.data.empty}</p>
        )}
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {(system.data?.findings ?? []).map((finding, index) => (
            <li key={`${finding.kind}-${index}`} className="border-t border-line pt-2 first:border-0 first:pt-0">{findingLine(finding)}</li>
          ))}
          {Object.entries(system.data?.proofs ?? {}).map(([key, proof]) => (
            <li key={key}>{key} · {proof.state ?? "Not yet"}</li>
          ))}
        </ul>
      </section>
    </>
  );
}
