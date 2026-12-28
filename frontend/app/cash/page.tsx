"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Card, Facts, Loading, More, PageHead } from "@/components/ui";
import { api, fmtDate, humanize, inr, ledgerChanged, useApi } from "@/lib/api";

type Day = { date: string; status: "confirmed" | "unconfirmed" | "none" | "no_reply" | "missing"; total: number };
const DAY_TEXT = { none: "No cash spent", no_reply: "You didn’t reply", missing: "No message came" };

type Msg = { who: "me" | "bot"; text: string };

export default function Cash() {
  const { data, error, reload } = useApi<any>("/cash");
  const [text, setText] = useState("");
  const [chat, setChat] = useState<Msg[]>([]);
  const [chatIn, setChatIn] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [chat]);

  async function add(e: React.FormEvent) {
    e.preventDefault(); setErr(null);
    try { await api("/cash", { method: "POST", body: JSON.stringify({ text }) }); setText(""); reload(); ledgerChanged(); }
    catch (e: any) { setErr(e.message); }
  }
  async function linkMuse(address: string) {
    setErr(null); setBusy(true);
    try {
      await api("/cash/muse", { method: "POST", body: JSON.stringify({ address }) });
      await api("/integrations/google/sync", { method: "POST" }).catch(() => {});   // read what is waiting now; else the next check does
      ledgerChanged();
    } catch (e: any) { setErr(e.message); }
    reload(); setBusy(false);
  }
  async function unlinkMuse() {
    setErr(null);
    try { await api("/cash/muse", { method: "DELETE" }); } catch (e: any) { setErr(e.message); }
    reload();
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
  const muse: { address: string | null; waiting: string[]; days: Day[] } = data.muse;
  const unknown = muse.days.filter((d) => d.status === "no_reply" || d.status === "missing");
  return (
    <>
      <PageHead title="Cash" sub="Your bank can’t see what you spend in cash, so jot it down here." />
      <div className="page">
        {muse.waiting.map((a) => <div key={a} className="prompt stack" style={{ gap: 10 }}>
          <span style={{ overflowWrap: "anywhere" }}>A cash message arrived from <b>{a}</b>. Is this your Muse?</span>
          <div><button className="btn primary" disabled={busy} onClick={() => linkMuse(a)}>{busy ? "Reading…" : "Yes, add its messages"}</button></div>
        </div>)}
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
          { label: "Not noted yet", value: inr(data.month.unaccounted) }]} />
          {unknown.length > 0 && <p className="sub" style={{ marginTop: 12 }}>No answer for {unknown.slice(0, 4).map((d) => fmtDate(d.date)).join(", ")}
            {unknown.length > 4 && ` and ${unknown.length - 4} more`}. Spent cash then? Tell Muse, and it will be added.</p>}</Card>
        <Card title="Cash spending" flush>
          {data.entries.length === 0 ? <div className="empty"><b>Nothing noted yet</b>Add your first one above.</div> :
            <ul className="list">{data.entries.map((e: any) => <li key={e.id} className="item"><span className="what"><span className="name">{e.description}</span>
              <span className="meta">{e.category ?? "No category"}, {fmtDate(e.spent_on)}{e.needs_review && <>. <Link href="/review" className="ask">Check this</Link></>}</span></span><span className="end amt">{inr(e.amount, true)}</span></li>)}</ul>}
        </Card>
        {muse.address && <More title="Messages from Muse">
          <p className="sub" style={{ marginTop: 0, overflowWrap: "anywhere" }}>Reading the daily cash message from {muse.address}.</p>
          {muse.days.length > 0 && <ul className="lines" style={{ marginTop: 12 }}>{muse.days.map((d) => <li key={d.date}><span>{fmtDate(d.date)}</span>
            <span className="muted">{d.status === "confirmed" || d.status === "unconfirmed" ? inr(d.total, true) : DAY_TEXT[d.status]}</span></li>)}</ul>}
          <button className="btn" style={{ marginTop: 12 }} onClick={unlinkMuse}>Stop reading these</button>
        </More>}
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
