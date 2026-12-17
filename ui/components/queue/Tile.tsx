import type { Card } from "@/lib/types";
import { tileFacts } from "@/lib/tile";

// A pushpin: outlined when the card is not pinned, filled when it is.
export const PinIcon = ({ on = false }: { on?: boolean }) => (
  <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill={on ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round">
    <path d="M10.2 1.8l4 4-1.6.6-2.4 2.4.2 3-1.2 1.2-2.6-2.6L3 14l-.6-.6 3.6-3.6L3.4 7.2 4.6 6l3 .2 2.4-2.4z" />
  </svg>
);

// One card on the board: where it came from, what it is, why it sits here, and how far it got. The pin beside it keeps it at the top of its column.
export default function Tile({ card, selected, onSelect, onPin }: { card: Card; selected: boolean; onSelect: (id: string) => void; onPin?: (id: string, on: boolean) => void }) {
  const f = tileFacts(card);
  const pinned = !!card.pinned_at;
  return (
    <div className="qtile" data-pinned={pinned || undefined}>
      <button type="button" id={card.id} className="qcard" aria-haspopup="dialog" aria-pressed={selected} onClick={() => onSelect(card.id)}>
        <span className="qc-top">
          {f.from && <span className="qc-from" title={`Made from ${f.from}`}>{f.from}</span>}
          <span className="lane">{f.lane}</span>
          {f.template && <span className="qc-tpl" title={`Template: ${f.template}`}>{f.template}</span>}
        </span>
        <span className="qc-title">{f.title}</span>
        {f.chips.length > 0 && (
          <span className="qc-chips">
            {f.chips.map((c) => (
              <span key={c.k} className="qc-chip" title={`${c.k}: ${c.v}`}><i>{c.k}</i> {c.v}</span>
            ))}
          </span>
        )}
        {f.note && <span className={f.attention ? "qc-note need" : "qc-note"} title={f.note}>{f.note}</span>}
        {(f.steps || f.cost || f.age) && (
          <span className="qc-foot">
            {f.steps && (
              <span className="qc-steps" aria-label={`${f.steps.done} of ${f.steps.total} steps done`}>
                <span className="qc-bar" aria-hidden><span style={{ width: `${(f.steps.done / f.steps.total) * 100}%` }} /></span>
                {f.steps.done}/{f.steps.total}
              </span>
            )}
            {f.cost && <span className="num">{f.cost}</span>}
            {f.age && <span className="qc-age">{f.age}</span>}
          </span>
        )}
      </button>
      {onPin && (
        <button type="button" className="qc-pin" aria-pressed={pinned} aria-label={`${pinned ? "Unpin" : "Pin"} “${f.title}”`}
          title={pinned ? "Pinned to the top of this column. Click to unpin." : "Pin to the top of this column"} onClick={() => onPin(card.id, !pinned)}>
          <PinIcon on={pinned} />
        </button>
      )}
    </div>
  );
}
