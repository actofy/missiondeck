import { usd2 } from "./format.ts";
import type { Data, YourTurn } from "./types";

// The one list behind both the Queue badge and Today's "Your turn" block. The engine builds it once (cc/inbox.py); either endpoint carries it.
export function yourTurn(data: Partial<Data>): YourTurn | undefined {
  return data.queue?.your_turn ?? data.today?.your_turn;
}

export const waitingWords = (days: number) => (days <= 0 ? "today" : days === 1 ? "waiting 1 day" : `waiting ${days} days`);
export const atMost = (usd: number) => (usd > 0 ? `at most ${usd2(usd)}` : "no spend");
// A number's window and source, shown beside it (R62): "28 d · PostHog".
export const chip = (window: string, source: string) => `${window} · ${source}`;
