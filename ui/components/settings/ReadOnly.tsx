"use client";

import type { ReactNode } from "react";
import { cap, day, num } from "@/lib/format";
import type { Settings } from "@/lib/types";
import { label } from "@/lib/words";
import { Tag } from "../market/bits";

const WHERE = "Change it in config.yaml; this screen only shows it.";
const humanize = (k: string) => cap(k.replace(/_/g, " "));
const TH = "tag px-3 py-2 font-normal";

function Box({ tag, where = WHERE, children }: { tag: string; where?: string; children: ReactNode }) {
  return (
    <section aria-label={tag} className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
      <Tag>{tag}</Tag>
      {children}
      <p className="text-[12px] text-muted">{where}</p>
    </section>
  );
}

function KeyValues({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="m-0 flex flex-col">
      {rows.map(([k, v]) => (
        <div key={k} className="flex items-baseline justify-between gap-4 border-t border-line py-1.5 first:border-0">
          <dt className="text-[13px] text-muted">{k}</dt>
          <dd className="figure m-0 text-right text-[13px]">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

// Role to model, from the calls the jobs make. The engine does not report an effort level here.
export function Models({ calls }: { calls: { role: string; model: string }[] }) {
  const roles = [...new Map(calls.map((c) => [c.role, c.model])).entries()];
  return (
    <div className="cards [--card-min:22rem]">
      <Box tag="models by role" where="A role changes model only after a model trial shows the new one is as good. It is not changed here.">
        {roles.length === 0 ? (
          <p className="text-muted">The engine has not listed its model roles yet.</p>
        ) : (
          <KeyValues rows={roles.map(([r, m]) => [cap(r), m])} />
        )}
      </Box>
    </div>
  );
}

export function Everything({ s }: { s: Partial<Settings> | undefined }) {
  if (!s || typeof s !== "object" || !s.app) return <p className="rounded-xl border border-card-line bg-panel p-4 text-muted">The engine has not sent its settings yet.</p>;
  const { limits, lanes, channels, formats, scoring, targets } = s;
  const off = Object.entries(lanes?.off ?? {});
  return (
    <div className="cards [--card-min:22rem]">
      {limits && (
        <Box tag="limits">
          <KeyValues rows={Object.entries(limits).map(([k, v]): [string, ReactNode] => [humanize(k), num(v)])} />
        </Box>
      )}
      {lanes && (
        <Box tag="lanes">
          <p className="text-[13px]"><b className="font-semibold">On:</b> {lanes.active.length ? lanes.active.map(label).join(", ") : "none"}</p>
          {off.length > 0 ? (
            <ul className="m-0 list-disc pl-5 text-[13px] text-muted">
              {off.map(([k, why]) => (
                <li key={k}><b className="font-medium text-ink">{label(k)}</b> is off: {why}</li>
              ))}
            </ul>
          ) : (
            <p className="text-[13px] text-muted">No lane is switched off.</p>
          )}
        </Box>
      )}
      {channels && (
        <Box tag="posting routes" where={`${WHERE} ${s.judged_channel ? `Reels are judged on ${label(s.judged_channel)}.` : ""}`}>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[320px] border-collapse text-left text-[13px]">
              <thead><tr><th scope="col" className={TH}>channel</th><th scope="col" className={TH}>slots</th><th scope="col" className={TH}>route</th></tr></thead>
              <tbody>
                {Object.entries(channels).map(([k, c]) => (
                  <tr key={k} className="border-t border-line"><th scope="row" className="px-3 py-1.5 font-medium">{label(k)}</th><td className="figure px-3 py-1.5">{c.slots.join(", ")}</td><td className="px-3 py-1.5">{label(c.route)}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </Box>
      )}
      {formats && (
        <Box tag="formats" where={`${WHERE}${s.default_formats?.length ? ` Made by default: ${s.default_formats.map(label).join(", ")}.` : ""}`}>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[320px] border-collapse text-left text-[13px]">
              <thead><tr><th scope="col" className={TH}>format</th><th scope="col" className={TH}>length</th><th scope="col" className={TH}>needs a purchase</th></tr></thead>
              <tbody>
                {Object.entries(formats).map(([k, f]) => (
                  <tr key={k} className="border-t border-line"><th scope="row" className="px-3 py-1.5 font-medium">{label(k)}</th><td className="figure px-3 py-1.5">{f.min_s} to {f.max_s} s</td><td className="px-3 py-1.5">{f.needs_buy ? label(f.needs_buy) : "No"}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </Box>
      )}
      {scoring && (
        <Box tag="scoring">
          <KeyValues rows={Object.entries(scoring).map(([k, v]): [string, ReactNode] => [humanize(k), String(v)])} />
        </Box>
      )}
      {targets && (
        <Box tag="outside targets" where="Each target keeps the source it came from. They are shown beside results and never pass or stop a test. This screen does not change them.">
          {targets.length === 0 ? (
            <p className="text-muted">No targets are set.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {targets.map((t) => (
                <li key={`${t.metric}${t.max_s}`} className="flex flex-col gap-0.5 border-t border-line pt-2 first:border-0 first:pt-0">
                  <p className="text-[13px]"><b className="figure">{Number((t.value * 100).toFixed(1))}%</b> {label(t.metric).toLowerCase()} for reels up to {t.max_s} s <span className="text-muted">· since {day(t.since.slice(0, 10))}</span></p>
                  <p className="text-[12px] text-muted">{t.source}</p>
                </li>
              ))}
            </ul>
          )}
        </Box>
      )}
    </div>
  );
}
