"use client";

import { useState } from "react";
import { useAction, type Op } from "./act-client";

// Price first, then the owner accepts: the first call to the engine only returns a price (nothing runs),
// the second one, sent with that price, runs it. `Q` is whatever the screen needs to remember about the price.
export function useQuote<Q>() {
  const action = useAction();
  const [quote, setQuote] = useState<Q | null>(null);
  const { run } = action;
  return {
    ...action,
    quote,
    // Asks for the price. `read` turns the engine's answer into the price (null: it answered with the result, no price). The price note stays empty.
    async ask(op: Op, id: string, payload: object, read: (data: Record<string, unknown>) => Q | null, ran: (data: Record<string, unknown>) => string) {
      const ok = await run("ask", op, id, payload, (data) => {
        const q = read(data);
        setQuote(q);
        return q === null ? ran(data) : "";
      });
      if (!ok) setQuote(null);
      return ok;
    },
    // Sends the same request again with the accepted price in `payload`.
    async accept(op: Op, id: string, payload: object, done: (data: Record<string, unknown>) => string) {
      const ok = await run("go", op, id, payload, (data) => {
        setQuote(null);
        return done(data);
      });
      return ok;
    },
    drop: () => setQuote(null),
  };
}
