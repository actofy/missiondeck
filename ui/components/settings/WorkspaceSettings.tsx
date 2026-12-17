"use client";

import { useMemo, useState } from "react";
import { useAction } from "@/lib/act-client";
import { when } from "@/lib/format";
import {
  MAIN, blankLike, humanKey, keysOf, looksLikePath, mergeSection, namedKeys, parseSection, pathIndex, sectionBody, setAt,
  type Json, type JsonObj, type WsDoc, type WsList, type WsPath, type WsSection,
} from "@/lib/wsettings";
import { useRead } from "../queue/pipeline/useRead";

const INPUT = "w-full min-w-0 rounded-md border border-ctrl-line bg-bg px-2 py-1 text-sm";

// Every setting a workspace has, one tab per area, saved in the engine's database (cc/workspaces.py). Code reads them from there.
export default function WorkspaceSettings({ app: start }: { app: string | undefined }) {
  const list = useRead<WsList>("/api/engine/workspaces");
  const [picked, setPicked] = useState<string | null>(null);
  const [tab, setTab] = useState("basics");
  const all = list.data?.workspaces ?? [];
  const app = picked ?? (start && all.some((w) => w.app === start) ? start : all[0]?.app);
  const sections = list.data?.sections ?? [];
  const section = sections.find((s) => s.id === tab) ?? sections[0];
  const ws = all.find((w) => w.app === app);

  if (list.error) return <p className="rounded-xl border border-amber bg-panel p-4">The engine did not send the workspace settings: {list.error}</p>;
  if (!list.data) return <p className="text-muted">Reading the workspace settings…</p>;
  if (!app || !section) return <p className="text-muted">There is no workspace yet.</p>;
  const unsaved = ws ? Object.values(ws.parts).filter((p) => p.source === "file").length : 0;

  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        {all.length > 1 && (
          <label className="flex items-center gap-2 text-sm">Workspace
            <select className="rounded-md border border-ctrl-line bg-bg px-2 py-1" value={app} onChange={(e) => setPicked(e.target.value)}>
              {all.map((w) => <option key={w.app} value={w.app}>{w.name}</option>)}
            </select>
          </label>
        )}
        <ImportFiles key={app} app={app} count={unsaved} onDone={list.reload} />
      </div>
      <nav aria-label="Workspace settings" className="flex flex-wrap gap-2" role="tablist">
        {sections.map((s) => {
          const there = ws?.parts[s.part];
          return (
            <button key={s.id} type="button" role="tab" aria-selected={s.id === section.id} onClick={() => setTab(s.id)}
              className={`pill ${s.id === section.id ? "border-ink text-ink" : there ? "text-muted" : "text-muted opacity-60"}`}>{s.label}</button>
          );
        })}
      </nav>
      <SectionPanel key={`${app}/${section.id}/${ws?.parts[section.part]?.version ?? "none"}`} app={app} section={section} sections={sections} onSaved={list.reload} />
    </div>
  );
}

function ImportFiles({ app, count, onDone }: { app: string; count: number; onDone: () => void }) {
  const { busy, note, run } = useAction();
  if (count === 0 && !note) return null;
  return (
    <span className="flex flex-wrap items-center gap-2 text-sm">
      {count > 0 && <span className="text-muted">{count} of this workspace&apos;s documents are still only files.</span>}
      {count > 0 && <button type="button" className="btn bg-bg" disabled={busy !== null}
        onClick={() => void run("import", "workspace_import", "", { app }, (d) => { onDone(); return `${(d.imported as unknown[]).length} copied into the database.`; })}>
        Copy them into the database
      </button>}
      {note && <span role="status" className={note.ok ? "text-green" : "text-red"}>{note.text}</span>}
    </span>
  );
}

function SectionPanel({ app, section, sections, onSaved }: { app: string; section: WsSection; sections: WsSection[]; onSaved: () => void }) {
  const doc = useRead<WsDoc>(`/api/engine/workspaces/${encodeURIComponent(app)}/${section.part}`);
  const named = useMemo(() => namedKeys(sections), [sections]);
  if (doc.error === "This workspace has no such settings" || doc.error === "Not found.") return <Missing app={app} section={section} onDone={() => { doc.reload(); onSaved(); }} />;
  if (doc.error) return <p className="rounded-xl border border-amber bg-panel p-4">These settings could not be read: {doc.error}</p>;
  if (!doc.data) return <p className="text-muted">Reading…</p>;
  return <Editor key={`${doc.data.version}`} doc={doc.data} section={section} named={named} onSaved={() => { doc.reload(); onSaved(); }} />;
}

function Missing({ app, section, onDone }: { app: string; section: WsSection; onDone: () => void }) {
  const { busy, note, run } = useAction();
  return (
    <div className="flex flex-col gap-3 rounded-xl border border-card-line bg-panel p-4">
      <h3 className="font-semibold">{section.label}</h3>
      <p className="text-muted">{section.hint}</p>
      <p>This workspace has no {section.label.toLowerCase()} settings yet, so the engine skips what needs them.</p>
      <button type="button" className="btn w-fit bg-bg" disabled={busy !== null}
        onClick={() => void run("start", "workspace_save", `${app}/${section.part}`, { body: {}, note: "started", base: 0 }, () => { onDone(); return "Started."; })}>
        Start with empty settings
      </button>
      {note && <p role="status" className={note.ok ? "text-green" : "text-red"}>{note.text}</p>}
    </div>
  );
}

function Editor({ doc, section, named, onSaved }: { doc: WsDoc; section: WsSection; named: Set<string>; onSaved: () => void }) {
  const first = useMemo(() => sectionBody(section, doc.body, named), [section, doc.body, named]);
  const [draft, setDraft] = useState<JsonObj>(first);
  const [asJson, setAsJson] = useState(false);
  const [text, setText] = useState(() => JSON.stringify(first, null, 2));
  const [why, setWhy] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const { busy, note, run } = useAction();
  const paths = useMemo(() => pathIndex(doc.paths), [doc.paths]);
  const dirty = JSON.stringify(draft) !== JSON.stringify(first) || (asJson && text !== JSON.stringify(first, null, 2));
  const keys = keysOf(section, doc.body, named);
  const missingHere = doc.paths.filter((p) => !p.exists && (keys === null || keys.includes(p.at.split(".")[0])));

  const current = (): JsonObj | null => {
    if (!asJson) return draft;
    const parsed = parseSection(text);
    if (typeof parsed === "string") { setProblem(parsed); return null; }
    return parsed;
  };
  const save = () => {
    setProblem(null);
    const edited = current();
    if (!edited) return;
    let body: JsonObj;
    try { body = mergeSection(section, doc.body, edited, named); } catch (e) { setProblem((e as Error).message); return; }
    void run("save", "workspace_save", `${doc.app}/${doc.part}`, { body, note: why, base: doc.version }, (d) => {
      onSaved();
      return `Saved as version ${(d.doc as WsDoc).version}. The engine uses it from its next read.`;
    });
  };
  const toJson = (on: boolean) => {
    setProblem(null);
    if (on) { setText(JSON.stringify(draft, null, 2)); setAsJson(true); return; }
    const parsed = parseSection(text);
    if (typeof parsed === "string") { setProblem(parsed); return; }
    setDraft(parsed);
    setAsJson(false);
  };

  return (
    <div className="flex flex-col gap-4 rounded-xl border border-card-line bg-panel p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div><h3 className="font-semibold">{section.label}</h3><p className="text-sm text-muted">{section.hint}</p></div>
        <p className="text-sm text-muted">
          {doc.source === "file" ? `From the file apps/${doc.app}${doc.part === MAIN ? "" : "." + doc.part}.yaml. Saving keeps it in the database.` : `Version ${doc.version}, saved ${doc.saved_at ? when(doc.saved_at, "UTC") : ""}${doc.note ? ` (${doc.note})` : ""}.`}
        </p>
      </div>
      {missingHere.length > 0 && (
        <div className="rounded-lg border border-amber bg-bg p-3 text-sm">
          <p className="font-medium">This engine cannot see {missingHere.length === 1 ? "one folder or file" : `${missingHere.length} folders or files`} named here:</p>
          <ul className="m-0 list-disc pl-5">{missingHere.map((p) => <li key={p.at}><code>{p.path}</code> <span className="text-muted">({humanKey(p.at)})</span></li>)}</ul>
          <p className="text-muted">What reads them fails until the path is right, or the drive is connected. In the container sandbox, a host folder must also be mounted.</p>
        </div>
      )}
      <label className="flex w-fit items-center gap-2 text-sm"><input type="checkbox" checked={asJson} onChange={(e) => toJson(e.target.checked)} /> Edit as JSON (to add or rename settings)</label>
      {asJson ? (
        <textarea aria-label={`${section.label} as JSON`} className={`${INPUT} min-h-[320px] font-mono text-[13px]`} value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
      ) : Object.keys(draft).length === 0 ? (
        <p className="text-muted">Nothing is set here. Use “Edit as JSON” to add settings.</p>
      ) : (
        <div className="flex flex-col gap-3">
          {Object.entries(draft).map(([k, v]) => (
            <Field key={k} name={k} value={v} at={k} paths={paths} onChange={(next) => setDraft(setAt(draft, [k], next) as JsonObj)} />
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <input aria-label="What changed (optional)" className={`${INPUT} max-w-sm`} placeholder="What changed (optional)" maxLength={200} value={why} onChange={(e) => setWhy(e.target.value)} />
        <button type="button" className="btn bg-bg" disabled={busy !== null || !dirty} onClick={save}>{busy === "save" ? "Saving…" : "Save"}</button>
        {dirty && <button type="button" className="btn bg-bg" disabled={busy !== null} onClick={() => { setDraft(first); setText(JSON.stringify(first, null, 2)); setProblem(null); }}>Undo changes</button>}
      </div>
      {problem && <p role="alert" className="text-red">{problem}</p>}
      {note && <p role="status" className={note.ok ? "text-green" : "text-red"}>{note.text}</p>}
      <History doc={doc} onDone={onSaved} />
    </div>
  );
}

function PathMark({ p }: { p: WsPath | undefined }) {
  if (!p) return null;
  return p.exists ? <span className="shrink-0 text-xs text-green">{p.kind === "folder" ? "folder found" : "file found"}</span>
    : <span className="shrink-0 text-xs text-red">not found</span>;
}

function Field({ name, value, at, paths, onChange, onRemove }: { name: string; value: Json; at: string; paths: Map<string, WsPath>;
  onChange: (v: Json) => void; onRemove?: () => void }) {
  const id = `ws-${at.replace(/[^a-zA-Z0-9]/g, "-")}`;
  const remove = onRemove && <button type="button" className="text-xs text-muted underline" onClick={onRemove}>remove</button>;
  if (value !== null && typeof value === "object") {
    const isList = Array.isArray(value);
    const entries: [string, Json][] = isList ? (value as Json[]).map((v, i) => [String(i), v]) : Object.entries(value);
    return (
      <fieldset className="flex flex-col gap-2 rounded-lg border border-line p-3">
        <legend className="px-1 text-sm font-medium">{humanKey(name)} {remove}</legend>
        {entries.length === 0 && <p className="text-sm text-muted">{isList ? "Empty list." : "Nothing set."}</p>}
        {entries.map(([k, v]) => (
          <Field key={k} name={isList ? `${humanKey(name)} ${Number(k) + 1}` : k} value={v} at={`${at}.${k}`} paths={paths}
            onChange={(next) => onChange(setAt(value, [isList ? Number(k) : k], next))}
            onRemove={isList ? () => onChange(setAt(value, [Number(k)], undefined)) : undefined} />
        ))}
        {isList && (
          <button type="button" className="w-fit text-sm underline" onClick={() => onChange([...(value as Json[]), entries.length ? blankLike(entries[0][1]) : ""])}>Add one</button>
        )}
      </fieldset>
    );
  }
  return (
    <div className="grid grid-cols-1 items-center gap-1 sm:grid-cols-[minmax(9rem,14rem)_1fr]">
      <label htmlFor={id} className="text-sm text-muted [overflow-wrap:anywhere]">{humanKey(name)} {remove}</label>
      <div className="flex min-w-0 items-center gap-2">
        {typeof value === "boolean" ? (
          <input id={id} type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
        ) : typeof value === "number" ? (
          <input id={id} className={INPUT} type="number" value={Number.isFinite(value) ? value : 0} onChange={(e) => onChange(e.target.value === "" ? 0 : Number(e.target.value))} />
        ) : (
          <input id={id} className={`${INPUT} ${typeof value === "string" && looksLikePath(value) ? "font-mono text-[13px]" : ""}`} value={value ?? ""} placeholder={value === null ? "not set" : undefined}
            onChange={(e) => onChange(e.target.value)} />
        )}
        {typeof value === "string" && looksLikePath(value) && <PathMark p={paths.get(at)} />}
      </div>
    </div>
  );
}

function History({ doc, onDone }: { doc: WsDoc; onDone: () => void }) {
  const { busy, note, run } = useAction();
  if (doc.history.length < 2) return null;
  return (
    <details className="text-sm">
      <summary>Earlier versions ({doc.history.length - 1})</summary>
      <ul className="m-0 mt-2 flex list-none flex-col gap-1 p-0">
        {doc.history.slice(1).map((h) => (
          <li key={h.version} className="flex flex-wrap items-center gap-3">
            <span>Version {h.version}, {when(h.saved_at, "UTC")}{h.note ? ` (${h.note})` : ""}</span>
            <button type="button" className="underline" disabled={busy !== null}
              onClick={() => void run(`v${h.version}`, "workspace_revert", `${doc.app}/${doc.part}`, { version: h.version }, () => { onDone(); return `Version ${h.version} is back, as a new version.`; })}>
              Bring this back
            </button>
          </li>
        ))}
      </ul>
      {note && <p role="status" className={note.ok ? "text-green" : "text-red"}>{note.text}</p>}
    </details>
  );
}
