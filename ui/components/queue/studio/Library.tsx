"use client";

import { useState, type CSSProperties, type DragEvent, type RefObject } from "react";
import { useAction } from "@/lib/act-client";
import { BLOCK, DATA_WORDS, PART } from "@/lib/pipeline";
import type { BlockInfo, UnitCatalog, UnitInfo } from "@/lib/types";
import { doerWord } from "../pipeline/Fields";
import { DRAG_TYPE, Glyph, hueOf, NEUTRAL, type Focus, type Seed } from "./theme";

type Missing = { name: string; label: string; what: string; reads: string[]; makes: string; capability: string; settings: string[] };
type Drafted = { kind: "block"; block: { unit: string; name: string; note: string; tags: string[]; params: Record<string, unknown>; candidates: number }; why: string; problem?: string }
  | { kind: "missing"; missing: Missing; why: string };

const drag = (name: string) => (e: DragEvent) => {
  e.dataTransfer.setData(DRAG_TYPE, name);
  e.dataTransfer.effectAllowed = "copy";
};

// The library: every unit and the blocks saved from it, shelved by the unit's group. Click one to open it, press + or drag it onto the canvas
// to make it the flow's next step. A block is one unit's settings kept under a name; a unit is the bare thing, with its own defaults.
export default function Library({ app, cat, focus, part, full, search, onFocus, onAdd }: {
  app: string;
  cat: UnitCatalog;
  focus: Focus;
  part: boolean; // the flow being built is a part: it cannot hold another part
  full: boolean; // the flow has all the steps it may have
  search: RefObject<HTMLInputElement | null>;
  onFocus: (f: Focus) => void;
  onAdd: (name: string, version?: number) => void;
}) {
  const [query, setQuery] = useState("");
  const [archived, setArchived] = useState(false);
  const units = cat.units;
  const blocks = cat.blocks ?? [];
  const byUnit = new Map(units.map((u) => [u.name, u]));
  const groups = cat.groups?.length ? cat.groups : [...new Set(units.map((u) => u.group ?? "Other"))];
  const q = query.trim().toLowerCase();
  const hitBlock = (b: BlockInfo) => !q || [b.name, b.note, b.unit, byUnit.get(b.unit)?.label ?? "", ...b.tags].some((x) => x.toLowerCase().includes(q));
  const hitUnit = (u: UnitInfo) => !q || u.label.toLowerCase().includes(q) || u.name.includes(q) || (DATA_WORDS[u.makes] ?? u.makes).toLowerCase().includes(q);
  const shown = blocks.filter((b) => (archived || !b.archived) && hitBlock(b));
  const parts = part ? [] : cat.parts.filter((p) => p.ok && !p.archived && (!q || p.name.toLowerCase().includes(q)));
  const hidden = blocks.filter((b) => b.archived).length;
  const nothing = !shown.length && !units.some(hitUnit) && !parts.length;

  return (
    <aside className="st-lib nokey" aria-label="The library of blocks and units">
      <header className="st-lib-h">
        <div className="row" style={{ justifyContent: "space-between" }}>
          <h3>Library</h3>
          <span className="os">{blocks.filter((b) => !b.archived).length} blocks · {units.length} units</span>
        </div>
        <input ref={search} type="search" value={query} placeholder="Find a block, unit or tag" aria-label="Find a block, unit or tag" onChange={(e) => setQuery(e.target.value)} />
        {hidden > 0 && <label className="st-check"><input type="checkbox" checked={archived} onChange={(e) => setArchived(e.target.checked)} /> Show {hidden} archived</label>}
      </header>
      <div className="st-lib-list">
        <Describe app={app} units={units} onBlock={(unit, seed) => onFocus({ kind: "unit", name: unit, seed })} />
        {groups.map((g) => {
          const gu = units.filter((u) => (u.group ?? "Other") === g && hitUnit(u));
          const gb = shown.filter((b) => b.group === g);
          if (!gu.length && !gb.length) return null;
          const color = hueOf(g, groups);
          return (
            <section key={g} className="st-group" style={{ "--hue": color } as CSSProperties} aria-label={g}>
              <h4 className="st-group-h"><i aria-hidden="true" />{g}<span>{gb.length + gu.length}</span></h4>
              {gb.map((b) => {
                const u = byUnit.get(b.unit);
                const late = b.used_by.filter((x) => x.behind).length;
                const used = new Set(b.used_by.map((x) => x.id)).size;
                const on = focus?.kind === "block" && focus.id === b.id;
                const usable = b.ok && !b.archived && !full;
                return (
                  <div key={b.id} className={`st-item${on ? " on" : ""}${b.archived ? " off" : ""}`} draggable={usable} onDragStart={usable ? drag(`${BLOCK}${b.id}`) : undefined}>
                    <button type="button" className="st-item-main" aria-pressed={on} onClick={() => onFocus({ kind: "block", id: b.id })}
                      aria-label={`Block ${b.name}, version ${b.version}${late ? `, ${late} behind` : ""}${b.ok ? "" : ", does not fit its unit"}${b.archived ? ", archived" : ""}`}>
                      <span className="st-ico sm"><Glyph kind={u?.capability ?? (u ? "code" : "unknown")} /></span>
                      <span className="st-item-t">{b.name}<i>v{b.version}</i></span>
                      <span className="st-item-s">{u?.label ?? b.unit} · {used ? `used in ${used}` : "not used yet"}{b.archived ? " · archived" : ""}</span>
                      {(late > 0 || !b.ok) && <span className="st-item-w">{b.ok ? `${late} step${late === 1 ? "" : "s"} on an older version` : "Does not fit its unit now"}</span>}
                      {b.tags.length > 0 && <span className="st-tags">{b.tags.map((t) => <i key={t}>{t}</i>)}</span>}
                    </button>
                    <button type="button" className="st-item-add" disabled={!usable} onClick={() => onAdd(`${BLOCK}${b.id}`, b.version)} aria-label={`Add ${b.name} to the flow`} title="Add to the flow">
                      <Glyph kind="plus" size={14} />
                    </button>
                  </div>
                );
              })}
              {gu.map((u) => {
                const on = focus?.kind === "unit" && focus.name === u.name;
                return (
                  <div key={u.name} className={`st-item unit${on ? " on" : ""}`} draggable={!full} onDragStart={full ? undefined : drag(u.name)}>
                    <button type="button" className="st-item-main" aria-pressed={on} onClick={() => onFocus({ kind: "unit", name: u.name })} aria-label={`Unit ${u.label}: make a new block of it`}>
                      <span className="st-ico sm"><Glyph kind={u.capability ?? "code"} /></span>
                      <span className="st-item-t">{u.label}</span>
                      <span className="st-item-s">{u.capability ? `${u.choices[0]?.provider ?? ""} ${doerWord(u.capability)}` : "code"} → {DATA_WORDS[u.makes] ?? u.makes}</span>
                    </button>
                    <button type="button" className="st-item-add" disabled={full} onClick={() => onAdd(u.name)} aria-label={`Add ${u.label} to the flow`} title="Add to the flow">
                      <Glyph kind="plus" size={14} />
                    </button>
                  </div>
                );
              })}
            </section>
          );
        })}
        {parts.length > 0 && (
          <section className="st-group" style={{ "--hue": NEUTRAL } as CSSProperties} aria-label="Parts">
            <h4 className="st-group-h"><i aria-hidden="true" />Parts<span>{parts.length}</span></h4>
            {parts.map((p) => (
              <div key={p.id} className="st-item" draggable={!full} onDragStart={full ? undefined : drag(`${PART}${p.id}`)}>
                <button type="button" className="st-item-main" disabled={full} onClick={() => onAdd(`${PART}${p.id}`)} aria-label={`Part ${p.name}: add it to the flow`}>
                  <span className="st-ico sm"><Glyph kind="part" /></span>
                  <span className="st-item-t">{p.name}<i>v{p.version}</i></span>
                  <span className="st-item-s">{p.steps.length} steps → {DATA_WORDS[p.makes ?? ""] ?? p.makes}</span>
                </button>
                <button type="button" className="st-item-add" disabled={full} onClick={() => onAdd(`${PART}${p.id}`)} aria-label={`Add ${p.name} to the flow`} title="Add to the flow">
                  <Glyph kind="plus" size={14} />
                </button>
              </div>
            ))}
          </section>
        )}
        {nothing && <p className="empty" role="status">Nothing in the library matches “{query.trim()}”.</p>}
        {full && <p className="os" role="status">The flow has all the steps a template may have. Remove one to add another.</p>}
      </div>
    </aside>
  );
}

// Say what block you need; one Claude call proposes a unit and its settings, the engine checks them, and the draft opens in the editor unsaved.
// When no unit can do it, it names the unit that would, and that can go to the Board as engineering work for the owner to approve.
function Describe({ app, units, onBlock }: { app: string; units: UnitInfo[]; onBlock: (unit: string, seed: Seed) => void }) {
  const [ask, setAsk] = useState("");
  const [missing, setMissing] = useState<{ missing: Missing; why: string } | null>(null);
  const { busy, note, run } = useAction();
  const go = () => run("draft", "block_draft", "", { app, ask }, (r) => {
    const d = r.draft as Drafted;
    if (d.kind === "missing") {
      setMissing({ missing: d.missing, why: d.why });
      return "No unit does this yet.";
    }
    setMissing(null);
    const u = units.find((x) => x.name === d.block.unit);
    if (!u) return "The draft names a unit this workspace does not have.";
    const b = d.block;
    onBlock(u.name, { form: { name: b.name, note: b.note, tags: b.tags.join(", "), params: { ...u.defaults, ...b.params }, model: null, candidates: b.candidates, judge: null },
      why: d.why, problem: d.problem });
    return `Drafted ${b.name}, a block of ${u.label}. It is open on the right; nothing is saved until you save it.`;
  });
  const askUnit = () => missing && run("unit", "unit_ask", "", { app, missing: missing.missing }, (r) =>
    `Made the engineering card "${r.title as string}". Approve it on the Board; once the unit is built, make a block of it here.`);
  return (
    <section className="st-describe" aria-label="Describe the block you need">
      <label><span><Glyph kind="spark" size={14} /> Describe the block you need</span>
        <textarea rows={2} value={ask} maxLength={600} placeholder="pictures in warm golden light, the best of three" onChange={(e) => setAsk(e.target.value)} />
      </label>
      <div className="row">
        <button type="button" className="qbtn" disabled={!!busy || ask.trim().length < 10} onClick={go}>{busy === "draft" ? "Drafting…" : "Draft it"}</button>
        <span className="os" style={{ flex: "1 1 120px" }}>One Claude call, inside the monthly cap. You save it.</span>
      </div>
      <div role="status">{note && <p className={`pl-note ${note.ok ? "ok" : "bad"}`}>{note.text}</p>}</div>
      {missing && (
        <div className="pl-run" aria-label="The unit that is missing">
          <p style={{ fontSize: 13 }}><b>No unit does this yet.</b> {missing.why}</p>
          <dl className="pl-dl">
            <dt>Unit</dt><dd>{missing.missing.label} <span className="mono">({missing.missing.name})</span></dd>
            <dt>Does</dt><dd>{missing.missing.what}</dd>
            <dt>Reads</dt><dd>{missing.missing.reads.map((r) => DATA_WORDS[r] ?? r).join(", ") || "nothing"}</dd>
            <dt>Makes</dt><dd>{DATA_WORDS[missing.missing.makes] ?? missing.missing.makes}</dd>
            <dt>Who</dt><dd>{missing.missing.capability}</dd>
            {missing.missing.settings.length > 0 && <><dt>Settings</dt><dd>{missing.missing.settings.join("; ")}</dd></>}
          </dl>
          <button type="button" className="qbtn" disabled={!!busy} onClick={askUnit}>{busy === "unit" ? "Making the card…" : "Ask for this unit"}</button>
          <span className="os">A unit is code: it becomes an engineering card that waits for your yes.</span>
        </div>
      )}
    </section>
  );
}
