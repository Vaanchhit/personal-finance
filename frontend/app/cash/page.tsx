"use client";
import { useEffect, useRef, useState } from "react";
import { Card, Loading, PageHead } from "@/components/ui";
import { api, fmtDate, humanize, inr, useApi } from "@/lib/api";

type Msg = { who: "me" | "bot"; text: string };

export default function Cash() {
  const { data, error, reload } = useApi<any>("/cash");
  const [text, setText] = useState("");
  const [desc, setDesc] = useState("");
  const [amount, setAmount] = useState("");
  const [chat, setChat] = useState<Msg[]>([]);
  const [chatIn, setChatIn] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [chat]);

  async function addText() {
    setErr(null);
    try { await api("/cash", { method: "POST", body: JSON.stringify(text ? { text } : { description: desc, amount: Number(amount) }) });
      setText(""); setDesc(""); setAmount(""); reload(); } catch (e: any) { setErr(e.message); }
  }
  async function remind() {
    const r = await api("/cash/reminders/send", { method: "POST" });
    setChat((c) => [...c, { who: "bot", text: r.message }]); reload();
  }
  async function send() {
    if (!chatIn.trim()) return;
    const t = chatIn; setChatIn("");
    setChat((c) => [...c, { who: "me", text: t }]);
    const r = await api("/cash/chat", { method: "POST", body: JSON.stringify({ text: t }) });
    setChat((c) => [...c, { who: "bot", text: r.reply }]); reload();
  }
  if (!data) return <><PageHead title="Cash" /><Loading error={error} /></>;
  const r = data.reminders;
  return (
    <>
      <PageHead title="Cash" sub="Cash leaves gaps in an automated ledger. Report it here or over WhatsApp. No reply is never taken to mean no spend." />
      <div className="grid g3" style={{ marginBottom: 16 }}>
        <div className="card stat"><div className="label">Withdrawn this month</div><div className="value">{inr(data.month.withdrawn)}</div></div>
        <div className="card stat"><div className="label">Reported spend this month</div><div className="value">{inr(data.month.reported)}</div></div>
        <div className="card stat"><div className="label">Not yet accounted for</div><div className="value">{inr(data.month.unaccounted)}</div>
          <div className="delta">withdrawn but not reported — unknown, not zero</div></div>
      </div>
      <div className="grid g2" style={{ marginBottom: 16, alignItems: "start" }}>
        <Card title="Add cash spending">
          <div className="stack">
            <label className="field">Type it naturally
              <input className="input" placeholder="₹80 auto, ₹150 lunch and ₹40 chai" value={text} onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && addText()} /></label>
            <div className="muted" style={{ fontSize: 12 }}>or one item:</div>
            <div className="row"><input className="input" placeholder="Description" value={desc} onChange={(e) => setDesc(e.target.value)} style={{ flex: 1 }} />
              <input className="input" type="number" placeholder="₹" value={amount} onChange={(e) => setAmount(e.target.value)} style={{ width: 100 }} /></div>
            {err && <div className="error">{err}</div>}
            <div><button className="btn primary" onClick={addText} disabled={!text && !(desc && amount)}>Record</button></div>
          </div>
        </Card>
        <Card title="WhatsApp check-in" extra={<span className="muted">{r.whatsapp_configured ? "Connected" : "Simulator (WhatsApp not configured)"}</span>}>
          <div className="chat">
            {chat.length === 0 && <div className="muted" style={{ fontSize: 13 }}>Send a check-in to see the conversation the user gets on WhatsApp.</div>}
            {chat.map((m, i) => <div key={i} className={`bubble ${m.who}`}>{m.text}</div>)}
            <div ref={end} />
          </div>
          <div className="row" style={{ marginTop: 10 }}>
            <input className="input" style={{ flex: 1 }} placeholder="Reply as the user…" value={chatIn} onChange={(e) => setChatIn(e.target.value)} onKeyDown={(e) => e.key === "Enter" && send()} />
            <button className="btn" onClick={send}>Send</button><button className="btn" onClick={remind}>Send check-in</button>
          </div>
          <div className="sub" style={{ marginTop: 10 }}>Reminder interval: <b>{r.interval_days} days</b> (adapts to how often you actually report) · next due {fmtDate(r.next_due_at, true)}</div>
        </Card>
      </div>
      <div className="grid g2" style={{ alignItems: "start" }}>
        <Card title="Cash entries" flush>
          {data.entries.length === 0 ? <div className="empty">No cash entries yet.</div> :
            <table><thead><tr><th>Date</th><th>Item</th><th>Category</th><th>Via</th><th className="num">Amount</th></tr></thead>
              <tbody>{data.entries.map((e: any) => <tr key={e.id}><td className="muted">{fmtDate(e.spent_on)}</td><td>{e.description}</td>
                <td>{e.category}</td><td className="muted">{humanize(e.channel)}</td><td className="num">{inr(e.amount, true)}</td></tr>)}</tbody></table>}
        </Card>
        <Card title="Check-in history" flush>
          {r.history.length === 0 ? <div className="empty">No check-ins yet.</div> :
            <table><thead><tr><th>Sent</th><th>Outcome</th><th className="num">Items</th><th className="num">Interval</th></tr></thead>
              <tbody>{r.history.map((h: any, i: number) => <tr key={i}><td>{fmtDate(h.sent_at, true)}</td>
                <td><span className={`badge ${h.status === "completed" ? "good" : h.status === "no_response" ? "warn" : ""}`}>
                  {h.status === "no_response" ? "No response — spend unknown" : humanize(h.status)}</span></td>
                <td className="num">{h.entries_recorded}</td><td className="num">{h.interval_days}d</td></tr>)}</tbody></table>}
        </Card>
      </div>
    </>
  );
}
