"use client";
import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Card, Loading, PageHead } from "@/components/ui";
import { TxnDrawer, TxnTable } from "@/components/Transactions";
import { api, inr, POLL_MS, useApi } from "@/lib/api";

function TransactionsInner() {
  const params = useSearchParams();
  const [tab, setTab] = useState(params.get("tab") === "review" ? "review" : "all");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("");
  const [direction, setDirection] = useState("");
  const [month, setMonth] = useState("");
  const [open, setOpen] = useState<string | null>(params.get("id"));
  const [adding, setAdding] = useState(false);
  useEffect(() => { const h = setTimeout(() => setQ(search), 250); return () => clearTimeout(h); }, [search]);
  const qs = new URLSearchParams({ limit: "200", ...(q && { search: q }), ...(category && { category }),
    ...(direction && { direction }), ...(month && { month }) }).toString();
  const list = useApi<any>(tab === "all" ? `/transactions?${qs}` : null, { poll: POLL_MS });
  const review = useApi<any[]>("/review", { poll: POLL_MS });
  const { data: settings } = useApi<any>("/settings");
  const reload = () => { list.reload(); review.reload(); };

  return (
    <>
      <PageHead title="Transactions" sub="The canonical ledger. Original bank text is kept; corrections become rules where appropriate.">
        <button className="btn" onClick={() => setAdding((a) => !a)}>+ Manual entry</button>
      </PageHead>
      {adding && <ManualEntry categories={settings?.categories ?? {}} onDone={() => { setAdding(false); reload(); }} />}
      <div className="row" style={{ marginBottom: 12, justifyContent: "space-between" }}>
        <div className="tabs">
          <button className={tab === "all" ? "on" : ""} onClick={() => setTab("all")}>All</button>
          <button className={tab === "review" ? "on" : ""} onClick={() => setTab("review")}>Review queue {review.data ? `(${review.data.length})` : ""}</button>
        </div>
        {tab === "all" && <div className="row">
          <input className="input" placeholder="Search merchant, person, text…" value={search} onChange={(e) => setSearch(e.target.value)} style={{ width: 240 }} />
          <select className="input" value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All categories</option>{Object.keys(settings?.categories ?? {}).map((c) => <option key={c}>{c}</option>)}</select>
          <select className="input" value={direction} onChange={(e) => setDirection(e.target.value)}>
            <option value="">Debits & credits</option><option value="debit">Debits</option><option value="credit">Credits</option></select>
          <input className="input" type="month" value={month} onChange={(e) => setMonth(e.target.value)} />
        </div>}
      </div>
      {tab === "review" ? (
        <Card flush>
          {!review.data ? <Loading error={review.error} /> : review.data.length === 0 ?
            <div className="empty">All caught up — nothing needs review.</div> :
            <div>{review.data.map((t: any) => (
              <div key={t.id} className="row" style={{ padding: "14px 20px", borderBottom: "1px solid #f0efec", justifyContent: "space-between", flexWrap: "nowrap" }}>
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 550 }}>{t.review_prompt}</div>
                  <div className="sub">{new Date(t.date).toLocaleDateString("en-IN", { day: "numeric", month: "short" })} · {t.account} · {t.counterparty}</div>
                </div>
                <div className="row" style={{ flexWrap: "nowrap" }}><b>{inr(t.amount, true)}</b><button className="btn primary small" onClick={() => setOpen(t.id)}>Resolve</button></div>
              </div>))}</div>}
        </Card>
      ) : (
        <Card flush>
          {!list.data ? <Loading error={list.error} /> : <>
            <TxnTable items={list.data.items} onOpen={setOpen} />
            <div className="sub" style={{ padding: "10px 14px" }}>Showing {list.data.items.length} of {list.data.total}</div></>}
        </Card>
      )}
      <TxnDrawer id={open} onClose={() => setOpen(null)} onChanged={reload} />
    </>
  );
}

function ManualEntry({ categories, onDone }: { categories: Record<string, string[]>; onDone: () => void }) {
  const [f, setF] = useState({ description: "", amount: "", date: new Date().toISOString().slice(0, 10), direction: "debit",
    payment_method: "cash", category: "", subcategory: "" });
  const [err, setErr] = useState<string | null>(null);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  async function save() {
    try {
      await api("/transactions", { method: "POST", body: JSON.stringify({ ...f, amount: Number(f.amount),
        date: `${f.date}T12:00:00`, category: f.category || null, subcategory: f.subcategory || null }) });
      onDone();
    } catch (e: any) { setErr(e.message); }
  }
  return (
    <Card className="stack" title="Manual entry">
      <div className="row">
        <input className="input" placeholder="Description" value={f.description} onChange={set("description")} style={{ flex: 2 }} />
        <input className="input" type="number" placeholder="Amount" value={f.amount} onChange={set("amount")} style={{ width: 110 }} />
        <input className="input" type="date" value={f.date} onChange={set("date")} />
        <select className="input" value={f.direction} onChange={set("direction")}><option value="debit">Paid</option><option value="credit">Received</option></select>
        <select className="input" value={f.payment_method} onChange={set("payment_method")}>
          {["cash", "upi", "card", "netbanking"].map((m) => <option key={m}>{m}</option>)}</select>
        <select className="input" value={f.category} onChange={set("category")}><option value="">Auto-classify</option>
          {Object.keys(categories).map((c) => <option key={c}>{c}</option>)}</select>
        {f.category && <select className="input" value={f.subcategory} onChange={set("subcategory")}><option value="">—</option>
          {(categories[f.category] ?? []).map((c) => <option key={c}>{c}</option>)}</select>}
        <button className="btn primary" onClick={save} disabled={!f.description || !f.amount}>Add</button>
      </div>
      {err && <div className="error">{err}</div>}
    </Card>
  );
}

export default function TransactionsPage() {
  return <Suspense fallback={<Loading />}><TransactionsInner /></Suspense>;
}
