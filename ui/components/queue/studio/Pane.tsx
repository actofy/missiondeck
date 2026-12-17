"use client";

import type { CSSProperties, ReactNode } from "react";
import { Glyph } from "./theme";

export type PaneTab<T extends string> = { id: T; label: string; count?: number };

// The studio's right-hand pane: what is chosen (a step, a block, or the flow itself), its tabs, and one row of actions that stays in view.
export default function Pane<T extends string>({ label, hue, kind, eyebrow, title, sub, tools, alerts, tabs, tab, onTab, foot, children }: {
  label: string;
  hue: string;
  kind: string; // the picture beside the title
  eyebrow: string;
  title: string;
  sub?: ReactNode;
  tools?: ReactNode;
  alerts?: ReactNode; // what is wrong with it, under the title on every tab
  tabs?: PaneTab<T>[];
  tab?: T;
  onTab?: (t: T) => void;
  foot?: ReactNode;
  children: ReactNode;
}) {
  return (
    <aside className="st-side nokey" aria-label={label} style={{ "--hue": hue } as CSSProperties}>
      <header className="st-side-h">
        <span className="st-ico"><Glyph kind={kind} size={18} /></span>
        <div className="st-side-id">
          <span className="st-eyebrow">{eyebrow}</span>
          <h3 title={title}>{title}</h3>
          {sub && <span className="os">{sub}</span>}
        </div>
        {tools && <div className="st-side-tools">{tools}</div>}
        {alerts && <div className="st-side-alerts">{alerts}</div>}
      </header>
      {tabs && tabs.length > 1 && (
        <div className="tabs" role="tablist" aria-label={`${label}: its parts`}>
          {tabs.map((t) => (
            <button key={t.id} type="button" role="tab" className="tab" aria-selected={tab === t.id} onClick={() => onTab?.(t.id)}>
              {t.label}{t.count !== undefined && <span className="st-count">{t.count}</span>}
            </button>
          ))}
        </div>
      )}
      <div className="st-side-body">{children}</div>
      {foot && <footer className="st-side-f">{foot}</footer>}
    </aside>
  );
}

// A small square button that is only a picture: its name is its label.
export function IconButton({ kind, label, onClick, disabled, pressed }: { kind: string; label: string; onClick: () => void; disabled?: boolean; pressed?: boolean }) {
  return (
    <button type="button" className="st-icon" onClick={onClick} disabled={disabled} aria-label={label} title={label} aria-pressed={pressed}>
      <Glyph kind={kind} size={15} />
    </button>
  );
}
