"use client";

import type { StoreLocation } from "@/lib/cpp";
import { goStore } from "@/lib/cpp";

const LINKS: { view: StoreLocation["view"]; href: string; label: string }[] = [
  { view: "overview", href: "/search#stores", label: "Overview" },
  { view: "cpp", href: "/search?view=cpp#stores", label: "CPP Studio" },
  { view: "mascots", href: "/search?view=mascots#stores", label: "Mascot library" },
];

export default function StoreNav({ loc, publishing, onPublish }: { loc: StoreLocation; publishing?: boolean; onPublish?: () => void }) {
  return (
    <nav className="cpp-nav" aria-label="Stores sections">
      {LINKS.map((item) => (
        <a key={item.view} href={item.href} aria-current={loc.view === item.view ? "page" : undefined} onClick={(event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
          event.preventDefault();
          goStore(item.view === "cpp" ? { view: "cpp", family: "", version: "", tab: "gallery" } : item.view === "mascots" ? { view: "mascots", family: "", version: "", tab: "gallery" } : { view: "overview", family: "", version: "", tab: "gallery" });
        }}>{item.label}</a>
      ))}
      {onPublish && <button type="button" className="cpp-publish-btn" aria-expanded={publishing === true} onClick={onPublish}>Publish</button>}
    </nav>
  );
}
