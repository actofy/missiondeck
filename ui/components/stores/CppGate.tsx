"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { chooseApp } from "@/lib/engine";
import type { CppState } from "@/lib/cpp";

export function useCppLibrary(app: string) {
  const [tick, setTick] = useState(0);
  const [state, setState] = useState<CppState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => setTick((n) => n + 1), []);
  useEffect(() => {
    if (!app) return;
    let cancel = false;
    fetch(`/api/engine/cpp/state?app=${encodeURIComponent(app)}`, { cache: "no-store" })
      .then(async (res) => {
        if (!res.ok) throw new Error(String(res.status));
        return res.json() as Promise<CppState>;
      })
      .then((body) => { if (!cancel) { setState(body); setError(null); } })
      .catch(() => { if (!cancel) setError("The design library could not be loaded."); });
    return () => { cancel = true; };
  }, [app, tick]);
  return { state, error, reload };
}

export function CppGate({ app, state, error, children }: { app: string; state: CppState | null; error: string | null; children: (state: CppState) => ReactNode }) {
  if (!app) return <p className="cpp-empty">Loading the workspace…</p>;
  if (error && !state) return <p className="cpp-empty" role="alert">{error}</p>;
  if (!state) return <p className="cpp-empty">Loading the design library…</p>;
  if (!state.ready) {
    if (state.scope && state.scope !== app) {
      return (
        <section className="cpp-empty">
          <h2>Demo design library</h2>
          <p>{state.message || "CPP Studio is Demo's design library."}</p>
          <button type="button" className="qbtn primary" onClick={() => chooseApp(state.scope || "demo")}>Open Demo</button>
        </section>
      );
    }
    return <p className="cpp-empty" role="status">{state.message || "The design library is not available."}</p>;
  }
  return <>{children(state)}</>;
}
