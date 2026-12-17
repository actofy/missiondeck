"use client";

import { Command } from "cmdk";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";


export default function CommandBar({ tabs }: { tabs: readonly { href: string; label: string }[] }) {
  const router = useRouter();
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");

  const show = useCallback(() => {
    setQuery("");
    if (dialog.current?.open) return;
    dialog.current?.showModal();
    dialog.current?.querySelector("input")?.focus();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        if (dialog.current?.open) dialog.current.close();
        else show();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [show]);

  return (
    <>
      <button type="button" className="btn bg-bg text-muted" onClick={show} aria-keyshortcuts="Control+K Meta+K">
        Jump to
        <span className="sr-only">(Control or Command K)</span>
        <kbd aria-hidden="true" className="rounded border border-ctrl-line px-1.5 py-px font-mono text-xs text-nav">K</kbd>
      </button>
      <dialog
        ref={dialog}
        aria-label="Jump to"
        className="m-0 mx-auto mt-[12vh] w-[min(32rem,calc(100vw-2rem))] rounded-xl border border-ctrl-line bg-card p-0 text-ink backdrop:bg-black/60"
        onClick={(e) => e.target === dialog.current && dialog.current.close()}
      >
        <Command label="Jump to" loop>
          <Command.Input
            value={query}
            onValueChange={setQuery}
            placeholder="Jump to a section"
            className="min-h-12 w-full border-b border-card-line bg-transparent px-4 text-ink placeholder:text-muted"
          />
          <Command.List className="max-h-72 overflow-y-auto p-2">
            <Command.Empty className="px-3 py-4 text-sm text-muted">No section matches.</Command.Empty>
            {tabs.map((t) => (
              <Command.Item
                key={t.href}
                value={t.label}
                onSelect={() => {
                  dialog.current?.close();
                  router.push(t.href);
                }}
                className="flex min-h-11 cursor-pointer items-center rounded-lg px-3 data-[selected=true]:bg-track"
              >
                {t.label}
              </Command.Item>
            ))}
          </Command.List>
        </Command>
      </dialog>
    </>
  );
}
