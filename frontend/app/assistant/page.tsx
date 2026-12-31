"use client";
import { useEffect, useRef, useState } from "react";
import Anna, { type Mood } from "@/components/Anna";
import { api, humanize, inr } from "@/lib/api";

// Every line here is asked in backend/tests/test_assistant.py, so Anna can answer whatever she suggests.
const EXAMPLES = [
  "How much did I spend on food this month?",
  "How much money have I transferred to friends?",
  "Who owes me money?",
  "How much did the flat cost this month?",
  "How much did I spend on Uber and Rapido?",
  "What are my upcoming recurring payments?",
  "How much can I spend this month if I want to save ₹15,000?",
];

const MOODS: Record<string, Mood> = { unknown: "confused", not_found: "confused", no_records: "curious", failed: "worried" };
const COUNTS = /count|year|level/;

/** The numbers an answer was built from, as a list a person can read. */
function Figures({ data }: { data: any }) {
  const show = (k: string, v: any) => typeof v === "number" ? (COUNTS.test(k) ? v : inr(v)) : String(v ?? "—");
  if (!Array.isArray(data)) return <ul className="lines">{Object.entries(data).filter(([k, v]) => k !== "level" && typeof v !== "object").map(([k, v]) =>
    <li key={k}><span>{humanize(k)}</span><span>{show(k, v)}</span></li>)}</ul>;
  return <ul className="lines">{data.map((row, i) => {
    const [[, name], ...rest] = Object.entries<any>(row);
    return <li key={i}><span>{name}</span><span>{rest.map(([k, v]) => `${humanize(k)} ${show(k, v)}`).join(", ")}</span></li>;
  })}</ul>;
}

type Turn = { q: string; a?: string; intent?: string; data?: any };

export default function Assistant() {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [q, setQ] = useState("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [turns]);
  async function ask(question: string) {
    if (!question.trim()) return;
    setQ("");
    setTurns((t) => [...t, { q: question }]);
    try {
      const r = await api("/assistant", { method: "POST", body: JSON.stringify({ question }) });
      setTurns((t) => t.map((x, i) => i === t.length - 1 ? { ...x, a: r.answer, intent: r.intent, data: r.data } : x));
    } catch (e: any) {
      setTurns((t) => t.map((x, i) => i === t.length - 1 ? { ...x, a: `That didn’t work: ${e.message}`, intent: "failed" } : x));
    }
  }
  return (
    <>
      {turns.length > 0 && <header className="page-head"><h1>Ask a question</h1></header>}
        <div className="stack" aria-live="polite">
          {turns.length === 0 && <div className="ask-start">
            <Anna mood="curious" size={128} />
            <h1>What do you want to know?</h1>
            <p className="sub">Answers are worked out from your own payments, never guessed.</p>
            <div className="chips">{EXAMPLES.map((e) => <button key={e} className="chip" onClick={() => ask(e)}>{e}</button>)}</div>
          </div>}
          {turns.map((t, i) => (
            <div key={i} className="stack" style={{ gap: 6 }}>
              <div className="bubble me" >{t.q}</div>
              <div className="turn"><Anna mood={t.a ? MOODS[t.intent ?? ""] ?? (i === turns.length - 1 ? "happy" : "calm") : "thinking"} size={40} body={false} /><div className="bubble bot">
                {t.a ?? "Thinking…"}
                {(t.intent === "unknown" || t.intent === "not_found") && <div className="chips">
                  {EXAMPLES.slice(0, 4).map((e) => <button key={e} className="chip" onClick={() => ask(e)}>{e}</button>)}</div>}
                {t.data && typeof t.data === "object" && t.intent !== "llm_fallback" && (!Array.isArray(t.data) || t.data.length > 0) &&
                  <details><summary>Show the figures behind this</summary><Figures data={t.data} /></details>}
              </div></div>
            </div>))}
          <div ref={end} className="chat-end" />
        </div>
        <form className="ask-bar" onSubmit={(e) => { e.preventDefault(); ask(q); }}>
          <input className="input grow" aria-label="Your question" autoComplete="off" placeholder="Ask about your money…" value={q} onChange={(e) => setQ(e.target.value)} />
          <button className="btn primary">Ask</button>
        </form>
    </>
  );
}
