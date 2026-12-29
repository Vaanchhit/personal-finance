"use client";
import { useEffect, useRef, useState } from "react";

/** Anna, the mascot: a coin with the wavy edge of India's old one-anna piece.
 *  Marigold is Anna's colour. When something on screen is marigold, Anna is saying it.
 *  She watches the pointer, smiles when it reaches her, and reacts when tapped. */
export type Mood = "calm" | "happy" | "proud" | "curious" | "confused" | "surprised" | "worried" | "thinking" | "asleep"
  | "wink" | "love" | "dizzy";

const point = (a: number, r: number) => `${(60 + r * Math.cos(a)).toFixed(1)} ${(56 + r * Math.sin(a)).toFixed(1)}`;
const EDGE = `M${Array.from({ length: 144 }, (_, i) => { const a = (i / 144) * 2 * Math.PI; return point(a, 45 + 2.6 * Math.cos(12 * a)); }).join("L")}Z`;

const heart = (x: number, y: number) => `M${x} ${y}c-7.500-5-8.500-9-6-11.500 2-2 5-1 6 1.500 1-2.500 4-3.500 6-1.500 2.500 2.500 1.500 6.500-6 11.500z`;
const CLOSED: Partial<Record<Mood, string>> = {
  happy: "M37 53q6-9 12 0M71 53q6-9 12 0", proud: "M37 53q6-9 12 0M71 53q6-9 12 0", asleep: "M37 52q6 6 12 0M71 52q6 6 12 0",
  dizzy: "M38 46l10 10M48 46l-10 10M72 46l10 10M82 46l-10 10",
};
/** Radius of each open eye: a raised brow or a surprise makes them grow. */
const SIZE: Partial<Record<Mood, [number, number]>> = { curious: [5.4, 7], surprised: [7.6, 7.6], confused: [6.6, 4.6] };

const Eyes = ({ mood }: { mood: Mood }) => {
  if (CLOSED[mood]) return <path d={CLOSED[mood]} className="a-line" />;
  if (mood === "love") return <path d={heart(43, 59) + heart(77, 59)} className="a-heart" />;
  const [l, r] = SIZE[mood] ?? [5.4, 5.4], up = mood === "thinking" ? -1.5 : 0;
  const eye = (x: number, w: number) => <g key={x}><ellipse cx={x} cy="51" rx={w} ry={w * 1.33} />
    <circle cx={x + 2} cy={48 + up} r="1.9" className="a-glint" /></g>;
  return <g className="a-blink">{eye(43, l)}{mood === "wink" ? <path d="M71 53q6-7 12 0" className="a-line" /> : eye(77, r)}</g>;
};
const SMILE = "M49 64q11 14 22 0z";
const MOUTH: Record<Mood, string> = {
  calm: "M52 66q8 6 16 0", happy: SMILE, proud: "M50 65q10 8 20 0", love: SMILE, wink: "M51 65q9 9 18-1",
  curious: "M55 66q7 4 12-2", confused: "M52 69q4-5 8-1t8-2", surprised: "M56 69a4 5 0 1 0 8 0 4 5 0 1 0-8 0z",
  worried: "M51 70q4.500-6 9-1t9-1", dizzy: "M50 69q3.300-5 6.600 0t6.600 0 6.600 0", asleep: "M56 67q4 3 8 0", thinking: "M54 68h11",
};
const FILLED = new Set<Mood>(["happy", "love", "surprised"]);
const BROWS: Partial<Record<Mood, string>> = {
  curious: "M70 38q7-5 14-1", confused: "M36 38q7-4 13 0M71 43l13-2", surprised: "M36 36q7-5 14-1M70 35q7-4 14 1",
  worried: "M36 42l11-5M84 42l-11-5", thinking: "M70 38q7-4 13 0",
};
const DOWN = "M17 64Q5 68 6 80M103 64q12 4 11 16", UP = "M17 60Q4 52 6 38M103 60q13-8 11-22";
const ARMS: Partial<Record<Mood, string>> = {
  happy: UP, love: UP, surprised: "M17 62Q3 62 3 48M103 62q14 0 14-14", proud: "M18 66Q1 70 7 82q5 6 16-1M102 66q17 4 11 16-5 6-16-1",
  curious: "M17 64Q5 68 6 80M100 72q8 4 3 10-8 4-20-2", thinking: "M17 64Q5 68 6 80M103 70q9 10-3 15-14 4-26-8",
  confused: "M17 66Q2 66 4 54M103 66q15 0 13-12", wink: "M17 64Q5 68 6 80M103 60q13-8 11-22", dizzy: "M17 62Q2 58 2 70M103 62q15-4 15 8",
};
const EXTRAS: Partial<Record<Mood, string>> = {
  asleep: "M97 22h9l-9 10h9M110 8h6l-6 7h6", confused: "M103 16q0-7 6-7t6 6q0 4-6 6v4M109 31v.1",
  proud: "M12 16v10M7 21h10M108 12v12M102 18h12", dizzy: "M22 12q8-8 16 0M82 12q8-8 16 0", surprised: "M12 22l-6-5M108 22l6-5",
};

/* One pointer listener for every Anna on the page. Each turns to face the pointer through two CSS variables. */
const watching = new Set<SVGSVGElement>();
let frame = 0, back = 0;
const face = (el: SVGSVGElement, x: number, y: number) => { el.style.setProperty("--lx", x.toFixed(2)); el.style.setProperty("--ly", y.toFixed(2)); };
const forward = () => watching.forEach((el) => face(el, 0, 0));
function look(e: PointerEvent) {
  cancelAnimationFrame(frame);
  frame = requestAnimationFrame(() => watching.forEach((el) => {
    const r = el.getBoundingClientRect();
    if (!r.width || r.bottom < 0 || r.top > innerHeight) return;
    const dx = e.clientX - r.left - r.width / 2, dy = e.clientY - r.top - r.height * 0.42, d = Math.hypot(dx, dy) || 1;
    const pull = Math.min(1, d / 140) / d;
    face(el, dx * pull, dy * pull);
  }));
  clearTimeout(back);
  if (e.pointerType !== "mouse") back = window.setTimeout(forward, 1600);      // a tap is a glance, not a stare
}
function watch(el: SVGSVGElement) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return () => {};
  if (!watching.size) {
    addEventListener("pointermove", look, { passive: true }); addEventListener("pointerdown", look, { passive: true });
    document.documentElement.addEventListener("pointerleave", forward);
  }
  watching.add(el);
  return () => {
    watching.delete(el);
    if (watching.size) return;
    removeEventListener("pointermove", look); removeEventListener("pointerdown", look);
    document.documentElement.removeEventListener("pointerleave", forward);
  };
}

const TAPS: Mood[] = ["wink", "love", "surprised", "happy"];

export default function Anna({ mood = "calm", size = 96, body = true, className = "", label }:
  { mood?: Mood; size?: number; body?: boolean; className?: string; label?: string }) {
  const ref = useRef<SVGSVGElement>(null), timer = useRef(0), taps = useRef<number[]>([]);
  const [reaction, setReaction] = useState<Mood | null>(null);
  useEffect(() => { const stop = ref.current ? watch(ref.current) : undefined; return () => { stop?.(); clearTimeout(timer.current); }; }, []);
  useEffect(() => { setReaction(null); }, [mood]);           // what she has to say comes before play
  const react = (m: Mood, ms: number) => { clearTimeout(timer.current); setReaction(m); timer.current = window.setTimeout(() => setReaction(null), ms); };
  const busy = mood === "thinking";
  function tap() {
    if (busy) return;
    const now = Date.now();
    taps.current = [...taps.current.filter((t) => now - t < 2500), now];
    if (taps.current.length >= 5) { taps.current = []; return react("dizzy", 2600); }
    react(mood === "asleep" && !reaction ? "surprised" : TAPS[(taps.current.length - 1) % TAPS.length], 1500);
  }
  const m = reaction ?? mood;
  return (
    <svg ref={ref} className={`anna ${m} ${className}`} width={size} height={body ? size * 1.1 : size} viewBox={body ? "0 0 120 132" : "8 4 104 104"}
      onPointerEnter={(e) => { if (e.pointerType === "mouse" && !busy && !reaction) react(mood === "asleep" ? "surprised" : "happy", 1300); }}
      onPointerDown={tap} role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {body && <g className="a-limbs"><path d="M49 99v17h-7M71 99v17h7" /><path d={ARMS[m] ?? DOWN} /></g>}
      <g className="a-coin">
        <path d={EDGE} className="a-rim" />
        <circle cx="60" cy="56" r="37.5" className="a-face" />
        <g className="a-ink">
          <g className="a-gaze"><Eyes mood={m} />{BROWS[m] && <path d={BROWS[m]} className="a-line thin" />}</g>
          <path d={MOUTH[m]} className={`a-turn ${FILLED.has(m) ? "" : "a-line"}`} /></g>
        <g className="a-turn"><ellipse cx="33" cy="63" rx="4.5" ry="3" className="a-cheek" /><ellipse cx="87" cy="63" rx="4.5" ry="3" className="a-cheek" /></g>
      </g>
      {body && EXTRAS[m] && <path d={EXTRAS[m]} className="a-z" />}
    </svg>
  );
}
