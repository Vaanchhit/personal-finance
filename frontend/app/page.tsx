"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import Anna from "@/components/Anna";
import { AXIS, Card, ChartTip, Facts, HBars, Loading } from "@/components/ui";
import { TxnDrawer, TxnList } from "@/components/Transactions";
import { inr, inrShort, ledgerChanged, monthName, POLL_MS, shiftMonth, thisMonth, useApi } from "@/lib/api";

const ON_PANEL = { ...AXIS, fill: "var(--panel-2)" };

export default function Home() {
  const [month, setMonth] = useState(thisMonth());
  const [open, setOpen] = useState<string | null>(null);
  const { data, error, reload } = useApi<any>(`/overview?month=${month}`, { poll: POLL_MS });
  const recent = useApi<any>(`/transactions?limit=5&month=${month}`, { poll: POLL_MS });
  const name = monthName(month, false);

  const stepper = <div className="month">
    <button aria-label="Previous month" onClick={() => setMonth(shiftMonth(month, -1))}>‹</button>
    <b aria-live="polite">{monthName(month)}</b>
    <button aria-label="Next month" disabled={month >= thisMonth()} onClick={() => setMonth(shiftMonth(month, 1))}>›</button>
  </div>;
  if (!data || data.month !== month) return <div className="page"><header className="between row"><h1>Home</h1>{stepper}</header><Loading error={error} /></div>;

  const t = data.totals, back = t.refunds + t.reimbursements;
  const empty = !t.gross_expenditure && !t.income;       // nothing to show yet: setting up comes first
  const rank: Record<string, number> = { warning: 0, notice: 1, info: 2 };
  const notes = [...data.insights].sort((a: any, b: any) => rank[a.severity] - rank[b.severity]).slice(0, 3);
  return (
    <div className="page">
      <header className="between row"><h1>Home</h1>{stepper}</header>
      {empty && <Setup />}

      {data.review_count > 0 && <div className="callout">
        <span><Anna mood="curious" size={48} body={false} /><span><b>{data.review_count} payment{data.review_count > 1 ? "s need" : " needs"} a quick answer.</b> One tap each, so your totals are right.</span></span>
        <Link href="/review" className="btn primary">Review</Link></div>}

      <section className="hero">
        <div className="hero-top"><div>
          <div className="muted">Spent in {name}</div>
          <div className="hero-value" style={{ "--n": inr(t.net_expenditure).length } as React.CSSProperties}>{inr(t.net_expenditure)}</div></div>
          <Anna mood={mood(t.net_expenditure, data.pace)} size={132} /></div>
        <Compare spent={t.net_expenditure} pace={data.pace} previous={data.previous_label} />
        <Pace pace={data.pace} name={name} previous={data.previous_label} />
      </section>
      <Card>
        <Facts items={[
          { label: "Money in", value: inr(t.income) },
          { label: t.savings < 0 ? "Spent beyond income" : "Left over", value: inr(Math.abs(t.savings)) },
          { label: "Regular payments", value: inr(data.recurring.monthly), note: "a month" },
          ...(back > 0 ? [{ label: "Came back to you", value: inr(back), note: "already taken off" }] : []),
          ...(t.flatmates_share > 0 ? [{ label: "Flatmates’ share", value: inr(t.flatmates_share), note: "not your spending" }] : []),
        ]} />
      </Card>
      {!empty && <Setup />}

      <div className="cols">
        <Card title="Where it went" extra={<Link className="link" href="/analytics">All insights</Link>}>
          <HBars rows={data.categories.slice(0, 6)} value={(c) => c.net} label={(c) => c.name}
            href={(c) => `/transactions?category=${encodeURIComponent(c.name)}&month=${month}`} />
        </Card>
        <Card title="Worth knowing" extra={<Link className="link" href="/review">Check my money</Link>}>
          {notes.length === 0 ? <div className="muted">Nothing unusual this month.</div> :
            <ul className="notes">{notes.map((i: any) => <li key={i.id}>{i.message}</li>)}</ul>}
        </Card>
      </div>

      <Card title="Latest" flush extra={<Link className="link" href={`/transactions?month=${month}`}>All transactions</Link>}>
        {recent.data ? <TxnList items={recent.data.items} onOpen={setOpen} /> : <Loading error={recent.error} />}
      </Card>
      <p className="sub">Transfers, investments and card bill payments aren’t counted as spending.</p>
      <TxnDrawer id={open} onClose={() => setOpen(null)} onChanged={() => { reload(); recent.reload(); ledgerChanged(); }} />
    </div>
  );
}

/** Anna's face follows the same comparison the sentence beside it makes. */
function mood(spent: number, pace: any) {
  const was = pace.previous_same_point;
  if (!was) return "calm";
  if (spent > was * 1.5) return "surprised";
  if (spent < was * 0.8) return "proud";
  return spent > was * 1.1 ? "worried" : spent < was * 0.95 ? "happy" : "calm";
}

/** A month in progress is compared at the same day of last month, never with the whole of it. */
function Compare({ spent, pace, previous }: { spent: number; pace: any; previous: string }) {
  const was = pace.previous_same_point;
  if (!was) return <p className="hero-note">Nothing in {previous} to compare with yet.</p>;
  const diff = spent - was, when = pace.complete ? `in ${previous}` : `by ${pace.through_day} ${previous}`;
  return <p className="hero-note">{Math.abs(diff) < Math.max(100, was * 0.02) ? `About the same as ${when}.` :
    `${inr(Math.abs(diff))} ${diff > 0 ? "more" : "less"} than ${when}.`}</p>;
}

function Pace({ pace, name, previous }: { pace: any; name: string; previous: string }) {
  if (pace.days.length < 2) return null;
  return (
    <figure style={{ margin: "16px 0 0" }} aria-label={`Running total of spending through ${name}, beside ${previous}`}>
      <div className="legend"><span><i className="line" style={{ background: "var(--coin)" }} />{name}</span>
        <span><i className="line" style={{ background: "var(--panel-3)" }} />{previous}</span></div>
      <ResponsiveContainer width="100%" height={200}>
        <LineChart data={pace.days} margin={{ top: 12, right: 8, left: 0, bottom: 0 }}>
          <XAxis dataKey="day" tick={ON_PANEL} tickLine={false} axisLine={{ stroke: "#2c5747" }} ticks={[1, 10, 20, pace.days.length]} />
          <YAxis tick={ON_PANEL} tickLine={false} axisLine={false} tickFormatter={inrShort} width={48} tickCount={4} />
          <Tooltip content={<ChartTip fmt={inr} labelFmt={(d: any) => `By day ${d}`} />} />
          <Line dataKey="previous" name={previous} stroke="var(--panel-3)" strokeWidth={2} strokeDasharray="4 4" dot={false} isAnimationActive={false} />
          <Line dataKey="current" name={name} stroke="var(--coin)" strokeWidth={3.5} dot={false} activeDot={{ r: 5 }} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </figure>
  );
}

/** First-run steps. Goes away by itself once both are done. */
function Setup() {
  const { data: links } = useApi<any>("/integrations");
  const { data: people } = useApi<any[]>("/people?include_contacts=true");
  const [hidden, setHidden] = useState(true);
  useEffect(() => { setHidden(localStorage.getItem("setup-hidden") === "1"); }, []);
  if (hidden || !links || !people) return null;
  const steps = [
    { done: links.google.connected, title: "Connect Gmail", why: "Bank alerts, rides and orders come in by themselves.", href: "/settings", go: "Connect" },
    { done: people.some((p) => p.source === "contacts"), title: "Import your contacts", why: "So friends aren’t mistaken for shops.", href: "/people?import=1", go: "Import" },
  ];
  if (steps.every((s) => s.done)) return null;
  return (
    <Card title="Finish setting up" extra={<button className="link" onClick={() => { localStorage.setItem("setup-hidden", "1"); setHidden(true); }}>Hide</button>}>
      <ol className="steps">{steps.map((s) => <li key={s.title} className={s.done ? "done" : ""}>
        <span className="tick" aria-hidden="true">{s.done && "✓"}</span>
        <div className="grow"><b>{s.title}</b>{s.done ? <span className="sr"> (done)</span> : <div className="muted">{s.why}</div>}</div>
        {!s.done && <Link className="btn small" href={s.href}>{s.go}</Link>}</li>)}</ol>
    </Card>
  );
}
