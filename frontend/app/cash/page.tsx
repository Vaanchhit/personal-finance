"use client";
import { useEffect, useRef, useState } from "react";
import { Card, Facts, Loading, More, PageHead } from "@/components/ui";
import { api, fmtDate, humanize, inr, ledgerChanged, useApi } from "@/lib/api";

type Msg = { who: "me" | "bot"; text: string };

export default function Cash() {
  const { data, error, reload } = useApi<any>("/cash");
  const [text, setText] = useState("");
  const [chat, setChat] = useState<Msg[]>([]);
  const [chatIn, setChatIn] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [chat]);

  async function add(e: React.FormEvent) {
    e.preventDefault(); setErr(null);
    try { await api("/cash", { method: "POST", body: JSON.stringify({ text }) }); setText(""); reload(); ledgerChanged(); }
    catch (e: any) { setErr(e.message); }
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
      <PageHead title="Cash" sub="Your bank can’t see what you spend in cash, so jot it down here." />
      <div className="page">
        <Card>
          <form className="stack" onSubmit={add}>
            <label className="field" htmlFor="cash-text">What did you spend?</label>
            <div className="row" style={{ flexWrap: "nowrap" }}>
              <input id="cash-text" className="input grow" autoComplete="off" placeholder="₹80 auto, ₹150 lunch…" value={text} onChange={(e) => setText(e.target.value)} />
              <button className="btn primary" disabled={!text.trim()}>Add</button></div>
            {err && <div className="error" role="alert">{err}</div>}
          </form>
        </Card>
        <Card title="This month"><Facts items={[{ label: "Taken from ATMs", value: inr(data.month.withdrawn) }, { label: "Noted down", value: inr(data.month.reported) },
          { label: "Not noted yet", value: inr(data.month.unaccounted) }]} /></Card>
        <Card title="Cash spending" flush>
          {data.entries.length === 0 ? <div className="empty"><b>Nothing noted yet</b>Add your first one above.</div> :
            <ul className="list">{data.entries.map((e: any) => <li key={e.id} className="item"><span className="what"><span className="name">{e.description}</span>
              <span className="meta">{e.category ?? "No category"}, {fmtDate(e.spent_on)}</span></span><span className="end amt">{inr(e.amount, true)}</span></li>)}</ul>}
        </Card>
        <More title="WhatsApp check-ins">
          <p className="sub" style={{ marginTop: 0 }}>{r.whatsapp_configured ? "On." : "Not connected, so messages stay on this page. Try the conversation here."} You’re asked every {r.interval_days} days. Next: {fmtDate(r.next_due_at)}.</p>
          <div className="chat" style={{ marginTop: 12 }} aria-live="polite">
            {chat.map((m, i) => <div key={i} className={`bubble ${m.who}`}>{m.text}</div>)}
            <div ref={end} />
          </div>
          <div className="row" style={{ marginTop: 12 }}>
            {chat.length > 0 && <><input className="input grow" aria-label="Reply" placeholder="Reply…" value={chatIn} onChange={(e) => setChatIn(e.target.value)} onKeyDown={(e) => e.key === "Enter" && send()} />
              <button className="btn" onClick={send}>Reply</button></>}
            <button className="btn" onClick={remind}>{r.whatsapp_configured ? "Send a check-in now" : "Try a check-in"}</button>
          </div>
          {r.history.length > 0 && <><h3 style={{ marginTop: 20 }}>Past check-ins</h3>
            <ul className="lines">{r.history.map((h: any, i: number) => <li key={i}><span>{fmtDate(h.sent_at)}</span>
              <span className="muted">{h.status === "no_response" ? "No reply" : h.status === "completed" ? `${h.entries_recorded} noted` : humanize(h.status)}</span></li>)}</ul></>}
        </More>
      </div>
    </>
  );
}
