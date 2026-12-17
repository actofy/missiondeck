"use client";

import { compact, day, num, pctWhole, safeUrl } from "@/lib/format";
import type { Search } from "@/lib/types";
import { label } from "@/lib/words";
import { Bar, ExtLink, StatBoxes } from "../engine/parts";
import { Tag } from "../market/bits";

const TH = "tag px-3 py-2.5 font-normal";

const KIND_NAME: Record<string, string> = { ours: "ours", competitor: "competitor", store: "app store", publisher: "publisher", forum: "forum", other: "other" };

export function DomainBoard({ domains }: { domains: Search["domains"] }) {
  const max = Math.max(0, ...domains.map((d) => d.share));
  return (
    <div className="overflow-x-auto rounded-xl border border-card-line bg-panel">
      <table className="w-full min-w-[820px] border-collapse text-left text-sm">
        <caption className="sr-only">Domains cited in the answers, most answers first</caption>
        <thead>
          <tr className="border-b border-card-line">
            {["domain", "kind", "answers", "share of answers", "questions", "an example"].map((h) => (
              <th key={h} scope="col" className={TH}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {domains.length === 0 && (
            <tr>
              <td colSpan={6} className="px-3 py-6 text-muted">No answers have been stored yet. Domains appear after the first run.</td>
            </tr>
          )}
          {domains.map((d) => {
            const ours = d.kind === "ours";
            const site = /^[a-z0-9.-]+$/i.test(d.domain) ? `https://${d.domain}` : undefined;
            const ex = safeUrl(d.examples[0]);
            return (
              <tr key={d.domain} className={`border-b border-line last:border-0 ${ours ? "bg-accent/10" : ""}`}>
                <td className="max-w-[240px] px-3 py-2.5 font-medium">
                  {site ? (
                    <ExtLink href={site}>{d.domain}</ExtLink>
                  ) : (
                    d.domain
                  )}
                  {ours && <span className="ml-2 text-[12px] font-normal text-link">our own</span>}
                </td>
                <td className="px-3 py-2.5">
                  <span className={`pill ${ours ? "border-accent text-link" : ""}`}>{KIND_NAME[d.kind] ?? label(d.kind)}</span>
                </td>
                <td className="figure px-3 py-2.5">{num(d.answers)}</td>
                <td className="px-3 py-2.5">
                  <span className="flex items-center gap-2">
                    <Bar value={d.share} max={max || 1} color={ours ? "var(--color-accent)" : "var(--color-nav)"} />
                    <span className="figure w-10 text-right text-[12px]">{pctWhole(d.share)}</span>
                  </span>
                </td>
                <td className="figure px-3 py-2.5">{num(d.questions)}</td>
                <td className="px-3 py-2.5">
                  {ex ? (
                    <ExtLink href={ex}>Open one<span className="sr-only"> of the pages {d.domain} was cited for</span></ExtLink>
                  ) : (
                    <span className="text-muted">None kept</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function PagesTable({ pages }: { pages: Search["pages"] }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-card-line bg-panel">
      <table className="w-full min-w-[1040px] border-collapse text-left text-sm">
        <caption className="sr-only">Our own pages and how ready each is to be quoted in an answer</caption>
        <thead>
          <tr className="border-b border-card-line">
            {["page", "words", "direct answer near the top", "statistics", "quotations", "sources", "markup", "last updated", "clicks", "issues"].map((h) => (
              <th key={h} scope="col" className={TH}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {pages.length === 0 && (
            <tr>
              <td colSpan={10} className="px-3 py-6 text-muted">No pages have been read yet. They appear after the first run.</td>
            </tr>
          )}
          {pages.map((p) => {
            const url = safeUrl(p.url);
            const n = (v: number | null | undefined) => (v === null || v === undefined ? "Unknown" : num(v));
            return (
              <tr key={p.url} className="border-b border-line align-top last:border-0">
                <td className="max-w-[260px] px-3 py-2.5 font-medium">
                  {url ? (
                    <ExtLink href={url}>{p.title || url}</ExtLink>
                  ) : (
                    p.title || "Untitled page"
                  )}
                </td>
                <td className="figure px-3 py-2.5">{n(p.words)}</td>
                <td className={`px-3 py-2.5 ${p.answer_first ? "text-green" : "text-amber"}`}>{p.answer_first ? "Yes" : "No"}</td>
                <td className="figure px-3 py-2.5">{n(p.statistics)}</td>
                <td className="figure px-3 py-2.5">{n(p.quotes)}</td>
                <td className="figure px-3 py-2.5">{n(p.sources)}</td>
                <td className="px-3 py-2.5">{p.schema.length ? p.schema.join(", ") : <span className="text-muted">None</span>}</td>
                <td className="px-3 py-2.5">{p.updated && /^\d{4}-\d{2}-\d{2}/.test(p.updated) ? day(p.updated) : <span className="text-muted">Unknown</span>}</td>
                <td className="figure px-3 py-2.5">{p.clicks === null || p.clicks === undefined ? <span className="font-sans text-[13px] font-normal text-muted">not connected</span> : compact(p.clicks)}</td>
                <td className="min-w-[220px] px-3 py-2.5 text-[13px] text-muted">{p.issues.length ? p.issues.join(" ") : "None found"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

const noteOf = (x: unknown): { title: string | null; text: string; at: string | null; url: string | undefined } | null => {
  if (typeof x === "string") return x.trim() ? { title: null, text: x, at: null, url: undefined } : null;
  if (!x || typeof x !== "object") return null;
  const o = x as Record<string, unknown>;
  const s = (v: unknown) => (typeof v === "string" && v.trim() ? v : null);
  const text = s(o.text) ?? s(o.note) ?? s(o.summary);
  const title = s(o.title);
  if (!text && !title) return null;
  return { title, text: text ?? "", at: s(o.at) ?? s(o.date), url: safeUrl(s(o.url)) };
};

export function VisitsAndLatest({ visits, latest }: { visits: Search["visits"]; latest: Search["latest"] }) {
  const v = (n: number | null | undefined) => (n === null || n === undefined ? "Not collected" : num(n));
  const notes = latest.map(noteOf).filter((n): n is NonNullable<ReturnType<typeof noteOf>> => n !== null);
  return (
    <div className="grid gap-3 lg:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
        <Tag>people by where they came from{visits.days ? ` · last ${num(visits.days)} days` : ""}</Tag>
        <StatBoxes
          className="grid-cols-2 sm:grid-cols-4"
          items={[
            { k: "from search", v: v(visits.search) },
            { k: "from AI answers", v: v(visits.ai) },
            { k: "from social", v: v(visits.social) },
            { k: "direct", v: v(visits.direct) },
          ]}
        />
      </div>
      <div className="flex min-w-0 flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
        <Tag>latest</Tag>
        {notes.length === 0 ? (
          <p className="text-muted">No notes yet.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {notes.slice(0, 3).map((n, k) => (
              <li key={k} className="flex flex-col gap-0.5 rounded-lg border border-card-line bg-card px-3 py-2">
                {n.at && !Number.isNaN(Date.parse(n.at)) && <Tag>{day(n.at)}</Tag>}
                {n.title && <p className="text-[13px] font-medium">{n.url ? <ExtLink href={n.url}>{n.title}</ExtLink> : n.title}</p>}
                {n.text && <p className="text-[13px] text-muted">{n.text}</p>}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
