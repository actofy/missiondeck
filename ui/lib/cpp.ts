// Demo CPP Studio helpers. Pure: routing, preview timing and the binary download allowlist. No store calls.

export const CPP_FAMILIES = ["main", "stoic", "habits", "mind", "money", "business", "visual", "breaks"] as const;
export const CPP_POSES = ["reading", "explaining", "thinking", "celebrating", "stepping", "practicing"] as const;
const FAMILY_SET = new Set<string>(CPP_FAMILIES);
const POSE_SET = new Set<string>(CPP_POSES);
const TABS = new Set(["gallery", "history", "first-three", "screens", "books", "features", "review"]);
const VERSION = /^v[1-9]\d?-r[1-9]\d*-[a-f0-9]{10}$/;
const APP = /^[a-z0-9_-]{1,40}$/;

export type StoreView = "overview" | "cpp" | "mascots";
export type StoreLocation = { view: StoreView; family: string; version: string; device: "iphone" | "ipad"; tab: string };

export type CppImage = {
  id: string; url: string; download: string; name?: string; dimensions: [number, number]; bytes?: number;
  label?: string; role?: string; position?: number; duration_ms?: number; transparent?: boolean;
};
export type CppBook = { title: string; author: string; category?: string; cover: CppImage };
export type CppFeature = {
  id: string; title: string; description: string; status: string; live_integration?: boolean;
  frames?: { iphone?: CppImage[]; ipad?: CppImage[] };
};
export type CppFamilyBody = {
  name: string; description: string; sequences: { iphone?: CppImage[]; ipad?: CppImage[] };
  books: CppBook[]; extras?: CppImage[]; book_page?: boolean; change_summary?: string;
  targets?: { name: string; page_id: string | null; intent: string }[];
  planned_features?: CppFeature[];
};
export type CppVersion = {
  id: string; version: number; revision: number; fingerprint: string; label: string;
  source_time: string; imported_at: string;
  payload: { families: Record<string, CppFamilyBody>; surfaces?: { name: string; page_id: string | null; intent: string }[]; publish_eligible?: boolean; change_summary?: string; status?: string };
};
export type CppReview = { status: string; notes: string; revision: number; updated_at?: string };
export type CppEvent = { id: number; at: string; kind: string; version_id: string | null; family: string | null; detail: { label?: string; summary?: string; families?: string[]; status?: string; notes?: string; action?: string; sentiment?: string } };
export type CppMascot = CppImage & { pose: string; label: string; role: string; purpose: string; alpha_range?: number[] };
export type CppMascotLibrary = { title?: string; assets: CppMascot[]; guidance?: string[]; download_all: string; imported_at?: string; manifest_sha256?: string; source?: string; status?: string };
export type CppState = {
  app: string; ready: boolean; scope?: string; message?: string; store_writes?: boolean; status?: string; publish_eligible?: boolean;
  versions: CppVersion[]; reviews: Record<string, CppReview>;
  current_designs: Record<string, { version_id: string | null; revision: number; updated_at?: string | null }>;
  feedback: { id: string; version_id: string; family: string; at: string; detail: { scope?: string; sentiment?: string; notes?: string } }[];
  history: CppEvent[]; mascot_library: CppMascotLibrary | null;
  families: { key: string; name: string; description: string }[];
};

export const REVIEW_LABEL: Record<string, string> = { unreviewed: "Not reviewed", "changes-requested": "Changes requested", "design-approved": "Design approved" };

export function parseStoreLocation(href: string): StoreLocation {
  const url = new URL(href || "/search", "http://127.0.0.1");
  const viewParam = url.searchParams.get("view");
  const view: StoreView = viewParam === "cpp" || viewParam === "mascots" ? viewParam : "overview";
  const device = url.searchParams.get("device") === "ipad" ? "ipad" : "iphone";
  const familyRaw = url.searchParams.get("family") || "";
  const family = FAMILY_SET.has(familyRaw) ? familyRaw : "";
  const versionRaw = url.searchParams.get("version") || "";
  const version = VERSION.test(versionRaw) ? versionRaw : "";
  const tabRaw = url.searchParams.get("tab") || "";
  const tab = TABS.has(tabRaw) ? tabRaw : family ? "first-three" : "gallery";
  return { view, family, version, device, tab };
}

export function storeUrl(loc: StoreLocation): string {
  if (loc.view === "overview") return "/search#stores";
  const params = new URLSearchParams();
  params.set("view", loc.view);
  if (loc.view === "cpp") {
    params.set("device", loc.device === "ipad" ? "ipad" : "iphone");
    if (loc.family && FAMILY_SET.has(loc.family)) {
      params.set("family", loc.family);
      if (loc.version && VERSION.test(loc.version)) params.set("version", loc.version);
      params.set("tab", TABS.has(loc.tab) ? loc.tab : "first-three");
    } else if (loc.tab === "history") params.set("tab", "history");
  }
  return `/search?${params.toString()}#stores`;
}

export function readBrowserLocation(): string {
  return window.location.pathname + window.location.search + window.location.hash;
}

export function subscribeBrowserLocation(fn: () => void): () => void {
  window.addEventListener("popstate", fn);
  window.addEventListener("hashchange", fn);
  return () => {
    window.removeEventListener("popstate", fn);
    window.removeEventListener("hashchange", fn);
  };
}

export function goStore(next: Partial<StoreLocation>, mode: "push" | "replace" = "push") {
  const loc: StoreLocation = { ...parseStoreLocation(readBrowserLocation()), ...next };
  const url = storeUrl(loc);
  if (url === readBrowserLocation()) return;
  history[mode === "replace" ? "replaceState" : "pushState"](null, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

export function storesOpen(href: string): boolean {
  const hash = href.includes("#") ? href.slice(href.indexOf("#")) : "";
  const loc = parseStoreLocation(href);
  return hash === "#stores" || loc.view === "cpp" || loc.view === "mascots";
}

export function firstThree<T>(family: { sequences?: Partial<Record<string, T[]>> } | undefined, device: string): T[] {
  return [...(family?.sequences?.[device] || [])].slice(0, 3);
}

export function earlierVersions<T extends { id: string; version: number; revision: number; payload: { families: Record<string, unknown> } }>(versions: T[], selected: T, family: string): T[] {
  return versions.filter((version) => version.payload.families[family] && (version.version < selected.version || (version.version === selected.version && version.revision < selected.revision)));
}

export function comparison<P>(earlier: { id: string; label: string; payload: { families: Record<string, { sequences?: Partial<Record<string, P[]>> }> } }, current: { id: string; label: string; payload: { families: Record<string, { sequences?: Partial<Record<string, P[]>> }> } }, family: string, device: string) {
  return [
    { label: earlier.label, versionId: earlier.id, pages: firstThree(earlier.payload.families[family], device) },
    { label: current.label, versionId: current.id, pages: firstThree(current.payload.families[family], device) },
  ];
}

export function featureFrames<T>(feature: { frames?: Partial<Record<string, T[]>> } | undefined, device: string): T[] {
  return [...(feature?.frames?.[device] || [])];
}

export function frameDuration(frame: { duration_ms?: number } | undefined): number {
  return Math.max(500, Math.min(8000, Number(frame?.duration_ms) || 1600));
}

export function nextFrame(index: number, length: number): number {
  return length > 0 ? (index + 1) % length : 0;
}

export function preferredVersion<T extends { id: string; payload: { families: Record<string, unknown> } }>(versions: T[], current: Record<string, { version_id?: string | null }> | undefined, family: string): T | undefined {
  return versions.find((version) => version.id === current?.[family]?.version_id && version.payload.families[family]) || versions.filter((version) => version.payload.families[family]).at(-1);
}

export function revealScroll(left: number, width: number, itemLeft: number, itemWidth: number, totalWidth: number): number {
  return itemLeft >= left && itemLeft + itemWidth <= left + width ? left : Math.max(0, Math.min(totalWidth - width, itemLeft - (width - itemWidth) / 2));
}

export function shortWhen(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export function shortDay(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export function megabytes(bytes: number | undefined): string {
  return typeof bytes === "number" ? `${(bytes / 1048576).toFixed(1)} MB` : "";
}

/** Same-origin binary routes only. Anything else, including state and writes, is refused. */
export function cppUpstream(path: string[], search: URLSearchParams): string | null {
  if (path.some((part) => !part || part === "." || part === ".." || part.includes("/") || part.includes("\\") || part.includes("%") || part.includes("\0"))) return null;
  const app = search.get("app");
  if (!app || !APP.test(app) || search.getAll("app").length !== 1) return null;
  const download = search.get("download");
  if (download !== null && download !== "1") return null;
  if ([...search.keys()].some((key) => key !== "app" && key !== "download")) return null;
  const query = new URLSearchParams({ app });
  if (path.length === 2 && path[0] === "asset" && /^[a-f0-9]{64}$/.test(path[1])) {
    if (download === "1") query.set("download", "1");
    return `/api/v1/cpp/asset/${path[1]}?${query}`;
  }
  if (path.length === 2 && path[0] === "mascot" && path[1].endsWith(".png")) {
    const pose = path[1].slice(0, -4);
    if (!POSE_SET.has(pose) || download !== null) return null;
    return `/api/v1/cpp/mascot/${path[1]}?${query}`;
  }
  if (path.length === 1 && path[0] === "mascots.zip") {
    if (download !== null) return null;
    return `/api/v1/cpp/mascots.zip?${query}`;
  }
  return null;
}
