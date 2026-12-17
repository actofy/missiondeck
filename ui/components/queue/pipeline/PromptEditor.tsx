"use client";

import { useState } from "react";
import { useAction } from "@/lib/act-client";
import { NO_ID } from "@/lib/act";
import type { PromptPreview } from "@/lib/types";
import { useRead } from "./useRead";

// One named prompt as the engine resolves it now (Langfuse first, then the local copies), editable. Saving makes a new Langfuse version labeled
// production, so the next call of every card that sends this prompt uses it. Cards keep a receipt of the version each call used.
export default function PromptEditor({ name, app }: { name: string; app: string }) {
  const { data, error, reload } = useRead<PromptPreview>(`/api/engine/prompts/preview?app=${encodeURIComponent(app)}&name=${encodeURIComponent(name)}`);
  const [text, setText] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [sure, setSure] = useState(false);
  const { busy, note: msg, run } = useAction();
  if (error) return <p className="pl-note bad">{error}</p>;
  if (!data) return <p className="empty" role="status">Reading the prompt…</p>;
  const body = text ?? data.body;
  const changed = body.replace(/\r\n/g, "\n").trimEnd() !== data.body.trimEnd();
  const link = typeof data.version_url === "string" ? data.version_url : null;
  const save = async () => {
    const ok = await run("prompt", "prompt_save", NO_ID, { app, name, body, ...(note.trim() ? { note: note.trim() } : {}) },
      (d) => `Saved as Langfuse version ${String(d.version ?? "?")}, labeled production. The next call uses it.`);
    setSure(false);
    if (ok) {
      setText(null);
      setNote("");
      reload();
    }
  };
  return (
    <div className="pl-form">
      <p className="os">
        From <b>{data.source}</b>{data.version != null ? `, version ${data.version}` : ""}.{" "}
        {link && <a href={link} target="_blank" rel="noopener noreferrer">Open in Langfuse<span className="sr"> (opens in a new tab)</span></a>}
      </p>
      <label>
        <span className="sr">The prompt&apos;s text</span>
        <textarea className="prompt" value={body} spellCheck={false} onChange={(e) => { setText(e.target.value); setSure(false); }} aria-label={`Text of ${name}`} />
      </label>
      {changed && (
        <>
          <label>What changed (optional, saved with the version)
            <input type="text" value={note} maxLength={300} onChange={(e) => setNote(e.target.value)} />
          </label>
          {!sure ? (
            <div className="row">
              <button type="button" className="qbtn primary" onClick={() => setSure(true)} disabled={!!busy}>Save as a new version</button>
              <button type="button" className="qbtn ghost" onClick={() => setText(null)} disabled={!!busy}>Undo my changes</button>
            </div>
          ) : (
            <div className="row" role="group" aria-label="Confirm the new version">
              <span className="pl-note">Every card that sends this prompt uses the new wording from its next call. Save it?</span>
              <button type="button" className="qbtn primary" onClick={save} disabled={!!busy}>{busy ? "Saving…" : "Yes, save it"}</button>
              <button type="button" className="qbtn ghost" onClick={() => setSure(false)} disabled={!!busy}>Not yet</button>
            </div>
          )}
        </>
      )}
      <div role="status">{msg && <p className={`pl-note ${msg.ok ? "ok" : "bad"}`}>{msg.text}</p>}</div>
    </div>
  );
}
