"use client";
import { useEffect, useState } from "react";
import { Card, Empty, HBars, Loading, More, PageHead } from "@/components/ui";
import { TxnDrawer } from "@/components/Transactions";
import { fmtDate, inr, ledgerChanged, POLL_MS, useApi } from "@/lib/api";

export default function Purchases() {
  const [q, setQ] = useState(""), [search, setSearch] = useState("");
  const [merchant, setMerchant] = useState(""), [category, setCategory] = useState(""), [month, setMonth] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { const h = setTimeout(() => setSearch(q.trim()), 300); return () => clearTimeout(h); }, [q]);
  const qs = new URLSearchParams(Object.entries({ search, merchant, category, month }).filter(([, v]) => v)).toString();
  const list = useApi<any>(`/purchases?limit=200&${qs}`, { poll: POLL_MS });
  const { data: summary } = useApi<any>(`/purchases/summary?months=6`);
  const body = (i: any) => <>
    <span className="what"><span className="name">{i.quantity !== 1 && `${i.quantity} × `}{i.name}</span>
      <span className="meta">{i.merchant}, {fmtDate(i.order_time)}{i.order_status === "cancelled" ? ", cancelled" : !i.transaction_id ? ", payment not found yet" : ""}</span></span>
    <span className="end amt">{inr(i.total_price, true)}</span></>;
  return (
    <>
      <PageHead title="Items bought" sub="What was inside your orders, read from the shops’ emails." />
      <div className="page">
        <div className="row">
          <input className="input grow" style={{ flexBasis: 220 }} type="search" aria-label="Search items" placeholder="Search an item, brand or shop…" value={q} onChange={(e) => setQ(e.target.value)} />
          <select className="input" aria-label="Shop" value={merchant} onChange={(e) => setMerchant(e.target.value)}>
            <option value="">All shops</option>{(list.data?.merchants ?? []).map((m: string) => <option key={m}>{m}</option>)}</select>
          <select className="input" aria-label="Category" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All categories</option>{(summary?.categories ?? []).map((c: any) => <option key={c.category}>{c.category}</option>)}</select>
          <input className="input" aria-label="Month" type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        </div>
        <Card flush>
          {!list.data ? <Loading error={list.error} /> : list.data.items.length === 0 ? qs ?
            <Empty mood="curious" title="No matches">Try a shorter search or clear the filters.</Empty> :
            <Empty title="No items yet">Orders from Swiggy, Zomato, Blinkit, Zepto, Nykaa, Amazon, Flipkart and Myntra show up here once Gmail is connected.</Empty> :
            <ul className="list" style={{ paddingTop: 6 }}>{list.data.items.map((i: any) => <li key={i.id}>{i.transaction_id ?
              <button className="item" onClick={() => setOpen(i.transaction_id)}>{body(i)}</button> : <div className="item">{body(i)}</div>}</li>)}</ul>}
        </Card>
        {summary?.categories.length > 0 && <More title="Totals for the last 6 months"><div className="cols">
          <div><h3>By kind of item</h3><HBars rows={summary.categories.slice(0, 8)} value={(r) => r.amount} label={(r) => r.category} /></div>
          <div><h3>By shop</h3><HBars rows={summary.merchants.slice(0, 8)} value={(r) => r.amount} label={(r) => r.merchant} sub={(r) => `${r.orders} orders`} /></div>
        </div></More>}
      </div>
      <TxnDrawer id={open} onClose={() => setOpen(null)} onChanged={() => { list.reload(); ledgerChanged(); }} />
    </>
  );
}
