"use client";

import { useEffect } from "react";

// These controls switch a view inside the current page and keep the browser's Back history.
export function openFragment(fragment: string) {
  window.location.hash = fragment;
}

// Scroll to the part of the screen the address names (#ideas, #patterns, #m_ab12…) once the screen's data has arrived, and again
// when the address changes. A part inside a closed "show more" block is opened first. Give each target a `scroll-mt-*` class so the
// fixed header does not cover it.
export function useHashScroll(ready: boolean) {
  useEffect(() => {
    if (!ready) return;
    const go = () => {
      const id = decodeURIComponent(window.location.hash.slice(1));
      const el = id ? document.getElementById(id) : null;
      if (!el) return;
      for (let d = el.closest("details"); d; d = d.parentElement?.closest("details") ?? null) d.setAttribute("open", ""); // every closed block around it
      el.scrollIntoView({ block: "start" });
    };
    go();
    window.addEventListener("hashchange", go);
    return () => window.removeEventListener("hashchange", go);
  }, [ready]);
}
