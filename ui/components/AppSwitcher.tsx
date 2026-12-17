"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { NO_ID } from "@/lib/act";
import { useAction } from "@/lib/act-client";
import { chooseApp, useEngine } from "@/lib/engine";
import type { AppAccount } from "@/lib/types";

export default function AppSwitcher({ app, apps }: { app: string | null; apps: AppAccount[] }) {
  const [open, setOpen] = useState(false);
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [kind, setKind] = useState<"store" | "outreach">("outreach");
  const { app: picked } = useEngine();
  const { busy, note, run } = useAction();
  const box = useRef<HTMLDivElement>(null);
  const router = useRouter();

  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  const pick = (row: AppAccount) => {
    chooseApp(row.app_id);
    setOpen(false);
    router.push(row.kind === "outreach" ? "/scout" : "/today");
  };

  const add = async () => {
    const id = slug.trim().toLowerCase();
    if (!(await run("add", "app_create", NO_ID, { name: name.trim(), slug: id, kind }, () => ""))) return;
    chooseApp(id);
    setAdding(false);
    setName("");
    setSlug("");
    setOpen(false);
    router.push(kind === "outreach" ? "/scout" : "/today");
  };

  const shown = apps.find((a) => a.app_id === picked)?.name || app || "App";

  return (
    <div ref={box} className="relative">
      <button type="button" className="btn bg-card" aria-expanded={open} aria-haspopup="true" onClick={() => setOpen((o) => !o)}>
        {shown}
        <svg aria-hidden="true" width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
          <path d="M2.5 4.5 6 8l3.5-3.5" />
        </svg>
      </button>
      {open && (
        <div className="absolute left-0 top-full z-20 mt-2 w-72 rounded-lg border border-ctrl-line bg-card p-3 shadow-xl">
          <p className="label mb-2">Apps</p>
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {apps.length === 0 && <li className="text-sm text-muted">{app ?? "Loading"}</li>}
            {apps.map((row) => (
              <li key={row.app_id}>
                <button type="button" className="flex w-full items-baseline justify-between gap-2 rounded-md px-2 py-1.5 text-left hover:bg-panel" onClick={() => pick(row)}>
                  <span className="font-medium">{row.name}</span>
                  <span className="text-[12px] text-muted">{row.kind === "outreach" ? "Outreach" : "iOS and Google"}</span>
                </button>
              </li>
            ))}
          </ul>
          <button type="button" className="btn mt-2 w-full bg-bg" onClick={() => setAdding((v) => !v)}>Add app</button>
          {adding && (
            <form className="mt-2 flex flex-col gap-2" onSubmit={(e) => { e.preventDefault(); void add(); }}>
              <label className="text-sm">Name<input className="mt-1 w-full rounded-md border border-ctrl-line bg-bg px-2 py-1" value={name} onChange={(e) => setName(e.target.value)} /></label>
              <label className="text-sm">Short id<input className="mt-1 w-full rounded-md border border-ctrl-line bg-bg px-2 py-1" value={slug} onChange={(e) => setSlug(e.target.value)} placeholder="letters and dashes" /></label>
              <label className="text-sm">Type
                <select className="mt-1 w-full rounded-md border border-ctrl-line bg-bg px-2 py-1" value={kind} onChange={(e) => setKind(e.target.value === "store" ? "store" : "outreach")}>
                  <option value="outreach">Outreach</option>
                  <option value="store">iOS and Google</option>
                </select>
              </label>
              {note && !note.ok && <p className="text-sm text-amber">{note.text}</p>}
              <button type="submit" className="btn bg-accent text-bg" disabled={!!busy}>{busy ? "Adding…" : "Add"}</button>
            </form>
          )}
        </div>
      )}
    </div>
  );
}
