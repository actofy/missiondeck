// Publish on Search · Stores: a tolerant reader for GET /api/v1/cpp/publish and the words the panel shows.

export type PublishShot = { id: string; label: string; size: string };
export type PublishPage = { page_id: string; name: string; family: string; design: string; review: string; action: string; storeVersion: string; iphone: number; ipad: number };
export type PublishSkip = { name: string; why: string };
export type PublishResult = { name: string; result: string; detail: string };
export type PublishLast = { id: string; status: string; waitsFor: string | null; handoff: string | null; updatedAt: string; pages: PublishResult[] };
export type PublishView = { pages: PublishPage[]; skipped: PublishSkip[]; notes: string[]; fingerprint: string; last: PublishLast | null };

const obj = (v: unknown): Record<string, unknown> => (v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {});
const str = (v: unknown): string => (typeof v === "string" ? v : typeof v === "number" ? String(v) : "");
const arr = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);

export function readPublish(raw: unknown): PublishView {
  const root = obj(raw);
  const plan = obj(root.plan);
  const pages = arr(plan.pages).map((x) => {
    const p = obj(x);
    const design = obj(p.design);
    const store = obj(p.store);
    const sets = obj(p.sets);
    return {
      page_id: str(p.page_id), name: str(p.name), family: str(p.family), design: str(design.label), review: str(design.review) || "unreviewed",
      action: str(p.action), storeVersion: store.version ? `v${str(store.version)} ${str(store.state).toLowerCase().replace(/_/g, " ")}` : "not read",
      iphone: arr(sets.APP_IPHONE_67).length, ipad: arr(sets.APP_IPAD_PRO_3GEN_129).length,
    };
  }).filter((p) => p.page_id && p.name);
  const skipped = arr(plan.skipped).map((x) => ({ name: str(obj(x).name), why: str(obj(x).why) })).filter((s) => s.name);
  const notes = arr(plan.notes).map(str).filter(Boolean);
  const l = root.last ? obj(root.last) : null;
  const last = l && str(l.id) ? {
    id: str(l.id), status: str(l.status), waitsFor: str(l.waits_for) || null, handoff: str(l.handoff) || null, updatedAt: str(l.updated_at),
    pages: arr(l.pages).map((x) => ({ name: str(obj(x).name), result: str(obj(x).result), detail: str(obj(x).detail) })).filter((r) => r.name),
  } : null;
  return { pages, skipped, notes, fingerprint: /^[a-f0-9]{16}$/.test(str(plan.fingerprint)) ? str(plan.fingerprint) : "", last };
}

// Where the newest publish card stands, in one sentence for the owner.
export function lastLine(last: PublishLast): string {
  if (last.status === "waiting") return "The publish card waits for your yes in the Queue.";
  if (last.status === "paused" && last.waitsFor === "handoff") return "Needs a Claude session: open the brief, run the publish command there, then press “I ran it in a Claude session” on the card.";
  if (last.status === "paused") return "The publish card is paused. Open it in the Queue to see why.";
  if (last.status === "approved" || last.status === "running") return "The publish card is running.";
  if (last.status === "done" || last.status === "finished") return `Read back from App Store Connect: ${last.pages.filter((p) => ["ready, not submitted", "in review", "live"].includes(p.result)).length} of ${last.pages.length} pages carry the new screenshots.`;
  if (last.status === "declined") return "You said no to the last publish card.";
  if (last.status === "killed") return "The last publish card was stopped.";
  return `The last publish card is ${last.status}.`;
}

export const OPEN = new Set(["waiting", "approved", "running", "paused"]);
