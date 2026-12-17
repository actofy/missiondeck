"use client";

import { useEngine } from "@/lib/engine";
import type { ConnState, Connection } from "@/lib/types";
import { cap } from "@/lib/format";
import "../queue/design.css";
import { Section, SectionHead } from "../engine/parts";
import { nameOf } from "@/lib/runs";

// A shape and a word, so the state is never told by colour alone.
const MARK: Record<ConnState, { shape: string; text: string; cls: string }> = {
  live: { shape: "●", text: "Live", cls: "text-green" },
  idle: { shape: "○", text: "Idle", cls: "text-muted" },
  missing: { shape: "▲", text: "Missing", cls: "text-amber" },
  locked: { shape: "■", text: "Locked", cls: "text-muted" },
};

const KINDS = ["model", "local model", "tool", "key", "sign-in"];
const KIND_TITLE: Record<string, string> = { model: "Models", "local model": "Local models", tool: "Tools", key: "Keys (names only)", "sign-in": "Sign-ins" };

export default function Connections() {
  const list = useEngine().data.connections;
  const kinds = [...KINDS, ...[...new Set((list ?? []).map((c) => c.kind))].filter((k) => !KINDS.includes(k))];
  const missing = (list ?? []).filter((c) => c.state === "missing").length;
  return (
    <Section id="settings-connections" className="span-all">
      <SectionHead id="settings-connections-h" tag="connections" title="What the app uses to do its work, and whether it is ready." />
      {!list ? (
        <p className="rounded-xl border border-card-line bg-panel p-4 text-muted">The engine has not sent its connections yet.</p>
      ) : (
        <div className="qx" style={{ display: "grid", gap: 14 }}>
          <p className="muted" style={{ maxWidth: "75ch" }}>{missing ? `${missing} ${missing === 1 ? "is" : "are"} missing.` : "Nothing is missing."} Only the names of keys are shown, never the keys.</p>
          {kinds.map((k) => {
            const rows = list.filter((c) => c.kind === k);
            if (!rows.length) return null;
            return (
              <div key={k} style={{ display: "grid", gap: 8 }}>
                <h3 className="lab">{KIND_TITLE[k] ?? cap(k)} <span>{rows.length}</span></h3>
                <ul className="conns" style={{ gridTemplateColumns: "repeat(auto-fill,minmax(min(100%,260px),1fr))" }}>
                  {rows.map((c) => <Row key={c.id} c={c} />)}
                </ul>
              </div>
            );
          })}
        </div>
      )}
    </Section>
  );
}

function Row({ c }: { c: Connection }) {
  const m = MARK[c.state] ?? MARK.idle;
  return (
    <li className={`conn c-${c.state}`} style={{ gap: "3px 9px" }}>
      <span className="d" aria-hidden="true" />
      <span className="cn mono">{c.name}<i>{m.shape} {m.text}</i></span>
      <span className="cs" style={{ color: "var(--muted)" }}>{c.note}</span>
      {c.fix && c.state !== "live" && <span className="cs" style={{ color: "var(--amber)" }}>To fix: {c.fix}</span>}
      <span className="cs">{c.used_by.length ? `Used by ${c.used_by.map(nameOf).join(", ")}.` : "No template uses it yet."} · {c.check}</span>
    </li>
  );
}
