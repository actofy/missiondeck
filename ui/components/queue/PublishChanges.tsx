import type { PublishChanges } from "@/lib/types";

/** A CPP publish card's Task details: one line per page that changes, then what stays. */
export default function PublishChangesView({ changes }: { changes: PublishChanges }) {
  const { pages = [], screens = [], skipped = [], kept } = changes;
  if (!pages.length) return null;
  return (
    <section className="pub-changes" aria-label="What will be published">
      <h3>What will be published ({pages.length} {pages.length === 1 ? "page" : "pages"})</h3>
      <ol>
        {pages.map((p) => (
          <li key={p.name}><b>{p.name}</b>: {p.change} <span className="sub">({p.screens})</span></li>
        ))}
      </ol>
      {kept && <p className="sub">{kept}</p>}
      {screens.length > 0 && (
        <details><summary>Screens in each design</summary>
          <ul>{screens.map((s) => <li key={s.design}><b>{s.design}</b>: {s.labels.join(" · ")}</li>)}</ul>
        </details>
      )}
      {skipped.length > 0 && (
        <details><summary>Not changed ({skipped.length})</summary>
          <ul>{skipped.map((s) => <li key={s.name}><b>{s.name}</b>: {s.why}</li>)}</ul>
        </details>
      )}
    </section>
  );
}
