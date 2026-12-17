// R64: when did the engine last answer, and is the screen now showing old numbers?
export const STALE_AFTER_MS = 10_000;
export const POLL_MS = 4_000;

export function staleness(lastOk: number | null, now: number, limit = STALE_AFTER_MS): { stale: boolean; since: string | null } {
  if (lastOk === null) return { stale: false, since: null }; // never answered yet: the strip already says Loading
  const stale = now - lastOk > limit;
  return { stale, since: stale ? new Date(lastOk).toTimeString().slice(0, 5) : null };
}
