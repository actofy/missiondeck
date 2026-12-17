"use client";

import { useState } from "react";
import { useAction } from "@/lib/act-client";
import type { Editing, EditingRule } from "@/lib/types";
import { label } from "@/lib/words";
import { FIELD, StatusLine, type Note } from "../engine/parts";

function Switch({ on, name, disabled, onToggle }: { on: boolean; name: string; disabled: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={name}
      disabled={disabled}
      onClick={onToggle}
      className={`relative h-6 w-11 shrink-0 rounded-full border transition-colors disabled:opacity-60 ${on ? "border-green bg-green/30" : "border-ctrl-line bg-track"}`}
    >
      <span aria-hidden="true" className={`absolute top-0.5 rounded-full bg-ink transition-[left] ${on ? "left-[22px]" : "left-0.5"}`} style={{ width: 18, height: 18 }} />
    </button>
  );
}

export default function EditingRules({ rules, app }: { rules: Editing["rules"]; app: string }) {
  const { busy, note, run } = useAction();
  const [last, setLast] = useState(""); // the rule whose action `note` is about
  const [bad, setBad] = useState<{ id: string; note: Note } | null>(null); // a wording refused before it was sent
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const sorted = [...rules].sort((a, b) => b.n - a.n);

  const send = async (r: EditingRule, payload: { active: boolean } | { text: string }, done: string) => {
    setLast(r.id);
    setBad(null);
    if ((await run(r.id, "editing_rule", r.id, { app, ...payload }, () => done)) && "text" in payload) setEditing(null);
  };

  if (sorted.length === 0) return <p className="rounded-xl border border-card-line bg-panel p-4 text-muted">No rules yet. Comment on a reel at the exact second and it becomes the first one.</p>;

  return (
    <ol className="cards m-0 list-none gap-2.5 p-0 [--card-min:26rem]">
      {sorted.map((r) => {
        const src = r.source;
        const open = editing === r.id;
        return (
          <li key={r.id} className={`flex flex-col gap-2 rounded-xl border bg-panel p-3 ${r.active ? "border-card-line" : "border-dashed border-ctrl-line opacity-80"}`}>
            <div className="flex items-start gap-3">
              <span className="figure w-10 shrink-0 pt-0.5 text-[18px] text-muted">
                <span className="sr-only">Rule </span>
                {r.n}
              </span>
              <div className="flex min-w-0 flex-1 flex-col gap-1.5">
                <p className="text-[15px] leading-snug">{r.text}</p>
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="pill">Applies to {r.applies_to === "pages" ? "pages" : "reels"}</span>
                  {r.check && <span className="pill">{label(r.check)}</span>}
                  {!r.active && <span className="pill border-amber text-amber">Off</span>}
                </div>
                {src && (src.comment || src.at_s !== null) && (
                  <p className="text-[12px] text-muted">
                    From your comment{src.at_s !== null && src.at_s !== undefined ? ` at ${Number(src.at_s.toFixed(1))} s` : ""}
                    {src.comment ? `: “${src.comment}”` : ""}
                  </p>
                )}
              </div>
              <div className="flex shrink-0 flex-col items-end gap-2">
                <Switch on={r.active} name={`Rule ${r.n} is ${r.active ? "on" : "off"}`} disabled={busy !== null} onToggle={() => void send(r, { active: !r.active }, r.active ? "Switched off." : "Switched on.")} />
                <button
                  type="button"
                  className="btn !min-h-9 bg-bg text-[12px]"
                  disabled={busy !== null}
                  aria-expanded={open}
                  onClick={() => {
                    setEditing(open ? null : r.id);
                    setDraft(r.text);
                  }}
                >
                  {open ? "Cancel" : "Reword"}
                  <span className="sr-only"> rule {r.n}</span>
                </button>
              </div>
            </div>
            {open && (
              <form
                className="flex flex-wrap items-end gap-2 border-t border-line pt-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (draft.trim().length < 3 || draft.trim().length > 300) return setBad({ id: r.id, note: { ok: false, text: "Write the rule in 3 to 300 characters." } });
                  void send(r, { text: draft }, "Reworded.");
                }}
              >
                <label className="flex min-w-[220px] flex-1 flex-col gap-1">
                  <span className="tag">New wording for rule {r.n}</span>
                  <input type="text" value={draft} maxLength={300} onChange={(e) => setDraft(e.target.value)} className={FIELD} />
                </label>
                <button type="submit" className="btn bg-card" disabled={busy !== null}>
                  {busy === r.id ? "Saving…" : "Save"}
                </button>
              </form>
            )}
            <StatusLine note={bad?.id === r.id ? bad.note : last === r.id ? note : null} />
          </li>
        );
      })}
    </ol>
  );
}
