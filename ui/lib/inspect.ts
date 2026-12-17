"use client";

import { useEffect, useState } from "react";

// Never display the last resource under a new workspace, filter or receipt ID.
export function useInspect<T>(url: string | null, revision = 0) {
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify([url, revision, attempt]);
  const [result, setResult] = useState<{ key: string; data?: T; error?: string }>();
  useEffect(() => {
    if (!url) return;
    const ctrl = new AbortController();
    fetch(url, { cache: "no-store", signal: ctrl.signal }).then(async (r) => {
      if (!r.ok) throw new Error(r.status === 404 ? "This record is unavailable in this workspace." : "The engine could not read this record.");
      const data: T = await r.json();
      if (!ctrl.signal.aborted) setResult({ key, data });
    }).catch((err: Error) => { if (!ctrl.signal.aborted) setResult({ key, error: err.message }); });
    return () => ctrl.abort();
  }, [key, url]);
  return { ...(result?.key === key ? result : {}), retry: () => setAttempt((v) => v + 1) };
}
