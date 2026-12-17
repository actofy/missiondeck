"use client";

import type { Field } from "@/lib/pipeline";
import type { ModelPick, ProviderChoice } from "@/lib/types";

// Who answers a step, and which of its models: the first provider is the unit's default, so choosing it again clears the choice.
export function ModelPicker({ label, choices, value, onChange }: { label: string; choices: ProviderChoice[]; value: ModelPick | null | undefined;
  onChange: (v: ModelPick | null) => void }) {
  const provider = value?.provider ?? choices[0]?.provider ?? "";
  const models = choices.find((x) => x.provider === provider)?.models ?? [];
  return (
    <div className="two">
      <label>{label}
        <select value={provider} onChange={(e) => onChange(e.target.value === choices[0]?.provider ? null : { provider: e.target.value })}>
          {choices.map((x) => <option key={x.provider} value={x.provider}>{x.provider}{x.source ? ` (paid: ${x.source} quote)` : " (Claude limit)"}</option>)}
        </select>
      </label>
      <label>Model
        <select value={value?.model ?? models[0] ?? ""} onChange={(e) => onChange({ provider, model: e.target.value })}>
          {models.map((m) => <option key={m} value={m}>{m.replace(/^openai:/, "")}</option>)}
        </select>
      </label>
    </div>
  );
}

// One of a unit's settings as a form control, from its JSON schema. `note` is shown after the label ("changed here", "the block's").
export function ParamInput({ f, value, onChange, note }: { f: Field; value: unknown; onChange: (v: unknown) => void; note?: string | null }) {
  const label = <>{f.label}{note && <span className="os"> · {note}</span>}</>;
  if (f.kind === "bool") return <label className="check"><input type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} />{label}</label>;
  if (f.kind === "choice") return <label>{label}<select value={String(value)} onChange={(e) => onChange(e.target.value)}>{f.options?.map((o) => <option key={o} value={o}>{o}</option>)}</select></label>;
  if (f.kind === "int" || f.kind === "number") {
    return <label>{label}<input type="number" value={typeof value === "number" ? value : ""} min={f.min} max={f.max} step={f.kind === "int" ? 1 : 0.1}
      onChange={(e) => onChange(e.target.value === "" ? f.dflt : Number(e.target.value))} /></label>;
  }
  return f.long ? <label>{label}<textarea rows={3} value={String(value ?? "")} maxLength={f.max} onChange={(e) => onChange(e.target.value)} /></label>
    : <label>{label}<input type="text" value={String(value ?? "")} maxLength={f.max} onChange={(e) => onChange(e.target.value)} /></label>;
}

// Who does a unit's work, in the words a step's picker uses.
export const doerWord = (capability: string) =>
  capability === "text" ? "writes" : capability === "image" ? "draws" : capability === "speech" ? "speaks" : "looks";
