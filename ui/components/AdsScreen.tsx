"use client";

import { useEngine } from "@/lib/engine";
import { num, pct } from "@/lib/format";
import { EngineDown } from "./engine/parts";

// The ladder itself, without the page title: the Queue shows it as a section.
export function AdsPart() {
  const { data } = useEngine();
  const ads = data.ads;
  return (
    <>
      {!ads ? <p className="span-all text-muted">Loading the ladder…</p> : (
        <>
          <p className="span-all reading text-[14px] text-muted">
            Pass line {ads.pass === null ? "not set yet" : pct(ads.pass)}. Winner floor {pct(ads.winner_floor)}.
            {ads.gate ? ` Paid ads ${ads.gate.open ? "are open" : `stay locked (${ads.gate.have === null ? "unknown" : num(ads.gate.have)} of ${ads.gate.need === null ? "unknown" : num(ads.gate.need)} trial starts)`}.` : ""}
          </p>
          <ol className="cards span-all m-0 list-none gap-3 p-0 [--card-min:26rem]">
            {ads.stages.map((s, i) => (
              <li key={s.id} className={`card gap-2 p-5 ${s.locked ? "opacity-80" : ""}`}>
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="font-display text-xl font-semibold">{i + 1}. {s.title}</h3>
                  <span className="figure">{s.locked ? "Locked" : num(s.count)}</span>
                </div>
                <p className="text-[14px] text-muted">{s.rule}</p>
                {!s.locked && s.items.length > 0 && (
                  <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
                    {s.items.map((item) => (
                      <li key={item.id} className="flex flex-wrap items-baseline justify-between gap-2 border-t border-line pt-1.5 text-[14px]">
                        <span>{item.line || item.id}</span>
                        <span className="text-muted">{item.hold === null ? "" : pct(item.hold)}{item.views === null ? "" : ` · ${num(item.views)} views`}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ol>
        </>
      )}
    </>
  );
}

export default function AdsScreen() {
  const { data, failed } = useEngine();
  const ads = data.ads;
  return (
    <>
      <div className="span-all flex flex-col gap-1.5">
        <h1 className="font-display text-[34px] font-semibold leading-[1.15] tracking-[-0.01em]">Ads ladder</h1>
        <p className="reading text-base text-muted">Test, then repeat, then a paused ad draft. The two paid stages stay locked.</p>
      </div>
      {failed && !ads && <EngineDown />}
      <AdsPart />
    </>
  );
}
