"use client";

import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { plural } from "@/lib/format";
import type { SearchMention } from "@/lib/types";
import { label } from "@/lib/words";
import { ExtLink, QueueLink } from "../engine/parts";

export default function Mentions({ app, mentions }: { app: string; mentions: SearchMention[] }) {
  const { busy, note, run } = useAction();
  const [last, setLast] = useState("");

  const ask = (domain: string) => {
    setLast(domain);
    return run(domain, "search_mention", "-", { app, domain }, () => "A card is waiting in the Queue. Yes only records that you will send the note.");
  };

  if (mentions.length === 0) {
    return <p className="rounded-xl border border-card-line bg-panel p-4 text-muted">After a run, the sites answers cite show up here as places you can ask for a link.</p>;
  }

  return (
    <ul className="cards m-0 list-none gap-3 p-0 [--card-min:24rem]">
      {mentions.map((m) => {
        const page = m.examples.find((u) => u.startsWith("https://"));
        return (
          <li key={m.domain} className="rounded-xl border border-card-line bg-panel p-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p className="font-medium">
                {m.domain}{" "}
                <span className="text-sm font-normal text-muted">
                  {label(m.kind)} · cited in {plural(m.answers, "answer")}
                </span>
              </p>
              <button type="button" className="btn bg-card" disabled={!app || busy !== null} onClick={() => void ask(m.domain)}>
                {busy === m.domain ? "Adding…" : "Put this in the Queue"}
              </button>
            </div>
            <p className="mt-1 text-sm">{m.move}</p>
            {page && (
              <p className="mt-1 text-sm">
                <ExtLink href={page}>Open a page they already cite</ExtLink>
              </p>
            )}
            {last === m.domain && note?.text && (
              <p role="status" className={`mt-2 text-sm ${note.ok ? "" : "text-amber"}`}>
                {note.text} {note.ok && <QueueLink>Open the Queue.</QueueLink>}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}
