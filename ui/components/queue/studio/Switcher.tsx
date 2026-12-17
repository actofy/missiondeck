"use client";

import { useEffect, useRef, useState } from "react";
import type { Recipe, UnitCatalog } from "@/lib/types";
import { Glyph } from "./theme";

// Before the template in progress is replaced: asks only when it has changes that are not saved. Opening another one is a change like any
// other, so undo in the editor brings this one back; the question says so.
export function leaveOk(name: string, unsaved: boolean) {
  return !unsaved || window.confirm(`"${name}" has changes that are not saved. Open another one anyway? Undo in the editor brings it back.`);
}

type Props = {
  cat: UnitCatalog;
  editing: string | null; // the saved template that is open, if any
  name: string; // what the one in progress is called, untitled included
  state: string; // "v3 · saved", "not saved", …
  unsaved: boolean;
  onOpen: (r: Recipe) => void;
  onBlank: (kind: "reel" | "part") => void;
  onPreset: (key: string) => void;
};

// The switcher beside the template's name: always says which template is open, and moves to another without going back to the list. Your
// templates and parts first, the open one marked; then the ways to start a new one.
export default function Switcher({ cat, editing, name, state, unsaved, onOpen, onBlank, onPreset }: Props) {
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    menu.current?.querySelector<HTMLElement>("[aria-current=true], button")?.focus();
    const away = (e: PointerEvent) => { if (!wrap.current?.contains(e.target as Node)) setOpen(false); };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); setOpen(false); button.current?.focus(); return; }
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      const items = [...(menu.current?.querySelectorAll<HTMLElement>("button") ?? [])];
      if (!items.length) return;
      e.preventDefault();
      const at = items.indexOf(document.activeElement as HTMLElement);
      items[(at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
    };
    window.addEventListener("pointerdown", away);
    window.addEventListener("keydown", key);
    return () => { window.removeEventListener("pointerdown", away); window.removeEventListener("keydown", key); };
  }, [open]);

  const pick = (go: () => void, same = false) => {
    setOpen(false);
    button.current?.focus();
    if (same || !leaveOk(name, unsaved)) return;
    go();
  };
  const mine = cat.recipes.filter((r) => !r.archived).sort((a, b) => (a.kind === b.kind ? a.name.localeCompare(b.name) : a.kind === "reel" ? -1 : 1));
  const row = (r: Recipe) => {
    const here = r.id === editing;
    return (
      <button key={r.id} type="button" role="menuitem" className="sw-item" aria-current={here} onClick={() => pick(() => onOpen(r), here)}>
        <span className="sw-tick">{here && <Glyph kind="check" size={13} />}</span>
        <span className="sw-name">{r.name}</span>
        {r.kind === "part" && <span className="qtag">Part</span>}
        <span className="sw-meta">{here ? state : `v${r.version}`}</span>
      </button>
    );
  };

  return (
    <div className="sw" ref={wrap}>
      <button ref={button} type="button" className="st-icon sw-open" aria-haspopup="menu" aria-expanded={open} aria-label={`Open another template (${name} is open)`}
        title="Open another template" onClick={() => setOpen(!open)}>
        <Glyph kind="down" size={15} />
      </button>
      {open && (
        <div ref={menu} className="sw-menu" role="menu" aria-label="Templates">
          {!editing && (
            <>
              <p className="lab">In progress</p>
              <button type="button" role="menuitem" className="sw-item" aria-current onClick={() => pick(() => undefined, true)}>
                <span className="sw-tick"><Glyph kind="check" size={13} /></span>
                <span className="sw-name">{name}</span>
                <span className="sw-meta">{state}</span>
              </button>
            </>
          )}
          {mine.length > 0 && <p className="lab">Your templates</p>}
          {mine.map(row)}
          <p className="lab">Start a new one</p>
          <button type="button" role="menuitem" className="sw-item" onClick={() => pick(() => onBlank("reel"))}>
            <span className="sw-tick"><Glyph kind="plus" size={13} /></span><span className="sw-name">Empty template</span>
          </button>
          <button type="button" role="menuitem" className="sw-item" onClick={() => pick(() => onBlank("part"))}>
            <span className="sw-tick"><Glyph kind="plus" size={13} /></span><span className="sw-name">Empty part</span>
          </button>
          {Object.entries(cat.presets).map(([k, p]) => (
            <button key={k} type="button" role="menuitem" className="sw-item" title={p.note} onClick={() => pick(() => onPreset(k))}>
              <span className="sw-tick" /><span className="sw-name">{p.name}</span>
              <span className="sw-meta">{p.kind === "part" ? "part · preset" : "preset"}</span>
            </button>
          ))}
          <a className="sw-all" href="#templates">All templates and blocks</a>
        </div>
      )}
    </div>
  );
}
