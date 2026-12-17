"use client";

import type { ReactNode } from "react";
import { useZone } from "@/lib/engine";
import { plural, safeUrl, tidy, times, usd, when } from "@/lib/format";
import type { Card, SheetOurs, SheetSource } from "@/lib/types";
import { formatText, label, scoreText } from "@/lib/words";
import { Thumb } from "../market/bits";

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-1.5 border-t border-line pt-2.5 first:border-0 first:pt-0">
      <h4 className="label">{title}</h4>
      {children}
    </section>
  );
}

// "I {did a large effort} so you don't have to": the blanks are drawn as boxes.
function Template({ text }: { text: string }) {
  return (
    <p className="font-display text-lg font-semibold leading-snug">
      {text.split(/(\{[^}]*\})/g).map((part, k) =>
        part.startsWith("{") && part.endsWith("}") ? (
          <span key={k} className="mx-0.5 rounded-md border border-dashed border-accent bg-accent/10 px-1.5 text-link">
            {part.slice(1, -1)}
          </span>
        ) : (
          <span key={k}>{part}</span>
        ),
      )}
    </p>
  );
}

function Source({ s }: { s: SheetSource }) {
  const p = s.pattern;
  return (
    <Block title="Where it came from">
      <Template text={p.template} />
      {p.why && <p className="text-muted">{p.why}</p>}
      <p>
        {plural(p.reels, "reel")} in {plural(p.accounts, "account")}
        {p.median_outlier !== null && p.median_outlier !== undefined ? `, about ${times(p.median_outlier)} their usual views` : ""}.
      </p>
      {s.reels.length > 0 && (
        <ul className="m-0 grid list-none gap-2 p-0 sm:grid-cols-2">
          {s.reels.slice(0, 4).map((r) => {
            const url = safeUrl(r.url);
            return (
              <li key={r.id} className="flex gap-2.5 rounded-lg border border-card-line bg-bg p-2">
                <Thumb src={r.thumb} size={[48, 64]} className="rounded-md" />
                <div className="flex min-w-0 flex-col gap-0.5 text-[13px]">
                  <p className="line-clamp-3 font-medium">{r.opening ? `“${r.opening}”` : tidy(r.title)}</p>
                  <p className="text-muted">
                    {[r.account, r.outlier !== null ? `${times(r.outlier)} its usual views` : null].filter(Boolean).join(" · ")}
                  </p>
                  {url && (
                    <a href={url} target="_blank" rel="noopener noreferrer" className="flex min-h-11 items-center">
                      Open the reel<span className="sr-only"> (opens in a new tab)</span>
                    </a>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Block>
  );
}

const Quote = ({ term, text }: { term: string; text: string }) => (
  <p>
    <span className="text-muted">{term}: </span>
    <q className="font-medium">{text}</q>
  </p>
);

function Ours({ o, zone }: { o: SheetOurs; zone: string }) {
  const seconds = o.seconds ? `${o.seconds.replace(/\s*(-|–|—)\s*/, " to ").replace(/\s*s(econds)?$/i, "")} seconds allowed` : null;
  const book = `${o.book}${o.chapter !== null && o.chapter !== undefined ? `, chapter ${o.chapter}${o.chapter_title ? `: ${o.chapter_title}` : ""}` : ""}`;
  const videos = o.videos && o.videos.length > 1 ? o.videos : null;
  return (
    <Block title="Our version">
      {videos && (
        <ol className="m-0 flex list-none flex-col p-0 text-[13px]">
          {videos.map((v) => (
            <li key={v.n} className="flex flex-col gap-0.5 border-t border-line py-1.5 first:border-0">
              <span>
                <b>{v.when ? `Day ${v.n}` : v.n}</b> · {v.book}
                {v.chapter !== null && v.chapter !== undefined ? ` · chapter ${v.chapter}${v.chapter_title ? `: ${v.chapter_title}` : ""}` : ""}
                {v.when ? <span className="text-muted"> · {when(v.when, zone)}</span> : null}
              </span>
              {v.opening && <q className="font-medium">{v.opening}</q>}
            </li>
          ))}
        </ol>
      )}
      <p>
        {!videos && <b>{book}. </b>}{[formatText(o.format), seconds].filter(Boolean).join(" · ")}
      </p>
      {!videos && o.opening && <Quote term="Opens with" text={o.opening} />}
      {o.closing && <Quote term="Ends with" text={o.closing} />}
      {o.beats.length > 0 && (
        <ol className="m-0 grid list-none grid-cols-[auto_1fr] gap-x-3 gap-y-1 border-l border-ctrl-line pl-3 text-[13px]">
          {o.beats.map((b, i) => (
            <li key={i} className="contents">
              <span className="figure text-muted">{b.at}</span>
              <span>{b.what}</span>
            </li>
          ))}
        </ol>
      )}
    </Block>
  );
}

// What the critic said, above the sheet. A card the owner asked for is never held back: a low score is shown for the owner to judge.
export function Critic({ card }: { card: Card }) {
  const c = card.critic;
  if (!c || typeof c.score !== "number") return null;
  const mark = c.pass_mark ?? 8;
  const reasons = c.reasons.length > 0 && (
    <ul className="m-0 flex list-disc flex-col gap-0.5 pl-5">
      {c.reasons.map((r, i) => <li key={i}>{r}</li>)}
    </ul>
  );
  if (c.asked_by_owner && c.score < mark) {
    return (
      <div className="flex flex-col gap-1.5 rounded-xl border border-amber bg-bg p-3 text-[14px]">
        <p>The critic scored this {scoreText(c.score)} of 10. Cards it proposes itself need {scoreText(mark)}; you asked for this one, so it is here for you to judge.</p>
        {reasons}
      </div>
    );
  }
  return (
    <div className="text-[14px]">
      <p className="text-muted">The critic scored it {scoreText(c.score)} of 10.</p>
      {reasons && (
        <details>
          <summary className="min-h-11 cursor-pointer py-2.5 text-link">Its reasons</summary>
          {reasons}
        </details>
      )}
    </div>
  );
}

export default function Sheet({ card }: { card: Card }) {
  const zone = useZone();
  const s = card.sheet;
  if (!s) return null;
  const rich = !!(s.source || s.ours || s.made || s.posting);
  const post = s.posting;
  return (
    <div className="flex flex-col gap-2.5 rounded-xl border border-card-line bg-panel p-3 text-[14px]">
      {s.source && <Source s={s.source} />}
      {s.ours && <Ours o={s.ours} zone={zone} />}
      {s.made && (
        <Block title="How it will be made">
          <p>{s.made.how}</p>
          {s.made.note && <p className="text-muted">{s.made.note}</p>}
        </Block>
      )}
      <div className={`grid gap-2 sm:grid-cols-2 ${rich ? "border-t border-line pt-2.5" : ""}`}>
        {!s.ours && s.script && <p><b>Script.</b> {s.script}</p>}
        {!s.ours && <p><b>Shots.</b> {s.shots.length ? s.shots.join(" · ") : "The shots are set when the reel is written."}</p>}
        <p><b>Voice.</b> {s.voice}</p>
        <p><b>Music.</b> {s.music}</p>
        <p className="sm:col-span-2">
          <b>Price. {s.price}</b>
          {card.costs.model_usd > 0 && <span className="text-muted"> Model cost so far {usd(card.costs.model_usd)}.</span>}
        </p>
      </div>
      {post && (
        <Block title="Where and when it posts">
          <p>
            {post.channels.length ? post.channels.map(label).join(", ") : "No channel is named yet"}
            {post.when ? `, ${when(post.when, zone)}` : ""}.
          </p>
          {post.note && <p className="text-muted">{post.note}</p>}
        </Block>
      )}
      {rich && (
        <Block title="Checks it must pass">
          {card.checks.length ? (
            <ul className="m-0 flex list-disc flex-col gap-0.5 pl-5">
              {card.checks.map((c, i) => <li key={i}>{c}</li>)}
            </ul>
          ) : (
            <p className="text-muted">No checks listed.</p>
          )}
        </Block>
      )}
      {rich && (
        <Block title="When it is stopped">
          <p>{card.kill_rule}</p>
        </Block>
      )}
    </div>
  );
}
