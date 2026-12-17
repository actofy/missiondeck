"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState, useMemo, useSyncExternalStore, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { readWorkspace } from "./workspace-read";
import { POLL_MS } from "./stale";
import type { Data, Endpoint } from "./types";

const COMMON: Endpoint[] = ["status", "flow", "queue"];
const ROUTES: Record<string, Endpoint[]> = {
  today: ["today"], market: ["market/lanes", "market", "patterns", "editing", "parts", "settings", "studio", "board"],
  search: ["search", "stores", "stores/suggestions"], product: ["product"], queue: ["templates", "ideas", "editing", "board", "ads", "settings", "outreach"],
  settings: ["settings", "ai-usage", "schedules", "connections"], scout: ["outreach"], prompts: [], whiteboard: ["whiteboard", "queue"],
};
// The chosen app: kept in localStorage under APP_KEY, and announced to this page as an event of the same name.
export const APP_KEY = "cc-app";
export const appIdOk = (id: string | null): id is string => !!id && /^[a-z0-9_-]{1,32}$/.test(id);
export function chooseApp(id: string) {
  localStorage.setItem(APP_KEY, id);
  window.dispatchEvent(new Event(APP_KEY));
}
function selected() {
  try { const id = localStorage.getItem(APP_KEY); return appIdOk(id) ? id : ""; }
  catch { return ""; }
}
function subscribe(fn: () => void) {
  window.addEventListener(APP_KEY, fn);
  window.addEventListener("storage", fn);
  return () => { window.removeEventListener(APP_KEY, fn); window.removeEventListener("storage", fn); };
}
const RECONNECT_MS = 5000;

type Engine = {
  app: string; // the chosen app's id, else the app the engine answered for (flow.app, read on every route); empty only until /flow has answered
  data: Partial<Data>;
  failed: boolean; // an endpoint could not be read on its last try
  retry: () => void;
  refresh: () => Promise<void>; // read every screen's data again, now
  onRuns: (fn: () => void) => () => void; // call fn when the stream says a run moved (or came back after a drop); returns the way to stop
  engineUrl: string;
  lastOk: number | null; // when the engine last answered (R64); the status strip turns amber when this is over 10 s old
  statusAt: number | null; // when /status was last read, so a heartbeat age can keep counting from it
};

const EngineContext = createContext<Engine | null>(null);

export function useEngine(): Engine {
  const ctx = useContext(EngineContext);
  if (!ctx) throw new Error("useEngine needs EngineProvider");
  return ctx;
}

export function EngineProvider({ engineUrl, children }: { engineUrl: string; children: ReactNode }) {
  const app = useSyncExternalStore(subscribe, selected, () => "");
  return <WorkspaceEngine key={app} app={app} engineUrl={engineUrl}>{children}</WorkspaceEngine>;
}

function WorkspaceEngine({ app, engineUrl, children }: { app: string; engineUrl: string; children: ReactNode }) {
  const route = usePathname().split("/")[1] || "today";
  const endpoints = ROUTES[route] ?? ROUTES.today;
  const query = app ? `?app=${encodeURIComponent(app)}` : "";
  const requests = useRef<Partial<Record<Endpoint, number>>>({});
  const [data, setData] = useState<Partial<Data>>({});
  const [failedSet, setFailedSet] = useState<Set<Endpoint>>(new Set());
  const [lastOk, setLastOk] = useState<number | null>(null);
  const [statusAt, setStatusAt] = useState<number | null>(null);
  const connect = useRef<() => void>(() => {});
  const runListeners = useRef(new Set<() => void>());
  const onRuns = useCallback((fn: () => void) => {
    runListeners.current.add(fn);
    return () => void runListeners.current.delete(fn);
  }, []);

  const load = useCallback(async (names: Endpoint[]) => {
    await Promise.all(
      names.map(async (name) => {
        const n = (requests.current[name] ?? 0) + 1;
        requests.current[name] = n;
        try {
          const res = await readWorkspace(`/api/engine/${name}${query}`, () => requests.current[name] === n);
          if (!res.ok) throw new Error(String(res.status));
          const body = await res.json();
          if (requests.current[name] !== n) return;
          setData((d) => ({ ...d, [name]: body }));
          setLastOk(Date.now());
          if (name === "status") setStatusAt(Date.now());
          setFailedSet((s) => (s.has(name) ? new Set([...s].filter((n) => n !== name)) : s));
        } catch {
          if (requests.current[name] !== n) return;
          setFailedSet((s) => new Set(s).add(name));
        }
      }),
    );
  }, [query]);
  const subscribed = useMemo(() => [...COMMON, ...endpoints], [endpoints]);
  useEffect(() => {
    let source: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let dropped = false;
    let closed = false;

    const open = () => {
      if (closed || source) return;
      source = new EventSource(`/api/engine/stream${query}`);
      source.onopen = () => {
        if (dropped) {
          void load(subscribed); // catch up on whatever changed while the stream was down
          runListeners.current.forEach((f) => f());
        }
        dropped = false;
      };
      source.addEventListener("changed", (e) => {
        try {
          const all = JSON.parse((e as MessageEvent<string>).data).endpoints as string[];
          const names = (all.includes("stores") ? [...all, "stores/suggestions"] : all).filter((n): n is Endpoint => subscribed.includes(n as Endpoint));
          if (names.length) void load(names);
          if (all.includes("runs")) runListeners.current.forEach((f) => f());
        } catch {
          void load(subscribed);
        }
      });
      source.onerror = () => {
        dropped = true;
        if (source?.readyState === EventSource.CLOSED) {
          // The browser gives up on a refused connection, so try again ourselves.
          source.close();
          source = null;
          timer = setTimeout(open, RECONNECT_MS);
        }
      };
    };

    connect.current = () => {
      clearTimeout(timer);
      open();
    };
    void load(subscribed);
    open();
    return () => {
      closed = true;
      clearTimeout(timer);
      source?.close();
    };
  }, [load, query, subscribed]);

  // A heartbeat: read the small status screen every few seconds, so a dead engine is noticed even when nothing else is loading.
  useEffect(() => {
    const t = setInterval(() => void load(["status"]), POLL_MS);
    return () => clearInterval(t);
  }, [load]);

  const retry = useCallback(() => {
    void load(subscribed);
    connect.current();
  }, [load, subscribed]);

  const refresh = useCallback(() => load(subscribed), [load, subscribed]);

  return <EngineContext.Provider value={{ app: app || data.flow?.app || "", data, failed: subscribed.some((k) => failedSet.has(k)), retry, refresh, onRuns, engineUrl, lastOk, statusAt }}>{children}</EngineContext.Provider>;
}

// The one time zone: the one in Settings, as the engine reports it; the browser's own until the engine has answered.
export function useZone(): string {
  const browser = useSyncExternalStore(
    () => () => {},
    () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
    () => "UTC",
  );
  return useEngine().data.settings?.timezone || browser;
}
