"use client";

import { useState } from "react";
import { CppGate, useCppLibrary } from "./CppGate";
import CppPreview from "./CppPreview";
import type { CppMascot } from "@/lib/cpp";

export default function MascotLibrary({ app }: { app: string }) {
  const { state, error } = useCppLibrary(app);
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="cpp">
      <CppGate app={app} state={state} error={error}>{(ready) => {
        const library = ready.mascot_library;
        if (!library || library.assets.length === 0) return <p className="cpp-empty" role="status">The mascot originals have not been registered yet.</p>;
        const preview = open === null ? null : library.assets[open];
        return (
          <>
            <header className="cpp-head">
              <div>
                <p className="cpp-kicker">One character. A purpose for every pose.</p>
                <h2>Mascot library</h2>
                <p>The original Demo guides, saved here and ready to reuse. These are design assets. Native implementation is pending.</p>
              </div>
              <a className="qbtn primary" href={library.download_all} download="demo-mascot-library.zip">Download all 6</a>
            </header>
            <p className="cpp-count"><span className="cpp-badge">6 original poses</span> Transparent PNGs · saved locally</p>
            <div className="cpp-mascots">
              {library.assets.map((item, index) => <Card key={item.pose} item={item} onOpen={() => setOpen(index)} />)}
            </div>
            <section className="cpp-guidance">
              <h3>A guide, with room to learn.</h3>
              <ul>{(library.guidance || []).map((line) => <li key={line}>{line}</li>)}</ul>
            </section>
            <p className="cpp-footnote">The download contains these six PNGs, a role mapping and the prompt reference. It does not include the CPP kit or other workspace files. Original bytes and transparency are unchanged.</p>
            {preview && <CppPreview items={library.assets} index={open || 0} title="Mascot library" motion={false} transparent onClose={() => setOpen(null)} />}
          </>
        );
      }}</CppGate>
    </div>
  );
}

function Card({ item, onOpen }: { item: CppMascot; onOpen: () => void }) {
  const [broken, setBroken] = useState(false);
  return (
    <article className="cpp-mascot">
      <button type="button" className="checkerboard" aria-label={`Preview ${item.label} mascot`} onClick={onOpen}>
        {broken ? <span role="img" aria-label={`${item.label} unavailable`}>Image unavailable</span> : (
          // eslint-disable-next-line @next/next/no-img-element -- original transparent PNG bytes
          <img src={item.url} alt={`Demo mascot: ${item.label} pose`} width={item.dimensions[0]} height={item.dimensions[1]} loading="lazy" decoding="async" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
        )}
      </button>
      <div>
        <h3>{item.label}</h3>
        <span className="cpp-badge">{item.role}</span>
        <p>{item.purpose}</p>
        <small>{item.dimensions.join(" × ")} · PNG · transparent</small>
        <div className="cpp-mascot-actions">
          <button type="button" className="qbtn" onClick={onOpen}>Preview</button>
          <a className="qbtn" href={item.download} download={`demo-mascot-${item.pose}.png`}>Original PNG</a>
        </div>
      </div>
    </article>
  );
}
