"use client";

import { useCallback, useState } from "react";
import { CHECK_HEADER, type Op } from "./act.ts";
export type { Op };
import { useEngine } from "./engine";
import { plainMessage } from "./plain.ts";

// Sends one of the owner's actions through this app's own action route (never to the engine directly).
// `message` is the engine's own words; `plain` is the same sentence ready to show the owner.
export type ActResult = { ok: true; data: Record<string, unknown> } | { ok: false; status: number; message: string; plain: string };
export type Note = { ok: boolean; text: string };

const fail = (status: number, message: string): ActResult => ({ ok: false, status, message, plain: plainMessage(status, message) });

// The words for a failed result (act() has already worked them out).
export const plainError = (r: Extract<ActResult, { ok: false }>): string => r.plain;

export async function act(op: Op, id: string, payload: object = {}): Promise<ActResult> {
  try {
    const res = await fetch("/api/act", {
      method: "POST",
      headers: { "Content-Type": "application/json", [CHECK_HEADER]: "1" },
      body: JSON.stringify({ op, id, payload }),
    });
    const body = await res.json().catch(() => null);
    if (res.ok && body?.ok) return { ok: true, data: body };
    if (body && typeof body.message === "string") return fail(res.status, body.message);
    return fail(res.status, "That did not work. Nothing was changed.");
  } catch {
    return fail(0, "This interface could not be reached. Nothing was sent.");
  }
}

// Runs one action at a time for a screen: `busy` is the key of the one running, `note` says what happened.
// The engine's data is read again after every run, so the screen never shows the old state.
export function useAction({ onDone }: { onDone?: (text: string) => void } = {}) {
  const { refresh } = useEngine();
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<Note | null>(null);
  const run = useCallback(
    async (key: string, op: Op, id: string, payload: object, done: (data: Record<string, unknown>) => string): Promise<boolean> => {
      setBusy(key);
      setNote(null);
      const r = await act(op, id, payload);
      setBusy(null);
      if (r.ok) {
        const text = done(r.data);
        setNote({ ok: true, text });
        onDone?.(text);
      } else setNote({ ok: false, text: r.plain });
      await refresh();
      return r.ok;
    },
    [onDone, refresh],
  );
  return { busy, note, run };
}
