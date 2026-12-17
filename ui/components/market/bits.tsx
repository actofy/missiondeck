"use client";

import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { imgUrl, num } from "@/lib/format";
import { REDUCED_QUERY } from "@/lib/market";

export function useReducedMotion(): boolean {
  return useSyncExternalStore(
    (cb) => {
      const q = window.matchMedia(REDUCED_QUERY);
      q.addEventListener("change", cb);
      return () => q.removeEventListener("change", cb);
    },
    () => window.matchMedia(REDUCED_QUERY).matches,
    () => true, // the server draws the still version
  );
}

// A picture from a source: plain img, fixed size, no referrer; a grey block when there is none.
// A book's quiet colour, the same every time: its three-digit code picks the hue.
const bookHue = (code: string) => (Number(code) * 47) % 360;

export function Thumb({ src, alt = "", size, className = "", code }: { src: string | null | undefined; alt?: string; size: number | [number, number]; className?: string; code?: string | null }) {
  const [w, h] = Array.isArray(size) ? size : [size, size];
  const url = imgUrl(src);
  const box = { width: w, height: h };
  return url ? (
    // eslint-disable-next-line @next/next/no-img-element
    <img src={url} alt={alt} width={w} height={h} loading="lazy" decoding="async" referrerPolicy="no-referrer" style={box} className={`block shrink-0 bg-track object-cover ${className}`} />
  ) : code && /^\d{3}$/.test(code) ? (
    // No picture yet: the book's code on its own colour, never an empty box.
    <span aria-hidden="true" style={{ ...box, background: `hsl(${bookHue(code)} 28% 34%)`, fontSize: w < 30 ? 7 : w < 60 ? 11 : 16 }} className={`flex shrink-0 items-center justify-center font-mono font-semibold leading-none text-white/85 ${className}`}>
      {code}
    </span>
  ) : (
    <span aria-hidden="true" style={box} className={`block shrink-0 bg-track ${className}`} />
  );
}

// A whole number that counts up to its new value (still when motion is reduced).
export function Counter({ value }: { value: number }) {
  const reduced = useReducedMotion();
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    if (reduced || from.current === value) {
      from.current = value;
      const t = setTimeout(() => setShown(value), 0);
      return () => clearTimeout(t);
    }
    const start = performance.now();
    const a = from.current;
    let raf = 0;
    const step = (now: number) => {
      const k = Math.min(1, (now - start) / 700);
      const v = Math.round(a + (value - a) * (1 - Math.pow(1 - k, 3)));
      setShown(v);
      from.current = v;
      if (k < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [value, reduced]);
  return <>{num(shown)}</>;
}

export const Tag = ({ children, className = "" }: { children: React.ReactNode; className?: string }) => <span className={`tag ${className}`}>{children}</span>;

export const NODE_ICON: Record<string, React.ReactNode> = {
  source: (
    <>
      <ellipse cx="8" cy="4.5" rx="5" ry="2" />
      <path d="M3 4.5v7c0 1.1 2.2 2 5 2s5-.9 5-2v-7M3 8c0 1.1 2.2 2 5 2s5-.9 5-2" />
    </>
  ),
  rule: <path d="M2 3h12l-4.5 5.5V13l-3-1.5V8.5z" />,
  agent: <path d="M8 1.5l1.6 4.4 4.4 1.6-4.4 1.6L8 13.5 6.4 9.1 2 7.5l4.4-1.6z" />,
  store: (
    <>
      <path d="M2.5 5.5L8 3l5.5 2.5L8 8z" />
      <path d="M2.5 8.5L8 11l5.5-2.5M2.5 11.3L8 13.8l5.5-2.5" />
    </>
  ),
  person: (
    <>
      <circle cx="8" cy="5.2" r="2.6" />
      <path d="M2.8 13.5c.6-2.7 2.6-4 5.2-4s4.6 1.3 5.2 4" />
    </>
  ),
};

export function KindIcon({ kind, size = 16 }: { kind: string; size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
      {NODE_ICON[kind] ?? NODE_ICON.rule}
    </svg>
  );
}

// The Market's one heading style. A chapter (h2) opens each part of the screen; a sub-head (h3) names a block inside it.
export function ChapterHead({ id, eyebrow, title, blurb, children }: { id: string; eyebrow: string; title: React.ReactNode; blurb?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="flex min-w-0 flex-col gap-1.5">
        <span className="tag">{eyebrow}</span>
        <h2 id={id} className="font-display text-[clamp(22px,2.2vw,28px)] font-semibold leading-[1.15] tracking-[-0.015em]">{title}</h2>
        {blurb && <p className="reading text-sm text-muted">{blurb}</p>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2.5">{children}</div>}
    </div>
  );
}

export function SubHead({ id, eyebrow, title, children }: { id: string; eyebrow?: string; title: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
      <div className="flex min-w-0 flex-col gap-1">
        {eyebrow && <span className="tag">{eyebrow}</span>}
        <h3 id={id} className="font-display text-[17px] font-semibold leading-snug">{title}</h3>
      </div>
      {children}
    </div>
  );
}
