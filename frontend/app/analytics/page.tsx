"use client";
import Link from "next/link";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card, ChartTip, HBars, Loading, PageHead } from "@/components/ui";
import { fmtDate, inr, inrShort, useApi } from "@/lib/api";

const AXIS = { fontSize: 11, fill: "#8b8a86" };

export default function Analytics() {
  const [months, setMonths] = useState(6);
  const { data, error } = useApi<any>(`/analytics?months=${months}`);
  const { data: items } = useApi<any>(`/purchases/summary?months=${months}`);
  if (!data) return <><PageHead title="Analytics" /><Loading error={error} /></>;
  const monthly = data.monthly.map((m: any) => ({ label: m.label.slice(0, 3), Gross: m.gross_expenditure, Net: m.net_expenditure,
    Income: m.income, Fixed: m.fixed, Variable: m.variable }));
  const npe = data.net_personal_expenditure;
  return (
    <>
      <PageHead title="Analytics" sub={`${fmtDate(data.range.from)} – ${fmtDate(data.range.to)}`}>
        <div className="tabs">{[3, 6, 12].map((m) => <button key={m} className={months === m ? "on" : ""} onClick={() => setMonths(m)}>{m} months</button>)}</div>
      </PageHead>

      <div className="grid g3" style={{ marginBottom: 16 }}>
        <div className="card stat"><div className="label">Gross outflow on expenses</div><div className="value">{inr(npe.gross)}</div></div>
        <div className="card stat"><div className="label">Refunds & reimbursements</div><div className="value credit">−{inr(npe.reductions)}</div></div>
        <div className="card stat"><div className="label">Net personal expenditure</div><div className="value">{inr(npe.net)}</div>
          <div className="delta">what you actually spent, after others paid you back</div></div>
      </div>

      <div className="grid g2" style={{ marginBottom: 16 }}>
        <Card title="Monthly trend" extra={<div className="legend"><span><i style={{ background: "var(--seq-light)" }} />Gross</span><span><i style={{ background: "var(--series-1)" }} />Net</span></div>}>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={monthly} margin={{ top: 4, right: 4, left: -8, bottom: 0 }} barGap={2}>
              <CartesianGrid vertical={false} stroke="#efeeea" />
              <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={{ stroke: "#e6e5e1" }} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} tickFormatter={inrShort} width={50} />
              <Tooltip cursor={{ fill: "#f3f2ef" }} content={<ChartTip fmt={inr} />} />
              <Bar dataKey="Gross" fill="var(--seq-light)" radius={[4, 4, 0, 0]} maxBarSize={18} />
              <Bar dataKey="Net" fill="var(--series-1)" radius={[4, 4, 0, 0]} maxBarSize={18} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
        <Card title="Income vs expenses — monthly cash flow">
          <table><thead><tr><th>Month</th><th className="num">Income</th><th className="num">Net spend</th><th className="num">Saved</th><th className="num">Rate</th></tr></thead>
            <tbody>{data.monthly.map((m: any) => <tr key={m.month}><td>{m.label}</td><td className="num">{inr(m.income)}</td>
              <td className="num">{inr(m.net_expenditure)}</td><td className="num">{inr(m.savings)}</td>
              <td className="num muted">{m.income ? `${((m.savings / m.income) * 100).toFixed(0)}%` : "—"}</td></tr>)}</tbody></table>
        </Card>
      </div>

      <div className="grid g3" style={{ marginBottom: 16 }}>
        <Card title="By category (net)"><HBars rows={data.categories.filter((c: any) => c.net > 0)} value={(r) => r.net} label={(r) => r.name} sub={(r) => `${r.count}`} /></Card>
        <Card title="Top merchants"><HBars rows={data.merchants.slice(0, 10)} value={(r) => r.amount} label={(r) => r.merchant} sub={(r) => `${r.count}×`} /></Card>
        <Card title="Day of week" extra={<span className="muted">total spend</span>}>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={data.day_of_week} margin={{ top: 4, right: 4, left: -8, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="#efeeea" />
              <XAxis dataKey="day" tick={AXIS} tickLine={false} axisLine={{ stroke: "#e6e5e1" }} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} tickFormatter={inrShort} width={50} />
              <Tooltip cursor={{ fill: "#f3f2ef" }} content={<ChartTip fmt={inr} />} />
              <Bar dataKey="total" name="Spend" fill="var(--series-1)" radius={[4, 4, 0, 0]} maxBarSize={26} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
      </div>

      <div className="grid g3">
        <Card title="Fixed vs variable">
          <table><thead><tr><th>Month</th><th className="num">Fixed</th><th className="num">Variable</th></tr></thead>
            <tbody>{data.monthly.map((m: any) => <tr key={m.month}><td>{m.label}</td><td className="num">{inr(m.fixed)}</td><td className="num">{inr(m.variable)}</td></tr>)}</tbody></table>
          <div className="sub" style={{ marginTop: 8 }}>Fixed = housing, bills & utilities, subscriptions.</div>
        </Card>
        <Card title="Transport">
          <HBars rows={Object.entries(data.transport).map(([k, v]: any) => ({ k, ...v }))} value={(r) => r.amount} label={(r) => r.k} sub={(r) => `${r.count} trips`} />
          <div className="sub" style={{ marginTop: 8 }}>Ride amounts are bank outflows; matched receipt fares are kept as metadata.</div>
        </Card>
        <Card title="People">
          {data.people.length === 0 ? <div className="muted">No transfers with known people.</div> :
            <table><thead><tr><th>Person</th><th className="num">Sent</th><th className="num">Received</th></tr></thead>
              <tbody>{data.people.map((p: any) => <tr key={p.person}><td>{p.person}</td><td className="num">{inr(p.sent)}</td><td className="num credit">{inr(p.received)}</td></tr>)}</tbody></table>}
          {data.shared_examples.length > 0 && <><h3 style={{ marginTop: 16 }}>Shared expenses</h3>
            {data.shared_examples.map((s: any) => <div key={s.transaction_id} className="sub" style={{ fontSize: 13 }}>
              {s.counterparty}: outflow {inr(s.outflow)} − {s.person} {inr(s.reimbursed)} = <b style={{ color: "var(--text)" }}>{inr(s.net_cost)}</b> your cost</div>)}</>}
        </Card>
      </div>

      {items && items.categories.length > 0 && <div className="grid g2" style={{ marginTop: 16 }}>
        <Card title="What you bought — by item category" extra={<Link href="/purchases" className="muted">Purchases →</Link>}>
          <HBars rows={items.categories.slice(0, 10)} value={(r) => r.amount} label={(r) => r.category}
            sub={(r) => r.subcategories.slice(0, 3).map((x: any) => x.name).join(", ")} />
          <div className="sub" style={{ marginTop: 8 }}>From item lines in order emails (Swiggy, Nykaa, Amazon …), matched to payments.</div>
        </Card>
        <Card title="Bought again and again">
          {items.repeat_purchases.length === 0 ? <div className="muted">No repeat purchases yet.</div> :
            <table><thead><tr><th>Item</th><th className="num">Orders</th><th className="num">Spent</th></tr></thead>
              <tbody>{items.repeat_purchases.map((r: any) => <tr key={r.name}><td>{r.name}<div className="sub">{r.merchants.join(", ")}</div></td>
                <td className="num">{r.orders}</td><td className="num">{inr(r.amount)}</td></tr>)}</tbody></table>}
        </Card>
      </div>}
    </>
  );
}
