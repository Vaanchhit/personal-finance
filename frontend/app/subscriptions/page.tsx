"use client";
import { Card, Loading, PageHead } from "@/components/ui";
import { api, fmtDate, humanize, inr, useApi } from "@/lib/api";

export default function Subscriptions() {
  const { data, error, reload } = useApi<any>("/subscriptions");
  if (!data) return <><PageHead title="Subscriptions" /><Loading error={error} /></>;
  const s = data.summary;
  const tone = (st: string) => st === "active" ? "good" : st === "failing" ? "bad" : "";
  async function mark(id: string, body: any) { await api(`/subscriptions/${id}`, { method: "PATCH", body: JSON.stringify(body) }); reload(); }
  return (
    <>
      <PageHead title="Subscriptions" sub="Detected from recurring payments and mandate notices. Mandates (permission to collect) are tracked separately from subscriptions (the service)." />
      <div className="grid g3" style={{ marginBottom: 16 }}>
        <div className="card stat"><div className="label">Active</div><div className="value">{s.active}</div></div>
        <div className="card stat"><div className="label">Monthly recurring</div><div className="value">{inr(s.monthly)}</div></div>
        <div className="card stat"><div className="label">Annualised</div><div className="value">{inr(s.annual)}</div></div>
      </div>
      <div className="grid g3" style={{ marginBottom: 16 }}>
        <Card title="Upcoming renewals (14 days)">
          {data.upcoming.length === 0 ? <div className="muted">None.</div> : data.upcoming.map((x: any) =>
            <div key={x.id} className="row" style={{ justifyContent: "space-between", padding: "4px 0" }}><span>{x.name}</span><span>{inr(x.amount)} · {fmtDate(x.next_expected_at)}</span></div>)}
        </Card>
        <Card title="Price increases">
          {data.price_increases.length === 0 ? <div className="muted">None detected.</div> : data.price_increases.map((x: any) =>
            <div key={x.id} className="row" style={{ justifyContent: "space-between", padding: "4px 0" }}><span>{x.name}</span>
              <span>{inr(x.previous_amount)} → <b>{inr(x.amount)}</b></span></div>)}
        </Card>
        <Card title="Worth a look">
          {data.failed.map((x: any) => <div key={x.id} style={{ padding: "4px 0" }}><span className="badge bad">Failed payment</span> {x.name}</div>)}
          {data.possibly_unused_or_duplicate.map((o: any) => <div key={o.subcategory} style={{ padding: "4px 0" }}>
            <span className="badge warn">Overlap</span> {o.subcategory}: {o.names.join(", ")}</div>)}
          {data.mandates_without_subscription.map((m: any) => <div key={m.id} style={{ padding: "4px 0" }}>
            <span className="badge info">Mandate only</span> {m.payee} can collect up to {inr(m.max_amount)} — no payments seen yet</div>)}
          {!data.failed.length && !data.possibly_unused_or_duplicate.length && !data.mandates_without_subscription.length && <div className="muted">Nothing flagged.</div>}
        </Card>
      </div>
      <Card title="All subscriptions" flush>
        <table><thead><tr><th>Service</th><th>Cadence</th><th className="num">Amount</th><th className="num">Per month</th><th>Last charged</th><th>Next expected</th><th>Detected via</th><th>Status</th><th></th></tr></thead>
          <tbody>{data.subscriptions.map((x: any) => (
            <tr key={x.id}><td>{x.name} {x.user_marked_unused && <span className="badge warn">Unused</span>}</td><td>{humanize(x.cadence)}</td>
              <td className="num">{inr(x.amount)}</td><td className="num">{inr(x.monthly_equivalent)}</td>
              <td className="muted">{fmtDate(x.last_charged_at)}</td><td>{fmtDate(x.next_expected_at)}</td>
              <td className="muted">{humanize(x.detection_source)} · {Math.round(x.confidence * 100)}%</td>
              <td><span className={`badge ${tone(x.status)}`}>{humanize(x.status)}</span></td>
              <td className="row" style={{ flexWrap: "nowrap" }}>
                <button className="btn small" onClick={() => mark(x.id, { user_marked_unused: !x.user_marked_unused })}>{x.user_marked_unused ? "Mark used" : "Mark unused"}</button>
                {x.status !== "cancelled" && <button className="btn small" onClick={() => mark(x.id, { status: "cancelled" })}>Cancelled</button>}
              </td></tr>))}</tbody></table>
      </Card>
      <div style={{ height: 16 }} /><Card title="Payment mandates" flush>
        <table><thead><tr><th>Payee</th><th>Max amount</th><th>Frequency</th><th>UMRN</th><th>Since</th><th>Status</th></tr></thead>
          <tbody>{data.mandates.map((m: any) => <tr key={m.id}><td>{m.payee}</td><td>{inr(m.max_amount)}</td><td>{humanize(m.frequency)}</td>
            <td className="mono">{m.umrn ?? "—"}</td><td>{fmtDate(m.start_date)}</td><td><span className="badge">{humanize(m.status)}</span></td></tr>)}</tbody></table>
      </Card>
    </>
  );
}
