"use client";

import { useEffect, useState, type RefObject } from "react";

export default function StageScrollButtons({ board }: { board: RefObject<HTMLDivElement | null> }) {
  const [edges, setEdges] = useState({ back: false, next: false });

  useEffect(() => {
    const el = board.current;
    if (!el) return;
    const measure = () => {
      const back = el.scrollLeft > 1;
      const next = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
      setEdges(old => old.back === back && old.next === next ? old : { back, next });
    };
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    if (el.firstElementChild) observer.observe(el.firstElementChild);
    el.addEventListener("scroll", measure, { passive: true });
    return () => {
      observer.disconnect();
      el.removeEventListener("scroll", measure);
    };
  }, [board]);

  const move = (direction: number) => {
    const el = board.current;
    if (!el || el.children.length < 2) return;
    const stride = el.children[1].getBoundingClientRect().left - el.children[0].getBoundingClientRect().left;
    el.scrollBy({ left: direction * stride, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
  };

  if (!edges.back && !edges.next) return null;
  return (
    <div className="stage-arrows" role="group" aria-label="Scroll workflow stages">
      <button type="button" aria-label="Previous stage" aria-controls="queue-stages" disabled={!edges.back} onClick={() => move(-1)}>←</button>
      <button type="button" aria-label="Next stage" aria-controls="queue-stages" disabled={!edges.next} onClick={() => move(1)}>→</button>
    </div>
  );
}
