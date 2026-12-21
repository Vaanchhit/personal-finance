"use client";
import { useEffect, useState } from "react";
import { Card, HBars, Loading, PageHead } from "@/components/ui";
import { TxnDrawer } from "@/components/Transactions";
import { fmtDate, humanize, inr, POLL_MS, useApi } from "@/lib/api";

const MATCH_TONE: Record<string, string> = { matched: "good", proposed: "info", ambiguous: "warn", unmatched: "", expired: "", rejected: "" };

export default function Purchases() {
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [merchant, setMerchant] = useState("");
  const [category, setCategory] = useState("");
  const [month, setMonth] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => { const h = setTimeout(() => setSearch(q.trim()), 300); return () => clearTimeout(h); }, [q]);
  const qs = new URLSearchParams(Object.entries({ search, merchant, category, month }).filter(([, v]) => v)).toString();
  const list = useApi<any>(`/purchases?limit=200&${qs}`, { poll: POLL_MS });
  const { data: summary } = useApi<any>(`/purchases/summary?months=6`);
  const categories: string[] = summary?.categories.map((c: any) => c.category) ?? [];

  return (
    <>
      <PageHead title="Purchases" sub="Every item from your order emails, linked to the payment that paid for it." />
      {summary && summary.categories.length > 0 && <div className="grid g3" style={{ marginBottom: 16 }}>
        <Card title="By item category · 6 months">
          <HBars rows={summary.categories.slice(0, 8)} value={(r) => r.amount} label={(r) => r.category} sub={(r) => `${r.items} items`} />
        </Card>
        <Card title="Top items">
          <HBars rows={summary.top_items.slice(0, 8)} value={(r) => r.amount} label={(r) => r.name} sub={(r) => `${r.orders}×`} />
        </Card>
        <Card title="By shop">
          <HBars rows={summary.merchants.slice(0, 8)} value={(r) => r.amount} label={(r) => r.merchant} sub={(r) => `${r.orders} orders`} />
        </Card>
      </div>}

      <Card flush title={<div className="row">
        <input className="input" placeholder="Search items, brands, shops" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 240 }} />
        <select className="input" value={merchant} onChange={(e) => setMerchant(e.target.value)}>
          <option value="">All shops</option>{(list.data?.merchants ?? []).map((m: string) => <option key={m}>{m}</option>)}</select>
        <select className="input" value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">All categories</option>{categories.map((c) => <option key={c}>{c}</option>)}</select>
        <input className="input" type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        {list.data && <span className="muted" style={{ fontWeight: 400 }}>{list.data.total} items</span>}
      </div>}>
        {!list.data ? <Loading error={list.error} /> : list.data.items.length === 0 ?
          <div className="empty">No items yet. Order emails from Swiggy, Zomato, Blinkit, Zepto, Nykaa, Amazon, Flipkart, Myntra and
            BookMyShow are read automatically once Gmail is connected (or forwarded to your inbound address).</div> :
          <table><thead><tr><th>Date</th><th>Item</th><th>Shop</th><th>Category</th><th className="num">Qty</th>
            <th className="num">Amount</th><th>Payment</th></tr></thead>
            <tbody>{list.data.items.map((i: any) => (
              <tr key={i.id} className={i.transaction_id ? "clickable" : ""} onClick={() => i.transaction_id && setOpen(i.transaction_id)}>
                <td className="muted">{fmtDate(i.order_time)}</td>
                <td>{i.name}{i.brand && <div className="sub">{i.brand}</div>}</td>
                <td>{i.merchant}{i.order_status === "cancelled" && <span className="badge bad" style={{ marginLeft: 6 }}>Cancelled</span>}</td>
                <td>{i.category ? `${i.category}${i.subcategory ? ` / ${i.subcategory}` : ""}` : "—"}</td>
                <td className="num">{i.quantity}</td>
                <td className="num">{inr(i.total_price, true)}</td>
                <td><span className={`badge ${MATCH_TONE[i.match_status] ?? ""}`}>{humanize(i.match_status)}</span></td>
              </tr>))}</tbody></table>}
      </Card>
      <TxnDrawer id={open} onClose={() => setOpen(null)} onChanged={list.reload} />
    </>
  );
}
