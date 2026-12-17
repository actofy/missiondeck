"use client";

import { useEffect, useRef, type ReactNode } from "react";

// A modal question. Focus starts on Cancel, so pressing Enter by habit never confirms.
export default function ConfirmDialog({ title, confirmLabel, busy, onConfirm, onCancel, children }: {
  title: string;
  confirmLabel: string;
  busy: boolean;
  onConfirm: () => void;
  onCancel: () => void;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const el = dialog.current;
    if (!el?.open) el?.showModal();
    cancel.current?.focus();
    return () => el?.close();
  }, []);

  return (
    <dialog
      ref={dialog}
      aria-labelledby="confirm-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      className="m-auto w-[min(34rem,calc(100vw-2rem))] rounded-xl border border-ctrl-line bg-card p-0 text-ink backdrop:bg-black/70"
    >
      <div className="flex flex-col gap-4 p-6">
        <h2 id="confirm-title" className="heading">{title}</h2>
        <div className="flex flex-col gap-2.5">{children}</div>
        <div className="flex flex-wrap justify-end gap-3">
          <button ref={cancel} type="button" className="btn bg-bg" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button type="button" className="btn btn-primary" onClick={onConfirm} disabled={busy}>
            {busy ? "Sending…" : confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  );
}
