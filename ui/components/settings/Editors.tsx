"use client";

import { useState } from "react";
import { act, plainError } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { NO_ID } from "@/lib/act";
import { when } from "@/lib/format";
import type { Settings } from "@/lib/types";
import { label } from "@/lib/words";
import { QueueLink } from "../engine/parts";
import { Tag } from "../market/bits";

type Note = { ok: boolean; text: string } | null;

function changed(at: string | null | undefined, zone: string) {
  return at ? `Changed ${when(at, zone)}.` : "Still the file's value.";
}

export default function Editors({ s, zone }: { s: Settings; zone: string }) {
  const ed = s.editable;
  const { refresh } = useEngine();
  const [note, setNote] = useState<Note>(null);
  const [busy, setBusy] = useState(false);
  if (!ed) return null;
  const app = s.app;

  const send = async (group: string, payload: object, done: string) => {
    setBusy(true);
    setNote(null);
    const r = await act("prefs_set", group, { app, ...payload });
    setNote(r.ok ? { ok: true, text: done } : { ok: false, text: plainError(r) });
    setBusy(false);
    await refresh();
  };

  const limits = ed.limits.values;
  const saveLimit = (key: string, raw: string) => {
    const n = Number(raw);
    if (!Number.isInteger(n)) return;
    void send("limits", { values: { [key]: n } }, "Saved. The file was not changed.");
  };

  return (
    <div className="cards [--card-min:26rem]">
      {note && <p role="status" className={`col-span-full rounded-xl border p-4 ${note.ok ? "border-green" : "border-amber"}`}>{note.text}</p>}

      <section className="flex flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
        <Tag>limits</Tag>
        <p className="text-[12px] text-muted">{changed(ed.limits.changed_at, zone)} Caps and models stay in the file.</p>
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {Object.entries(limits).map(([k, v]) => (
            <li key={k} className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor={`lim-${k}`} className="text-[13px]">{label(k)}</label>
              <input id={`lim-${k}`} className="w-24 rounded-md border border-ctrl-line bg-bg px-2 py-1 text-right" defaultValue={v} inputMode="numeric"
                onBlur={(e) => { if (e.target.value !== String(v)) saveLimit(k, e.target.value); }} disabled={busy} />
            </li>
          ))}
        </ul>
        <button type="button" className="btn w-fit bg-bg" disabled={busy} onClick={() => void send("limits", { reset: true }, "Back to the file.")}>Back to the file</button>
      </section>

      <section className="flex flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
        <Tag>lanes</Tag>
        <p className="text-[12px] text-muted">{changed(ed.lanes.changed_at, zone)}</p>
        <ul className="m-0 flex list-none flex-wrap gap-2 p-0">
          {ed.lanes.known.map((name) => {
            const on = ed.lanes.values.includes(name);
            return (
              <li key={name}>
                <button type="button" className={`pill ${on ? "border-green text-green" : "text-muted"}`} disabled={busy}
                  onClick={() => void send("lanes", { values: on ? ed.lanes.values.filter((n) => n !== name) : [...ed.lanes.values, name] }, on ? `${label(name)} is off.` : `${label(name)} is on.`)}>
                  {label(name)} · {on ? "on" : "off"}
                </button>
              </li>
            );
          })}
        </ul>
      </section>

      <section className="flex flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
        <Tag>posting routes</Tag>
        <p className="text-[12px] text-muted">{changed(ed.routes.changed_at, zone)} Postiz sends it, or this Mac does.</p>
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {Object.entries(s.channels ?? {}).map(([ch, c]) => (
            <li key={ch} className="flex flex-wrap items-center justify-between gap-2">
              <span>{label(ch)}</span>
              <button type="button" className="btn bg-bg" disabled={busy}
                onClick={() => void send("routes", { values: { [ch]: c.route === "local" ? "postiz" : "local" } }, `${label(ch)} now goes ${c.route === "local" ? "through Postiz" : "from this Mac"}.`)}>
                {label(c.route)}
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section className="flex flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
        <Tag>formats</Tag>
        <p className="text-[12px] text-muted">{changed(ed.formats.changed_at, zone)} On means a new reel card may use it.</p>
        <ul className="m-0 flex list-none flex-wrap gap-2 p-0">
          {Object.keys(ed.formats.ranges).map((name) => {
            const on = ed.formats.default.includes(name);
            const range = ed.formats.ranges[name];
            return (
              <li key={name}>
                <button type="button" className={`pill ${on ? "border-green text-green" : "text-muted"}`} disabled={busy}
                  onClick={() => void send("formats", { values: { default: on ? ed.formats.default.filter((n) => n !== name) : [...ed.formats.default, name] } }, on ? `${label(name)} is off.` : `${label(name)} is on.`)}>
                  {label(name)} · {range.min_s}–{range.max_s}s · {on ? "on" : "off"}
                </button>
              </li>
            );
          })}
        </ul>
      </section>

      <section className="flex flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
        <Tag>scoring</Tag>
        <p className="text-[12px] text-muted">{changed(ed.scoring.changed_at, zone)}</p>
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {Object.entries(ed.scoring.values).map(([k, v]) => (
            <li key={k} className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor={`sc-${k}`} className="text-[13px]">{label(k)}</label>
              <input id={`sc-${k}`} className="w-24 rounded-md border border-ctrl-line bg-bg px-2 py-1 text-right" defaultValue={v} inputMode="decimal"
                onBlur={(e) => {
                  const n = Number(e.target.value);
                  if (Number.isFinite(n) && n !== v) void send("scoring", { values: { [k]: n } }, "Saved. The file was not changed.");
                }} disabled={busy} />
            </li>
          ))}
        </ul>
      </section>

      <section id="settings-search-engines" className="flex scroll-mt-20 flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
        <Tag>search engines</Tag>
        <p className="text-[12px] text-muted">Gemini and ChatGPT stay off until the key is saved and you switch them on. ChatGPT also uses the OpenAI budget above.</p>
        {(["gemini", "chatgpt"] as const).map((name) => {
          const on = ed.search_engines.values[name];
          const key = name === "gemini" ? ed.search_engines.gemini_key : ed.search_engines.chatgpt_key;
          return (
            <button key={name} type="button" className="btn w-fit bg-bg" disabled={busy || (!on && !key)}
              onClick={() => void send("search_engines", { values: { [name]: !on } }, on ? `${label(name)} is off.` : `${label(name)} is on.`)}>
              {label(name)} · {on ? "on" : key ? "off" : "needs a key"}
            </button>
          );
        })}
      </section>

      <section className="flex flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
        <Tag>paid market pull</Tag>
        <p className="text-[13px] text-muted">Makes a priced card for Instagram, TikTok and the ad library. Nothing is bought until you say yes in the Queue.</p>
        <button type="button" className="btn w-fit bg-bg" disabled={busy} onClick={async () => {
          setBusy(true);
          const r = await act("market_pull", NO_ID, { app });
          setNote(r.ok ? { ok: true, text: "The card is waiting in the Queue." } : { ok: false, text: plainError(r) });
          setBusy(false);
          await refresh();
        }}>Make the priced card</button>
        {note?.ok && <QueueLink>Open the Queue.</QueueLink>}
      </section>

      <section className="flex flex-col gap-2 rounded-xl border border-card-line bg-panel p-4">
        <Tag>change log</Tag>
        {ed.changes.length === 0 ? <p className="text-muted">No changes yet.</p> : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {ed.changes.map((c, i) => (
              <li key={`${c.at}${i}`} className="text-[13px]">
                <span className="text-muted">{when(c.at, zone)}</span> · {label(c.group)} · {c.from} → {c.to}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
