// Workspace settings (engine: cc/workspaces.py): which part of a settings document a Settings tab shows, and how an edit goes back into it.
// Pure functions, so the screen and the tests agree.

export type Json = string | number | boolean | null | Json[] | { [k: string]: Json };
export type JsonObj = { [k: string]: Json };

export type WsSection = { id: string; label: string; part: string; keys?: string[]; hint: string };
export type WsPath = { at: string; path: string; exists: boolean; kind: "folder" | "file" | null };
export type WsDoc = { app: string; part: string; source: "saved" | "file"; version: number; saved_at: string | null; note: string; body: JsonObj;
  paths: WsPath[]; history: { version: number; note: string | null; saved_at: string }[] };
export type WsList = { workspaces: { app: string; name: string; kind: string; parts: Record<string, { source: string; version: number }> }[];
  parts: string[]; sections: WsSection[] };

export const MAIN = "main";

// Main-document keys some tab names; the rest belong to the "other" tab.
export function namedKeys(sections: WsSection[]): Set<string> {
  return new Set(sections.filter((s) => s.part === MAIN).flatMap((s) => s.keys ?? []));
}

const isOther = (s: WsSection) => s.part === MAIN && Array.isArray(s.keys) && s.keys.length === 0;

// The keys of `body` this tab shows, in the document's order (then the tab's own order for keys not set yet).
export function keysOf(s: WsSection, body: JsonObj, named: Set<string>): string[] | null {
  if (s.part !== MAIN || !s.keys) return null; // a helper document: the whole of it
  if (isOther(s)) return Object.keys(body).filter((k) => !named.has(k));
  return [...Object.keys(body).filter((k) => s.keys!.includes(k)), ...s.keys.filter((k) => !(k in body))];
}

// What the tab edits: some keys of the main document, or a whole helper document.
export function sectionBody(s: WsSection, body: JsonObj, named: Set<string>): JsonObj {
  const keys = keysOf(s, body, named);
  if (!keys) return body;
  return Object.fromEntries(keys.filter((k) => k in body).map((k) => [k, body[k]]));
}

// The whole document with the tab's edit put back. Keys the tab owns and the edit dropped are removed; every other key is kept as it was.
export function mergeSection(s: WsSection, full: JsonObj, edited: JsonObj, named: Set<string>): JsonObj {
  const keys = keysOf(s, full, named);
  if (!keys) return edited;
  const owned = isOther(s) ? (k: string) => !named.has(k) : (k: string) => keys.includes(k);
  const kept = Object.fromEntries(Object.entries(full).filter(([k]) => !owned(k)));
  if (isOther(s)) for (const k of Object.keys(edited)) if (named.has(k)) throw new Error(`"${k}" has its own tab; change it there.`);
  return { ...kept, ...edited };
}

// A copy of `value` with the thing at `path` replaced (or removed when `next` is undefined).
export function setAt(value: Json, path: (string | number)[], next: Json | undefined): Json {
  if (path.length === 0) return next === undefined ? null : next;
  const [head, ...rest] = path;
  if (Array.isArray(value)) {
    const i = Number(head);
    const out = value.slice();
    if (rest.length === 0 && next === undefined) out.splice(i, 1);
    else out[i] = setAt(out[i] ?? null, rest, next);
    return out;
  }
  const obj: JsonObj = value && typeof value === "object" ? { ...value } : {};
  const k = String(head);
  if (rest.length === 0 && next === undefined) delete obj[k];
  else obj[k] = setAt(obj[k] ?? null, rest, next);
  return obj;
}

// An empty value of the same shape, for a new item in a list.
export function blankLike(v: Json): Json {
  if (Array.isArray(v)) return [];
  if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, blankLike(x)]));
  if (typeof v === "number") return 0;
  if (typeof v === "boolean") return false;
  return "";
}

// The engine's path checks, by their dotted place in the document.
export function pathIndex(paths: WsPath[]): Map<string, WsPath> {
  return new Map(paths.map((p) => [p.at, p]));
}

export const looksLikePath = (v: string) => v.startsWith("/") || v.startsWith("~/");

// Text in the JSON box, read back; a message when it is not a mapping.
export function parseSection(text: string): JsonObj | string {
  try {
    const v = JSON.parse(text);
    return v && typeof v === "object" && !Array.isArray(v) ? (v as JsonObj) : "These settings must be a mapping: { \"name\": value, ... }.";
  } catch (e) {
    return `This is not valid JSON: ${(e as Error).message}`;
  }
}

export const humanKey = (k: string) => k.replace(/_/g, " ");
