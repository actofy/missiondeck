"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useEngine } from "@/lib/engine";
import { mergeEvents } from "@/lib/queue";
import type { Run, RunEvent } from "@/lib/types";

// One run: read once, then only the trace lines after the last one held, each time the stream says a run moved.
export function useRun(id: string) {
  const { onRuns, data } = useEngine();
  const app = data.flow?.app;
  const [run, setRun] = useState<Run | null>(null);
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [failed, setFailed] = useState(false);
  const [at, setAt] = useState(0); // when the run was last read, so a heartbeat age can keep counting
  const last = useRef(0);
  const busy = useRef(false);
  const again = useRef(false);
  const live = useRef(true);

  const read = useCallback(async () => {
    if (!app) return;
    if (busy.current) {
      again.current = true;
      return;
    }
    busy.current = true;
    do {
      again.current = false;
      try {
        const res = await fetch(`/api/engine/runs/${encodeURIComponent(id)}?app=${encodeURIComponent(app)}&after=${last.current}`, { cache: "no-store" });
        if (!res.ok) throw new Error(String(res.status));
        const body = (await res.json()) as Run;
        if (!live.current) break;
        setRun(body);
        const got = body.events ?? [];
        if (got.length) last.current = got[got.length - 1].id;
        if (got.length === 300) again.current = true;
        setEvents((held) => mergeEvents(held, got));
        setAt(Date.now());
        setFailed(false);
      } catch {
        if (live.current) setFailed(true);
      }
    } while (again.current && live.current);
    busy.current = false;
  }, [id, app]);

  useEffect(() => {
    live.current = true;
    last.current = 0;
    busy.current = false;
    again.current = false;
    void read(); // the run view is keyed by card, so a new card starts with empty state
    const off = onRuns(() => void read());
    return () => {
      live.current = false;
      off();
    };
  }, [id, read, onRuns]);

  return { run, events, failed, at };
}

// A counter that moves once a second while `on`, so "silent 40 s" keeps counting between readings.
export function useSecond(on: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [on]);
  return now;
}

// The worker's last beat, from the status the provider already reads (it polls every few seconds and again when a run moves).
export function useWorker() {
  const { data, statusAt } = useEngine();
  const w = data.status?.worker;
  return w && statusAt ? { on: w.on, heartbeat_s: w.heartbeat_s, at: statusAt } : null;
}
