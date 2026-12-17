"use client";

import type { RunSettings } from "@/lib/types";
import { stepShort } from "@/lib/words";

export type Shape = {
  askable: string[];
  roles: { role: string; default: string }[];
  model_choices: string[];
  locked?: boolean;
  locked_why?: string | null;
};

// The five controls, the same on a template and on one waiting card, in the design's model rows and toggles. `id` keeps the labels unique on a page.
export default function RunControls({ id, value, shape, onChange, disabled, title = "How it runs" }: { id: string; value: RunSettings; shape: Shape; onChange: (v: RunSettings) => void; disabled?: boolean; title?: string }) {
  const set = (p: Partial<RunSettings>) => onChange({ ...value, ...p });
  const locked = !!shape.locked;
  return (
    <section className="sect" aria-label={title}>
      <div className="sect-h"><h3>{title}</h3></div>
      <div className="togs">
        <label className="tog">
          <input type="checkbox" checked={locked || value.show_me_first} disabled={disabled || locked} onChange={(e) => set({ show_me_first: e.target.checked })} />
          <span>Show me the finished work before it posts</span>
        </label>
        {locked && <p className="lockn">■ Always on for now. {shape.locked_why}</p>}
        <fieldset style={{ border: 0, margin: 0, padding: 0, display: "grid", gap: 8 }} disabled={disabled}>
          <legend className="os" style={{ padding: 0, marginBottom: 6 }}>Stop and ask me before these steps</legend>
          {shape.askable.length === 0 ? (
            <p className="empty">This kind of card has no step to stop before.</p>
          ) : (
            shape.askable.map((s) => (
              <label key={s} className="tog">
                <input type="checkbox" checked={value.ask_before.includes(s)} onChange={(e) => set({ ask_before: e.target.checked ? [...value.ask_before, s] : value.ask_before.filter((x) => x !== s) })} />
                <span>{stepShort(s)} <span className="os" style={{ display: "inline" }}>({s})</span></span>
              </label>
            ))
          )}
        </fieldset>
      </div>
      <div className="lim" style={{ borderTop: "1px solid var(--line)" }}>
        <label htmlFor={`${id}-retries`}>Tries for a failed step (1 to 5)</label>
        <input id={`${id}-retries`} type="number" min={1} max={5} step={1} value={value.retries} disabled={disabled} onChange={(e) => set({ retries: Number(e.target.value) })} />
        <label htmlFor={`${id}-max`}>Claude, at most, per card (USD, 0 to 20)</label>
        <input id={`${id}-max`} type="number" min={0} max={20} step={0.25} value={value.claude_max_usd} disabled={disabled} onChange={(e) => set({ claude_max_usd: Number(e.target.value) })} />
      </div>
      {shape.roles.length > 0 && (
        <div style={{ borderTop: "1px solid var(--line)" }}>
          <p className="os" style={{ padding: "9px 12px 0" }}>Model for each role</p>
          {shape.roles.map((r) => (
            <div key={r.role} className="mrow">
              <label htmlFor={`${id}-m-${r.role}`}><b>{r.role}</b></label>
              <select
                id={`${id}-m-${r.role}`}
                disabled={disabled}
                value={value.models[r.role] ?? ""}
                onChange={(e) => {
                  const models = { ...value.models };
                  if (e.target.value) models[r.role] = e.target.value; else delete models[r.role];
                  set({ models });
                }}
              >
                <option value="">Default: {r.default}</option>
                {[...new Set([...shape.model_choices, ...(value.models[r.role] ? [value.models[r.role]] : [])])].filter((m) => m !== r.default).map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
              <span className="num muted">{value.models[r.role] ? "your pick" : "default"}</span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
