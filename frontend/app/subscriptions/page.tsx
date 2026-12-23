"use client";
import { useState } from "react";
import { Card, Facts, Loading, More, PageHead } from "@/components/ui";
import { api, fmtDate, humanize, inr, useApi } from "@/lib/api";

const EVERY: Record<string, string> = { monthly: "a month", yearly: "a year", annual: "a year", weekly: "a week", quarterly: "a quarter" };

export default function Subscriptions() {
  const { data, error, reload } = useApi<any>("/subscriptions");
  const [err, setErr] = useState<string | null>(null);
  if (!data) return <><PageHead title="Subscriptions" /><Loading error={error} /></>;
  const s = data.summary;
  async function mark(id: string, body: any) {
    setErr(null);
    try { await api(`/subscriptions/${id}`, { method: "PATCH", body: JSON.stringify(body) }); reload(); } catch (e: any) { setErr(e.message); }
  }
  const flags = [
    ...data.failed.map((x: any) => ({ id: `f${x.id}`, text: `${x.name}: the last payment failed.` })),
    ...data.price_increases.map((x: any) => ({ id: `p${x.id}`, text: `${x.name} went up from ${inr(x.previous_amount)} to ${inr(x.amount)}.` })),
    ...data.possibly_unused_or_duplicate.map((o: any) => ({ id: `o${o.subcategory}`, text: `You pay for more than one ${o.subcategory.toLowerCase()} service: ${o.names.join(", ")}.` })),
    ...data.mandates_without_subscription.map((m: any) => ({ id: `m${m.id}`, text: `${m.payee} is allowed to collect up to ${inr(m.max_amount)}, but hasn’t yet.` })),
  ];
  const live = data.subscriptions.filter((x: any) => x.status !== "cancelled"), gone = data.subscriptions.filter((x: any) => x.status === "cancelled");
  const row = (x: any) => (
    <li key={x.id} className="item" style={{ flexWrap: "wrap" }}>
      <span className="what" style={{ minWidth: 180 }}><span className="name">{x.name} {x.user_marked_unused && <span className="badge warn">Not using</span>}
        {x.status !== "active" && <> <span className={`badge ${x.status === "failing" ? "bad" : ""}`}>{humanize(x.status)}</span></>}</span>
        <span className="meta">{x.status === "cancelled" ? `Last paid ${fmtDate(x.last_charged_at)}` : `Next around ${fmtDate(x.next_expected_at)}`}</span></span>
      <span className="end"><span className="amt">{inr(x.amount)}</span><span className="meta">{EVERY[x.cadence] ?? humanize(x.cadence)}</span></span>
      {x.status !== "cancelled" && <span className="row">
        <button className="btn small" onClick={() => mark(x.id, { user_marked_unused: !x.user_marked_unused })}>{x.user_marked_unused ? "I use it" : "Not using it"}</button>
        <button className="btn small" onClick={() => mark(x.id, { status: "cancelled" })}>I cancelled it</button></span>}
    </li>);
  return (
    <>
      <PageHead title="Subscriptions" sub="Spotted from payments that repeat. Marking one here is only a note: cancel it with the company itself." />
      <div className="page">
        {err && <div className="error" role="alert">{err}</div>}
        <Card><Facts items={[{ label: "Every month", value: inr(s.monthly) }, { label: "Over a year", value: inr(s.annual) }, { label: "Active", value: s.active }]} /></Card>
        {flags.length > 0 && <Card title="Worth a look"><ul className="notes">{flags.map((f) => <li key={f.id}>{f.text}</li>)}</ul></Card>}
        <Card title="What you pay for" flush>{live.length ? <ul className="list">{live.map(row)}</ul> :
          <div className="empty"><b>None found yet</b>They show up after a payment repeats.</div>}</Card>
        {gone.length > 0 && <More title={`Cancelled (${gone.length})`}><ul className="list" style={{ margin: "0 -20px" }}>{gone.map(row)}</ul></More>}
        {data.mandates.length > 0 && <More title="Who can collect money automatically">
          <ul className="lines">{data.mandates.map((m: any) => <li key={m.id}><span>{m.payee} <span className="muted">since {fmtDate(m.start_date)}, {humanize(m.status).toLowerCase()}</span></span>
            <span className="amt">up to {inr(m.max_amount)}</span></li>)}</ul></More>}
      </div>
    </>
  );
}
