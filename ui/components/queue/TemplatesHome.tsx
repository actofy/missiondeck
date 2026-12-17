"use client";

import { useMemo, useState, type ActionDispatch, type CSSProperties } from "react";
import { openFragment } from "@/lib/hash";
import { draftState, type History, type HistoryAction } from "@/lib/flowdraft";
import { stepFacts } from "@/lib/flowgraph";
import { groupTemplates } from "@/lib/runs";
import { buildHash, keyOf, nameFor, ownHash, OWN_RUNNER, tplHash } from "@/lib/tplview";
import type { FlowStepIn, Template, UnitCatalog } from "@/lib/types";
import { leaveOk } from "./studio/Switcher";
import { Glyph, hueOf } from "./studio/theme";

const hue = (h: string) => ({ "--hue": h }) as CSSProperties;
const words = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

type Props = {
  list: Template[] | undefined; // the engine's built-in templates
  cat: UnitCatalog | null; // units, blocks and your templates; null while it is read
  catError: string | null;
  h: History;
  dispatch: ActionDispatch<[HistoryAction]>;
};

// The Templates overview: what a card can run. Your own templates first (the ones you build and change most), then your blocks (the reusable
// pieces they are made of), then the flows the engine ships with. One search box narrows all three.
export default function TemplatesHome({ list, cat, catError, h, dispatch }: Props) {
  const [q, setQ] = useState("");
  const find = q.trim().toLowerCase();
  const hit = (...texts: (string | null | undefined)[]) => !find || texts.some((t) => t?.toLowerCase().includes(find));

  const units = useMemo(() => cat?.units ?? [], [cat]);
  const blocks = useMemo(() => cat?.blocks ?? [], [cat]);
  const byUnit = useMemo(() => new Map(units.map((u) => [u.name, u])), [units]);
  const groups = useMemo(() => (cat?.groups?.length ? cat.groups : [...new Set(units.map((u) => u.group ?? "Other"))]), [cat, units]);
  const hues = (steps: FlowStepIn[]) => steps.map((s) => hueOf(stepFacts(s, byUnit, cat?.parts ?? [], blocks).group, groups));

  const draft = h.now;
  const where = cat ? draftState(draft, cat.recipes, units, blocks).state : "empty";
  const mine = (cat?.recipes ?? []).filter((r) => !r.archived && hit(r.name, r.note)).sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === "reel" ? -1 : 1));
  const pieces = blocks.filter((b) => !b.archived && hit(b.name, b.note, byUnit.get(b.unit)?.label, ...b.tags));
  const builtIn = groupTemplates((list ?? []).filter((t) => t.id !== OWN_RUNNER)).map((g) => ({ ...g, items: g.items.filter((t) => hit(nameFor(t), keyOf(t), t.what)) }))
    .filter((g) => g.items.length);
  const runner = list?.find((t) => t.id === OWN_RUNNER);

  const draftName = draft.flow.name.trim() || (draft.flow.kind === "part" ? "Untitled part" : "Untitled template");
  const start = (kind: "reel" | "part", preset?: string) => {
    const unsaved = where === "new" || where === "edited";
    if (!leaveOk(draftName, unsaved)) return;
    if (preset && cat?.presets[preset]) dispatch({ type: "preset", preset: cat.presets[preset] });
    else dispatch({ type: "blank", kind });
    openFragment(buildHash());
  };

  return (
    <section className="qx span-all tp" aria-label="Templates">
      <header className="tp-head">
        <div>
          <h2>Templates</h2>
          <p className="os">A template is what a card runs, step by step. Build your own from blocks, or tune one the engine ships with.</p>
        </div>
        <div className="tp-actions">
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find a template or block" aria-label="Find a template or block" />
          <button type="button" className="qbtn" disabled={!cat} onClick={() => start("part")} title="A piece other templates use as one step">New part</button>
          <button type="button" className="qbtn primary" disabled={!cat} onClick={() => start("reel")}><Glyph kind="plus" size={14} /> New template</button>
        </div>
      </header>

      <section className="tp-sec" aria-labelledby="tp-mine">
        <div className="tp-sec-h">
          <h3 id="tp-mine" className="lab">Your templates <span>{cat ? words(mine.length, "template") : ""}</span></h3>
          {runner && <a className="tp-link" href={tplHash(keyOf(runner))}>Run settings for these →</a>}
        </div>
        {catError ? <p className="pl-note bad" role="status">Your templates could not be read: {catError}</p> : !cat ? <p className="empty" role="status">Reading your templates…</p> : (
          <div className="tp-grid">
            {where === "new" && !find && (
              <a className="tp-card draft" href={buildHash()}>
                <span className="tp-top"><span className="qtag live">In progress</span><span className="os">not saved</span></span>
                <b className="tp-name">{draftName}</b>
                <Dots hues={hues(draft.flow.steps)} />
                <span className="os">{words(draft.flow.steps.length, "step")} · continue where you left off</span>
              </a>
            )}
            {mine.map((r) => {
              const open = draft.editing === r.id && where === "edited";
              return (
                <a key={r.id} className="tp-card" href={ownHash(r.id)}>
                  <span className="tp-top">
                    <span className="qtag">{r.kind === "part" ? "Part" : "Template"}</span>
                    <span className="qpill">v{r.version}</span>
                    {open && <span className="qpill gate">edited, not saved</span>}
                  </span>
                  <b className="tp-name">{r.name}</b>
                  <p className="os tp-note">{r.note || (r.kind === "part" ? "Used as one step inside other templates." : "Brief in, checked reel out.")}</p>
                  <Dots hues={hues(r.steps)} />
                  <span className="os">{words(r.steps.length, "step")} · {r.kind === "part" ? "hands its result back" : r.book ? "books and measures" : "review only"}</span>
                </a>
              );
            })}
            {!find && (
              <div className="tp-card new" role="group" aria-label="Start a template">
                <b className="tp-name"><Glyph kind="plus" size={14} /> Start a template</b>
                <p className="os">Empty, or from one of these. You can change every step.</p>
                <div className="tp-starts">
                  <button type="button" className="qbtn" onClick={() => start("reel")}>Empty</button>
                  {Object.entries(cat.presets).map(([k, p]) => (
                    <button key={k} type="button" className="qbtn" title={p.note} onClick={() => start(p.kind, k)}>{p.name}{p.kind === "part" ? " (part)" : ""}</button>
                  ))}
                </div>
              </div>
            )}
            {find && mine.length === 0 && <p className="empty">None of your templates match.</p>}
          </div>
        )}
      </section>

      {cat && (
        <section className="tp-sec" aria-labelledby="tp-blocks">
          <div className="tp-sec-h">
            <h3 id="tp-blocks" className="lab">Blocks <span>saved settings for one step, reused across your templates</span></h3>
          </div>
          {pieces.length === 0 ? (
            <p className="empty">{find ? "No block matches." : "No blocks yet. In the editor, choose a step and keep its settings as a block."}</p>
          ) : (
            <div className="tp-blocks">
              {pieces.map((b) => {
                const u = byUnit.get(b.unit);
                const used = b.used_by.length;
                return (
                  <a key={b.id} className="tp-block" href={buildHash(b.id)} style={hue(hueOf(u?.group ?? b.group, groups))}
                    title={used ? `Used in ${b.used_by.map((x) => x.name).join(", ")}` : "Not used in a template yet"}>
                    <span className="tp-ico"><Glyph kind={u?.capability ?? "code"} size={15} /></span>
                    <span className="tp-bt"><b>{b.name}</b><span className="os">{u?.label ?? b.unit} · v{b.version}</span></span>
                    <span className={`tp-used${used ? "" : " none"}`}>{used ? `in ${used}` : "unused"}</span>
                  </a>
                );
              })}
            </div>
          )}
        </section>
      )}

      <section className="tp-sec" aria-labelledby="tp-built">
        <div className="tp-sec-h">
          <h3 id="tp-built" className="lab">Built in <span>flows the engine ships with: their steps are code, their run settings are yours</span></h3>
        </div>
        {!list ? <p className="empty" role="status">The engine has not sent its templates yet.</p> : builtIn.length === 0 ? <p className="empty">No built-in template matches.</p> : (
          <div className="tp-lanes">
            {builtIn.map((g) => (
              <div key={g.id} className="tp-lane">
                <h4>{g.title}</h4>
                <div className="tp-list">
                  {g.items.map((t) => (
                    <a key={t.id} className="tp-row" href={tplHash(keyOf(t))}>
                      <span className="tp-rn">{nameFor(t)}</span>
                      <span className="os">{t.cards ? words(t.cards, "card") : "no cards yet"}</span>
                    </a>
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>
    </section>
  );
}

// A template's steps as a row of lights, each in the colour of its step's group: the same colours its nodes have on the canvas.
function Dots({ hues }: { hues: string[] }) {
  if (!hues.length) return <span className="tp-dots empty" aria-hidden="true" />;
  return <span className="tp-dots" aria-hidden="true">{hues.map((c, i) => <i key={i} style={hue(c)} />)}</span>;
}
