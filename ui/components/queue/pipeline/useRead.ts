"use client";

import { useCallback, useEffect, useState } from "react";

// One engine read through this app's read-only proxy (/api/engine/...). `reload` reads it again; an answer for an old url or an older read is dropped.
export function useRead<T>(url: string | null) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [n, setN] = useState(0);
  const reload = useCallback(() => setN((x) => x + 1), []);

  useEffect(() => {
    if (!url) return;
    let live = true;
    fetch(url, { cache: "no-store" })
      .then(async (res) => {
        const body = await res.json().catch(() => null);
        if (!live) return;
        if (!res.ok) setError(typeof body?.detail === "string" ? body.detail : res.status === 404 ? "Not found." : "The engine did not answer.");
        else {
          setData(body as T);
          setError(null);
        }
      })
      .catch(() => {
        if (live) setError("The engine cannot be reached.");
      });
    return () => {
      live = false;
    };
  }, [url, n]);

  return { data, error, reload };
}
