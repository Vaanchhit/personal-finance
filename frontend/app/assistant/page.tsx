"use client";
import { useEffect, useRef, useState } from "react";
import { Card, PageHead } from "@/components/ui";
import { api, humanize } from "@/lib/api";

const EXAMPLES = [
  "How much did I spend on food in November?", "How much did I spend on Uber and Rapido?",
  "Which category has grown the most over the last three months?", "How much money have I transferred to Rahul?",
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
      setTurns((t) => t.map((x, i) => i === t.length - 1 ? { ...x, a: `Error: ${e.message}` } : x));
    }
  }
  return (
    <>
      <PageHead title="AI Assistant" sub="Answers are computed from your ledger with explicit queries — never estimated from transaction text." />
      <Card>
        <div className="stack" style={{ minHeight: 320 }}>
          {turns.length === 0 && <div className="stack">
            <div className="muted">Try one of these:</div>
            <div className="row">{EXAMPLES.map((e) => <button key={e} className="btn small" onClick={() => ask(e)}>{e}</button>)}</div>
          </div>}
          {turns.map((t, i) => (
            <div key={i} className="stack" style={{ gap: 6 }}>
              <div className="bubble me" style={{ maxWidth: "70%" }}>{t.q}</div>
              <div className="bubble bot" style={{ maxWidth: "85%" }}>
                {t.a ?? "Thinking…"}
                {t.intent && t.intent !== "unknown" && <details style={{ marginTop: 6 }}>
                  <summary className="muted" style={{ fontSize: 12, cursor: "pointer" }}>Query: {humanize(t.intent)} — show data</summary>
                  <pre className="raw" style={{ marginTop: 6, maxHeight: 220, overflow: "auto" }}>{JSON.stringify(t.data, null, 2)}</pre>
                </details>}
              </div>
            </div>))}
          <div ref={end} />
        </div>
        <div className="row" style={{ marginTop: 14 }}>
          <input className="input" style={{ flex: 1 }} placeholder="Ask about your money…" value={q}
            onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => e.key === "Enter" && ask(q)} />
          <button className="btn primary" onClick={() => ask(q)}>Ask</button>
        </div>
      </Card>
    </>
  );
}
