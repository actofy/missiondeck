"use client";

import { useEffect, useState } from "react";
import type { Learn } from "@/lib/types";

// What this kind of card has learned. A 404 or no answer is "nothing yet", never an error screen.
export function useLearn(id: string): { learn: Learn | null; done: boolean } {
  const [state, setState] = useState<{ id: string; learn: Learn | null } | null>(null);
  useEffect(() => {
    let dead = false;
    fetch(`/api/engine/learn/${encodeURIComponent(id)}`, { cache: "no-store" })
      .then((r) => (r.ok ? (r.json() as Promise<Learn>) : null))
      .catch(() => null)
      .then((learn) => {
        if (!dead) setState({ id, learn: learn && Array.isArray(learn.rules) ? learn : null });
      });
    return () => { dead = true; };
  }, [id]);
  const mine = state && state.id === id ? state : null;
  return { learn: mine?.learn ?? null, done: !!mine };
}
