"use client";

import type { Stores } from "@/lib/stores";

export default function Answers({ d }: { d: Stores }) {
  return (
    <section className="sx-card" aria-labelledby="sx-ai-h">
      <h2 id="sx-ai-h">AI answers</h2>
      <p className="os">What assistants say when someone asks for an app like ours. {d.asked} asked, {d.named} name Demo.</p>
      {d.questions.length === 0 ? <p className="empty">No questions are set yet.</p> : (
        <div className="sx-scroll"><table>
          <thead><tr><th>Question</th><th>Assistant</th><th>Names Demo</th><th>From</th></tr></thead>
          <tbody>{d.questions.flatMap((q) => q.answers.length === 0
            ? [<tr key={q.id}><td>{q.text}</td><td colSpan={3} className="muted">Not asked yet</td></tr>]
            : q.answers.map((a, i) => <tr key={`${q.id}${i}`}><td>{q.text}</td><td>{a.engine}</td><td>{a.named === null ? "Unknown" : a.named ? "✓ Yes" : "✗ No"}</td><td>{a.source}</td></tr>))}</tbody>
        </table></div>
      )}
    </section>
  );
}
