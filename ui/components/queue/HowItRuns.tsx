"use client";

import { useMemo, useState } from "react";
import { useAction } from "@/lib/act-client";
import { useEngine } from "@/lib/engine";
import { changeWords, changed } from "@/lib/runs";
import type { Card, RunSettings } from "@/lib/types";
import RunControls, { type Shape } from "./RunControls";

// The card's own template gives the step and model lists. Without one the card runs on the defaults, read-only.
function shapeOf(card: Card, templates: ReturnType<typeof useEngine>["data"]["templates"]): Shape {
  const t = card.template ? templates?.find((x) => x.id === card.template) : undefined;
  return t ?? { askable: [], roles: [], model_choices: [] };
}

// "How it runs" on a waiting card: the same controls as the template. The price and the checks sit in the bar below, beside the Yes.
export default function HowItRuns({ card, onDone }: { card: Card; onDone: (t: string) => void }) {
  const { data } = useEngine();
  const run = card.run as RunSettings;
  const shape = useMemo(() => shapeOf(card, data.templates), [card, data.templates]);
  const [v, setV] = useState<RunSettings>(run);
  const { busy, note, run: send } = useAction({ onDone });
  const diff = changed(run, v);
  const dirty = Object.keys(diff).length > 0;
  const readOnly = !card.template;
  return (
    <div style={{ display: "grid", gap: 10 }}>
      <RunControls id={`plan-${card.id}`} value={v} shape={shape} onChange={setV} disabled={!!busy || readOnly} title={`How it runs${card.template_version ? ` · template v${card.template_version}` : ""}`} />
      {readOnly && <p className="os">This card was made before templates had settings; it runs on the defaults.</p>}
      {dirty && (
        <div className="box">
          <ul className="ul">{changeWords(run, v).map((w, i) => <li key={i}>{w}</li>)}</ul>
          <p className="os">Saving changes this card, so the Yes reads the new plan. Nothing runs until you say Yes. The quote below is for the saved plan.</p>
          <div className="row">
            <button type="button" className="qbtn primary" disabled={!!busy} onClick={() => send("plan", "plan_set", card.id, { run: diff }, () => "Plan saved. Read the card once more, then approve it.")}>Save the plan</button>
            <button type="button" className="qbtn" disabled={!!busy} onClick={() => setV(run)}>Undo changes</button>
          </div>
        </div>
      )}
      {note && !note.ok && <p role="alert" className="err">{note.text}</p>}
    </div>
  );
}
