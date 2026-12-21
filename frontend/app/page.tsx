"use client";
import Link from "next/link";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card, ChartTip, Loading, PageHead, Stat } from "@/components/ui";
import { inr, inrShort, pct, POLL_MS, thisMonth, useApi } from "@/lib/api";

const AXIS = { fontSize: 11, fill: "#8b8a86" };

function Delta({ cur, prev, invert = false }: { cur: number; prev: number; invert?: boolean }) {
  if (!prev) return <>—</>;
  const p = pct(cur, prev);
  return <>{p >= 0 ? "▲" : "▼"} {Math.abs(p).toFixed(0)}% vs last month{invert ? "" : ""}</>;
}

export default function Overview() {
  const [month, setMonth] = useState(thisMonth());
  const { data, error } = useApi<any>(`/overview?month=${month}`, { poll: POLL_MS });
  if (!data) return <><PageHead title="Overview" /><Loading error={error} /></>;
  const t = data.totals, p = data.previous_totals;
  const cats = data.categories.slice(0, 8);
  const rank: Record<string, number> = { warning: 0, notice: 1, info: 2 };
  const insights = [...data.insights].sort((a: any, b: any) => rank[a.severity] - rank[b.severity]).slice(0, 6);
  const maxCat = Math.max(...cats.map((c: any) => c.net), 1);
  const fixedVar = data.monthly.map((m: any) => ({ label: m.label.slice(0, 3), Fixed: m.fixed, Variable: m.variable }));
  const incExp = data.monthly.map((m: any) => ({ label: m.label.slice(0, 3), Income: m.income, Expenditure: m.net_expenditure }));
  return (
    <>
      <PageHead title="Overview" sub={`${data.label} · figures exclude transfers, investments and card-bill payments`}>
        <input type="month" className="input" value={month} onChange={(e) => e.target.value && setMonth(e.target.value)} />
      </PageHead>

      {data.review_count > 0 && <Link href="/transactions?tab=review" className="card row" style={{ marginBottom: 16, padding: "10px 16px", background: "var(--warn-bg)", borderColor: "#f1dfb0" }}>
        <b>{data.review_count} transaction{data.review_count > 1 ? "s" : ""} need your review</b>
        <span className="muted">— the system won't guess when it isn't sure →</span></Link>}

      <div className="grid g5" style={{ marginBottom: 16 }}>
        <Stat label="Total expenditure" value={inr(t.gross_expenditure)} delta={<Delta cur={t.gross_expenditure} prev={p.gross_expenditure} />} />
        <Stat label="Net expenditure" value={inr(t.net_expenditure)} delta={`after ${inr(t.refunds + t.reimbursements)} refunds & reimbursements`} />
        <Stat label="Income received" value={inr(t.income)} delta={<Delta cur={t.income} prev={p.income} />} />
        <Stat label="Savings" value={inr(t.savings)} delta={t.income ? `${((t.savings / t.income) * 100).toFixed(0)}% of income` : "—"} />
        <Stat label="Recurring commitments" value={inr(data.recurring.monthly)} delta={`${data.recurring.count} active · ${inr(data.recurring.annual)}/yr`} />
      </div>

      <div className="grid g3" style={{ marginBottom: 16 }}>
        <Card title="Daily expenditure" extra={<span className="muted">{data.label}</span>} className="span2">
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={data.daily} margin={{ top: 4, right: 4, left: -8, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="#efeeea" />
              <XAxis dataKey="day" tick={AXIS} tickLine={false} axisLine={{ stroke: "#e6e5e1" }} interval={1} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} tickFormatter={inrShort} width={50} />
              <Tooltip cursor={{ fill: "#f3f2ef" }} content={<ChartTip fmt={inr} labelFmt={(_: any, pl: any) => pl?.[0]?.payload?.date} />} />
              <Bar dataKey="amount" name="Net spend" fill="var(--series-1)" radius={[4, 4, 0, 0]} maxBarSize={18} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
        <Card title="Intelligence feed">
          {insights.length === 0 ? <div className="muted">Nothing notable yet this month.</div> :
            insights.map((i: any) => (
              <div key={i.id} className="insight" title={JSON.stringify(i.evidence)}>
                <span className={`dot ${i.severity}`} /><span>{i.message}</span>
              </div>))}
        </Card>
      </div>

      <div className="grid g3">
        <Card title="Spending by category" extra={<Link className="muted" href="/analytics">Analytics →</Link>}>
          <div className="stack" style={{ gap: 9 }}>
            {cats.map((c: any) => (
              <div key={c.name}>
                <div className="row" style={{ justifyContent: "space-between", fontSize: 13 }}>
                  <span>{c.name}</span><span style={{ fontVariantNumeric: "tabular-nums" }}>{inr(c.net)}</span></div>
                <div className="bar-track"><div className="bar-fill" style={{ width: `${(c.net / maxCat) * 100}%` }} /></div>
              </div>))}
          </div>
        </Card>
        <Card title="Fixed vs variable" extra={<div className="legend"><span><i style={{ background: "var(--series-1)" }} />Fixed</span><span><i style={{ background: "var(--series-2)" }} />Variable</span></div>}>
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={fixedVar} margin={{ top: 4, right: 4, left: -8, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="#efeeea" />
              <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={{ stroke: "#e6e5e1" }} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} tickFormatter={inrShort} width={50} />
              <Tooltip cursor={{ fill: "#f3f2ef" }} content={<ChartTip fmt={inr} />} />
              <Bar dataKey="Fixed" stackId="a" fill="var(--series-1)" stroke="#fff" strokeWidth={2} maxBarSize={28} />
              <Bar dataKey="Variable" stackId="a" fill="var(--series-2)" stroke="#fff" strokeWidth={2} radius={[4, 4, 0, 0]} maxBarSize={28} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
        <Card title="Income vs expenditure" extra={<div className="legend"><span><i style={{ background: "var(--series-1)" }} />Income</span><span><i style={{ background: "var(--series-2)" }} />Net spend</span></div>}>
          <ResponsiveContainer width="100%" height={220}>
            <BarChart data={incExp} margin={{ top: 4, right: 4, left: -8, bottom: 0 }} barGap={2}>
              <CartesianGrid vertical={false} stroke="#efeeea" />
              <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={{ stroke: "#e6e5e1" }} />
              <YAxis tick={AXIS} tickLine={false} axisLine={false} tickFormatter={inrShort} width={50} />
              <Tooltip cursor={{ fill: "#f3f2ef" }} content={<ChartTip fmt={inr} />} />
              <Bar dataKey="Income" fill="var(--series-1)" radius={[4, 4, 0, 0]} maxBarSize={16} />
              <Bar dataKey="Expenditure" name="Net spend" fill="var(--series-2)" radius={[4, 4, 0, 0]} maxBarSize={16} />
            </BarChart>
          </ResponsiveContainer>
        </Card>
      </div>
    </>
  );
}
