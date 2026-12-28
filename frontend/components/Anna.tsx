/** Anna, the mascot: a coin with the wavy edge of India's old one-anna piece.
 *  Marigold is Anna's colour. When something on screen is marigold, Anna is saying it. */
export type Mood = "calm" | "happy" | "curious" | "worried" | "asleep" | "thinking";

const point = (a: number, r: number) => `${(60 + r * Math.cos(a)).toFixed(1)} ${(56 + r * Math.sin(a)).toFixed(1)}`;
const EDGE = `M${Array.from({ length: 144 }, (_, i) => { const a = (i / 144) * 2 * Math.PI; return point(a, 45 + 2.6 * Math.cos(12 * a)); }).join("L")}Z`;

const Eyes = ({ mood }: { mood: Mood }) => {
  if (mood === "happy") return <path d="M37 53q6-9 12 0M71 53q6-9 12 0" className="a-line" />;
  if (mood === "asleep") return <path d="M37 52q6 6 12 0M71 52q6 6 12 0" className="a-line" />;
  const up = mood === "thinking" ? -3 : 0, big = mood === "curious" ? 1.6 : 0;
  return <g className="a-blink">
    <ellipse cx="43" cy="51" rx="5.4" ry="7.2" /><ellipse cx="77" cy="51" rx={5.4 + big} ry={7.2 + big} />
    <circle cx="45" cy={48 + up} r="1.9" className="a-glint" /><circle cx="79" cy={48 + up} r="1.9" className="a-glint" /></g>;
};
const MOUTH: Record<Mood, string> = {
  calm: "M52 66q8 6 16 0", happy: "M49 64q11 14 22 0z", curious: "M55 66q7 4 12-2",
  worried: "M51 70q4.5-6 9-1t9-1", asleep: "M56 67q4 3 8 0", thinking: "M54 68h11",
};
const BROWS: Partial<Record<Mood, string>> = { curious: "M70 38q7-5 14-1", worried: "M36 42l11-5M84 42l-11-5" };

export default function Anna({ mood = "calm", size = 96, body = true, className = "", label }:
  { mood?: Mood; size?: number; body?: boolean; className?: string; label?: string }) {
  return (
    <svg className={`anna ${mood} ${className}`} width={size} height={body ? size * 1.1 : size} viewBox={body ? "0 0 120 132" : "8 4 104 104"}
      role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {body && <g className="a-limbs"><path d="M49 99v17h-7M71 99v17h7" />
        <path d={mood === "happy" ? "M17 60Q4 52 6 38M103 60q13-8 11-22" : mood === "curious" ? "M17 64Q5 68 6 80M100 72q8 4 3 10-8 4-20-2" : "M17 64Q5 68 6 80M103 64q12 4 11 16"} /></g>}
      <g className="a-coin">
        <path d={EDGE} className="a-rim" />
        <circle cx="60" cy="56" r="37.5" className="a-face" />
        <g className="a-ink"><Eyes mood={mood} /><path d={MOUTH[mood]} className={mood === "happy" ? "" : "a-line"} />
          {BROWS[mood] && <path d={BROWS[mood]} className="a-line thin" />}</g>
        <ellipse cx="33" cy="63" rx="4.5" ry="3" className="a-cheek" /><ellipse cx="87" cy="63" rx="4.5" ry="3" className="a-cheek" />
      </g>
      {mood === "asleep" && <path d="M97 22h9l-9 10h9M110 8h6l-6 7h6" className="a-z" />}
    </svg>
  );
}
