"use client";

import Link from "next/link";

import { useState } from "react";
import { act, plainError } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { when, usd } from "@/lib/format";
import { DAY_NAMES, differsFromDefault, everyText, hourText, KIND_NAMES, sameEvery, toDraft, toEvery, type Draft } from "@/lib/schedules";
import type { ScheduleJob, Schedules } from "@/lib/types";
import { FIELD, type Note } from "../engine/parts";

const SEL = FIELD;

export default function ScheduleRow({ job, app, timer, zone }: { job: ScheduleJob; app: string | undefined; timer: Schedules["timer"]; zone: string }) {
  const [draft, setDraft] = useState<Draft>(() => toDraft(job.every));
  const sig = JSON.stringify(job.every);
  const [seen, setSeen] = useState(sig);
  if (seen !== sig) {
    // The engine's frequency changed (a save, a reset, another window): the editor follows it.
    setSeen(sig);
    setDraft(toDraft(job.every));
  }
  const { refresh } = useEngine();
  const [working, setBusy] = useState(false);
  const busy = working || !app; // nothing is sent until the app is known
  const [note, setNote] = useState<Note>(null);
  const next = toEvery(draft);
  const changed = !sameEvery(next, toEvery(toDraft(job.every)));
  const valid = next !== null;
  const set = (patch: Partial<Draft>) => setDraft((d) => ({ ...d, ...patch }));
  const id = `sch-${job.id.replace(/[^a-z0-9]/gi, "-")}`;

  const send = async (payload: object, done: string, after?: (j: ScheduleJob) => void) => {
    setBusy(true);
    setNote(null);
    const r = await act("schedule_set", job.id, { app, ...payload });
    if (r.ok) {
      const j = r.data.job as ScheduleJob | undefined;
      if (j?.every) after?.(j);
      setNote({ ok: true, text: j?.next_due && j.enabled ? `${done} Next run: ${when(j.next_due, zone)}${timer?.installed === false ? ", once the timer is installed" : ""}.` : done });
    } else setNote({ ok: false, text: plainError(r) });
    setBusy(false);
    await refresh();
  };

  const nextText = !job.enabled ? "Off" : timer?.installed === false ? "Not until the timer is installed" : job.next_due ? when(job.next_due, zone) : "Not scheduled yet";
  const hourSelect = (
    <label className="flex flex-col gap-1">
      <span className="tag">at, {zone}</span>
      <select className={SEL} value={draft.hour} onChange={(e) => set({ hour: e.target.value })}>
        {Array.from({ length: 24 }, (_, h) => (
          <option key={h} value={String(h)}>{hourText(h)}</option>
        ))}
      </select>
    </label>
  );

  return (
    <li className={`flex flex-col gap-3 rounded-xl border bg-panel p-4 ${job.enabled ? "border-card-line" : "border-dashed border-ctrl-line"}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <h4 id={id} className="font-display text-[17px] font-semibold leading-snug">{job.title}</h4>
          {job.uses_model && <Link className="text-sm" href={`/prompts?schedule=${encodeURIComponent(job.id)}`}>Inspect automation prompts →</Link>}
          {job.what && <p className="text-[13px] text-muted">{job.what}</p>}
          <ul aria-label="Model calls" className="m-0 mt-1 flex list-none flex-wrap gap-1.5 p-0">
            {job.calls.length === 0 ? <li className="pill text-muted">No model</li> : job.calls.map((c) => <li key={c.role} className="pill">{c.role} · {c.model}</li>)}
          </ul>
          <p className="text-[12px] text-muted">
            A run usually costs {job.est_usd !== null && job.est_usd !== undefined ? (job.est_usd === 0 ? "nothing" : usd(job.est_usd)) : "an unknown amount"}
            {job.est_note ? `: ${job.est_note}` : ""}.
          </p>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={job.enabled}
          aria-labelledby={id}
          disabled={busy}
          onClick={() => void send({ enabled: !job.enabled }, job.enabled ? "Switched off." : "Switched on.")}
          className={`flex min-h-11 items-center gap-2 rounded-lg border px-3 font-medium disabled:opacity-60 ${job.enabled ? "border-green text-green" : "border-ctrl-line text-muted"}`}
        >
          <span aria-hidden="true" className={`relative h-5 w-9 rounded-full border ${job.enabled ? "border-green bg-green/30" : "border-ctrl-line bg-track"}`}>
            <span className={`absolute top-0.5 h-3.5 w-3.5 rounded-full bg-ink ${job.enabled ? "left-[18px]" : "left-0.5"}`} />
          </span>
          {job.enabled ? "On" : "Off"}
        </button>
      </div>

      <form
        aria-label={`How often: ${job.title}`}
        className="flex flex-wrap items-end gap-2.5 border-t border-line pt-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (next && changed) void send({ every: next }, "Saved.");
        }}
      >
        <label className="flex flex-col gap-1">
          <span className="tag">how often</span>
          <select className={SEL} value={draft.kind} onChange={(e) => set({ kind: e.target.value })}>
            {Array.from(new Set([...job.choices, job.every.kind])).filter((k) => job.choices.includes(k) || k === job.every.kind).map((k) => (
              <option key={k} value={k}>{KIND_NAMES[k] ?? k}</option>
            ))}
          </select>
        </label>
        {draft.kind === "hours" && (
          <label className="flex flex-col gap-1">
            <span className="tag">every how many hours (1 to 168)</span>
            <input type="number" inputMode="numeric" min={1} max={168} step={1} value={draft.hours} onChange={(e) => set({ hours: e.target.value })} className={`${FIELD} w-28`} />
          </label>
        )}
        {draft.kind === "weekly" && (
          <label className="flex flex-col gap-1">
            <span className="tag">on</span>
            <select className={SEL} value={draft.day} onChange={(e) => set({ day: e.target.value })}>
              {Object.entries(DAY_NAMES).map(([k, n]) => (
                <option key={k} value={k}>{n}</option>
              ))}
            </select>
          </label>
        )}
        {draft.kind === "monthly" && (
          <label className="flex flex-col gap-1">
            <span className="tag">on day (1 to 28)</span>
            <input type="number" inputMode="numeric" min={1} max={28} step={1} value={draft.dom} onChange={(e) => set({ dom: e.target.value })} className={`${FIELD} w-24`} />
          </label>
        )}
        {draft.kind !== "hours" && hourSelect}
        <button type="submit" className="btn bg-card" disabled={busy || !changed || !valid}>
          {busy ? "Saving…" : "Save"}
        </button>
        {job.default && differsFromDefault(job) && (
          <button
            type="button"
            className="btn bg-bg"
            disabled={busy}
            onClick={() => void send({ reset: true }, "Back to the default.", (j) => setDraft(toDraft(j.every)))}
          >
            Back to the default
            <span className="sr-only">: {job.default.enabled ? "" : "off, "}{everyText(job.default.every)}</span>
          </button>
        )}
        {!valid && <p className="basis-full text-[12px] text-amber">Check the numbers: hours go from 1 to 168 and the day of the month from 1 to 28.</p>}
      </form>

      <dl className="m-0 grid grid-cols-[repeat(auto-fit,minmax(min(100%,11rem),1fr))] gap-2">
        {[
          ["now", `${job.enabled ? "" : "Off, was "}${everyText(job.every)}`],
          ["last run", job.last_run ? `${when(job.last_run, zone)}${job.last_result ? `: ${job.last_result}` : ""}` : "Has not run yet"],
          ["next due", nextText],
          ["set by", job.changed_at ? `You, ${when(job.changed_at, zone)}` : "The default in config.yaml"],
        ].map(([k, v]) => (
          <div key={k} className="flex min-w-0 flex-col gap-0.5 rounded-lg border border-card-line bg-bg px-3 py-2">
            <dt className="tag">{k}</dt>
            <dd className="m-0 text-[13px]">{v}</dd>
          </div>
        ))}
      </dl>
      <div role="status" className="text-sm">{note && <p className={`rounded-lg border bg-bg p-2.5 ${note.ok ? "border-green" : "border-amber"}`}>{note.text}</p>}</div>
    </li>
  );
}
