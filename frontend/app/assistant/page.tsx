"use client";
import { useEffect, useRef, useState } from "react";
import { Card, PageHead } from "@/components/ui";
import { api } from "@/lib/api";

const EXAMPLES = [
  "How much did I spend on food in November?", "How much did I spend on Uber and Rapido?",
  "Which category has grown the most over the last three months?", "How much money have I transferred to friends?",
  "What are my upcoming recurring payments?", "How much can I spend this month if I want to save ₹15,000?",
];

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
      setTurns((t) => t.map((x, i) => i === t.length - 1 ? { ...x, a: `That didn’t work: ${e.message}` } : x));
    }
  }
  return (
    <>
      <PageHead title="Ask a question" sub="Answers are worked out from your own payments, never guessed." />
      <Card>
        <div className="stack" aria-live="polite">
          {turns.length === 0 && <div className="stack">
            <div className="muted">Try one of these</div>
            <div className="chips" style={{ marginTop: 0 }}>{EXAMPLES.map((e) => <button key={e} className="chip" style={{ textAlign: "left", borderRadius: 12, paddingBlock: 8 }} onClick={() => ask(e)}>{e}</button>)}</div>
          </div>}
          {turns.map((t, i) => (
            <div key={i} className="stack" style={{ gap: 6 }}>
              <div className="bubble me" style={{ maxWidth: "70%" }}>{t.q}</div>
              <div className="bubble bot" style={{ maxWidth: "85%" }}>
                {t.a ?? "Thinking…"}
                {t.intent && t.intent !== "unknown" && <details style={{ marginTop: 6 }}>
                  <summary className="muted" style={{ cursor: "pointer" }}>Show the figures behind this</summary>
                  <pre className="raw" style={{ marginTop: 6, maxHeight: 220, overflow: "auto" }}>{JSON.stringify(t.data, null, 2)}</pre>
                </details>}
              </div>
            </div>))}
          <div ref={end} />
        </div>
        <form className="row" style={{ marginTop: 16, flexWrap: "nowrap" }} onSubmit={(e) => { e.preventDefault(); ask(q); }}>
          <input className="input grow" aria-label="Your question" autoComplete="off" placeholder="Ask about your money…" value={q} onChange={(e) => setQ(e.target.value)} />
          <button className="btn primary">Ask</button>
        </form>
      </Card>
    </>
  );
}
