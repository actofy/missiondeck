// Where a browser read goes. Today's screens stay on /api/v1. The new engine's reads stay on /api/v2.

export function engineUpstream(base: string, path: string[], search: string): string | null {
  if (path.length === 0 || path.some((part) => part === "." || part === "..")) return null;
  const joined = path.map(encodeURIComponent).join("/");
  const root = path[0] === "v2" ? "/api" : "/api/v1";
  return `${base}${root}/${joined}${search}`;
}
