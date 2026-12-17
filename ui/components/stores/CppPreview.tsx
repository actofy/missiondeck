"use client";

import { useEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent } from "react";
import { frameDuration, nextFrame, type CppImage } from "@/lib/cpp";

type Item = CppImage & { label?: string };

export default function CppPreview({ items, index, title, motion, transparent, onClose }: {
  items: Item[]; index: number; title: string; motion: boolean; transparent: boolean; onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const image = useRef<HTMLImageElement>(null);
  const [at, setAt] = useState(index);
  const [playing, setPlaying] = useState(false);
  const reduced = useReducedMotion();
  const current = items[Math.min(at, Math.max(items.length - 1, 0))];

  useEffect(() => {
    const node = dialog.current;
    if (!node || node.open) return;
    node.showModal();
  }, []);
  useEffect(() => {
    const onHide = () => { if (document.hidden) setPlaying(false); };
    document.addEventListener("visibilitychange", onHide);
    return () => document.removeEventListener("visibilitychange", onHide);
  }, []);
  useEffect(() => {
    if (!playing || !current) return;
    const timer = window.setTimeout(() => setAt((value) => nextFrame(value, items.length)), frameDuration(current));
    return () => window.clearTimeout(timer);
  }, [playing, at, current, items.length]);
  useEffect(() => {
    if (!playing || reduced) return;
    image.current?.animate([{ opacity: 0.35 }, { opacity: 1 }], { duration: 220, easing: "ease-out" });
  }, [at, playing, reduced]);

  if (!current) return null;
  const step = (next: number) => { setPlaying(false); setAt(next); };
  const onKey = (event: KeyboardEvent) => {
    if (event.key === "ArrowRight" && at < items.length - 1) { event.preventDefault(); step(at + 1); }
    if (event.key === "ArrowLeft" && at > 0) { event.preventDefault(); step(at - 1); }
  };

  return (
    <dialog ref={dialog} className={`cpp-modal${transparent ? " is-transparent" : ""}`} aria-labelledby="cpp-preview-title" onClose={onClose} onKeyDown={onKey}>
      <div className="cpp-modal-bar">
        <div>
          <h2 id="cpp-preview-title">{title}</h2>
          <p>{current.label || "Design screen"} · {current.dimensions.join(" × ")}{current.transparent ? " · transparent PNG" : motion ? " · concept frame" : " · original"}</p>
        </div>
        <button type="button" className="qbtn" autoFocus onClick={() => dialog.current?.close()}>Close</button>
      </div>
      <div className={`cpp-modal-stage${transparent ? " checkerboard" : ""}`}>
        {/* Original design bytes. next/image would recompress them. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img ref={image} src={current.url} alt={current.label || title} width={current.dimensions[0]} height={current.dimensions[1]} />
      </div>
      <div className="cpp-modal-controls">
        <button type="button" className="qbtn" disabled={at === 0} onClick={() => step(at - 1)}>Previous</button>
        <button type="button" className="qbtn" disabled={at >= items.length - 1} onClick={() => step(at + 1)}>Next</button>
        {motion && items.length > 1 && (
          <button type="button" className="qbtn" aria-pressed={playing} onClick={() => setPlaying((value) => !value)}>{playing ? "Pause" : "Play"}</button>
        )}
        {motion && items.length > 1 && (
          <button type="button" className="qbtn" onClick={() => { setAt(0); setPlaying(true); }}>Replay</button>
        )}
        <span aria-live="polite">{at + 1} / {items.length}</span>
        <a className="qbtn" href={current.download}>Download</a>
      </div>
    </dialog>
  );
}

function useReducedMotion(): boolean {
  return useSyncExternalStore(
    (notify) => {
      const query = window.matchMedia("(prefers-reduced-motion: reduce)");
      query.addEventListener("change", notify);
      return () => query.removeEventListener("change", notify);
    },
    () => window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    () => false,
  );
}
