"use client";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { AXIS, Card, ChartTip, Facts, GRID, HBars, Loading, More, PageHead } from "@/components/ui";
import { inr, inrShort, useApi } from "@/lib/api";

export default function Insights() {
  const [months, setMonths] = useState(6);
  const { data, error } = useApi<any>(`/analytics?months=${months}`);
  const { data: items } = useApi<any>(`/purchases/summary?months=${months}`);
  const head = <PageHead title="Insights">
    <div className="tabs" role="group" aria-label="Period">{[3, 6, 12].map((m) =>
      <button key={m} aria-pressed={months === m} onClick={() => setMonths(m)}>{m} months</button>)}</div></PageHead>;
  if (!data) return <>{head}<Loading error={error} /></>;
  const npe = data.net_personal_expenditure;
  const monthly = data.monthly.map((m: any) => ({ label: m.label.slice(0, 3), full: m.label, Income: m.income, Spending: m.net_expenditure }));
  const search = (q: string) => `/transactions?q=${encodeURIComponent(q)}`;
  const full = (_: any, rows: any) => rows?.[0]?.payload?.full;
  return (
    <>
      {head}
      <div className="page">
        <Card title="Income and spending" extra={<div className="legend"><span><i style={{ background: "var(--series-1)" }} />Income</span>
          <span><i style={{ background: "var(--series-2)" }} />Spending</span></div>}>
          <ResponsiveContainer width="100%" height={240}>
            <BarChart data={monthly} margin={{ top: 4, right: 4, left: 0, bottom: 0 }} barGap={2}>
              <CartesianGrid vertical={false} stroke={GRID} />
              <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={{ stroke: "var(--border)" }} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} tickFormatter={inrShort} width={48} />
              <Tooltip cursor={{ fill: "var(--surface-2)" }} content={<ChartTip fmt={inr} labelFmt={full} />} />
              <Bar dataKey="Income" fill="var(--series-1)" radius={[4, 4, 0, 0]} maxBarSize={20} isAnimationActive={false} />
              <Bar dataKey="Spending" fill="var(--series-2)" radius={[4, 4, 0, 0]} maxBarSize={20} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
          <div style={{ marginTop: 16 }}><Facts items={[
            { label: "You spent", value: inr(npe.net), note: npe.reductions > 0 ? `${inr(npe.gross)} before ${inr(npe.reductions)} came back` : undefined },
            { label: "Average month", value: inr(npe.net / Math.max(1, data.monthly.length)) },
          ]} /></div>
        </Card>

        <div className="cols">
          <Card title="By category"><HBars rows={data.categories.filter((c: any) => c.net > 0)} value={(r) => r.net} label={(r) => r.name}
            href={(r) => `/transactions?category=${encodeURIComponent(r.name)}`} /></Card>
          <Card title="Where you pay most"><HBars rows={data.merchants.slice(0, 10)} value={(r) => r.amount} label={(r) => r.merchant}
            sub={(r) => `${r.count} times`} href={(r) => search(r.merchant)} /></Card>
        </div>

        <More title="Month by month">
          <div className="scroll"><table><thead><tr><th>Month</th><th className="num">Income</th><th className="num">Spent</th><th className="num">Left over</th>
            <th className="num">Fixed</th><th className="num">Everyday</th></tr></thead>
            <tbody>{data.monthly.map((m: any) => <tr key={m.month}><td style={{ whiteSpace: "nowrap" }}>{m.label}</td><td className="num">{inr(m.income)}</td>
              <td className="num">{inr(m.net_expenditure)}</td><td className="num">{inr(m.savings)}</td>
              <td className="num">{inr(m.fixed)}</td><td className="num">{inr(m.variable)}</td></tr>)}</tbody></table></div>
          <p className="sub">Fixed means housing, bills and subscriptions. Everyday is everything else.</p>
        </More>
        <More title="Days of the week">
          <HBars rows={data.day_of_week} value={(r) => r.total} label={(r) => r.day} />
        </More>
        <More title="Getting around">
          <HBars rows={Object.entries(data.transport).map(([k, v]: any) => ({ k, ...v }))} value={(r) => r.amount} label={(r) => r.k} sub={(r) => `${r.count} trips`} />
        </More>
        {items?.categories.length > 0 && <More title="Things you bought">
          <HBars rows={items.categories.slice(0, 10)} value={(r) => r.amount} label={(r) => r.category} />
          {items.repeat_purchases.length > 0 && <><h3 style={{ marginTop: 20 }}>Bought again and again</h3>
            <ul className="lines">{items.repeat_purchases.map((r: any) => <li key={r.name}><span>{r.name} <span className="muted">{r.orders} orders</span></span>
              <span className="amt">{inr(r.amount)}</span></li>)}</ul></>}
        </More>}
        {data.shared_examples.length > 0 && <More title="Bills you shared">
          <ul className="lines">{data.shared_examples.map((s: any) => <li key={s.transaction_id}>
            <span>{s.counterparty} <span className="muted">{inr(s.outflow)}, {s.person} paid back {inr(s.reimbursed)}</span></span>
            <span className="amt">{inr(s.net_cost)}</span></li>)}</ul>
        </More>}
      </div>
    </>
  );
}
