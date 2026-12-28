"use client";
import { Suspense, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Card, Empty, Loading, PageHead, Sheet } from "@/components/ui";
import { TxnDrawer, TxnList } from "@/components/Transactions";
import { api, ledgerChanged, POLL_MS, today, useApi } from "@/lib/api";

const PAGE = 50;

function TransactionsInner() {
  const params = useSearchParams(), router = useRouter();
  const get = (k: string) => params.get(k) ?? "";
  const category = get("category"), direction = get("direction"), month = get("month"), q = get("q");
  const [search, setSearch] = useState(q);
  const [limit, setLimit] = useState(PAGE);
  const [open, setOpen] = useState<string | null>(params.get("id"));
  const [adding, setAdding] = useState(params.get("add") === "1");
  const [filters, setFilters] = useState(!!(category || direction || month));

  // the address holds the filters, so a view can be bookmarked and Back works
  function set(changes: Record<string, string>) {
    const p = new URLSearchParams(params.toString());
    for (const [k, v] of Object.entries(changes)) { if (v) p.set(k, v); else p.delete(k); }
    p.delete("id"); p.delete("add");
    setLimit(PAGE);
    router.replace(`/transactions${p.size ? `?${p}` : ""}`, { scroll: false });
  }
  useEffect(() => { if (get("tab") === "review") router.replace("/review"); });     // old links
  useEffect(() => {
    if (search === q) return;
    const h = setTimeout(() => set({ q: search }), 300);
    return () => clearTimeout(h);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  const qs = new URLSearchParams({ limit: String(limit), ...(q && { search: q }), ...(category && { category }),
    ...(direction && { direction }), ...(month && { month }) }).toString();
  const list = useApi<any>(`/transactions?${qs}`, { poll: POLL_MS });
  const { data: settings } = useApi<any>("/settings");
  const stopAdding = () => { setAdding(false); if (params.has("add")) set({}); };     // so a refresh doesn't reopen the form
  const changed = () => { list.reload(); ledgerChanged(); };
  const on = [category, direction, month].filter(Boolean).length;

  return (
    <>
      <PageHead title="Transactions"><button className="btn" onClick={() => setAdding(true)}>Add a payment</button></PageHead>
      <div className="stack" style={{ marginBottom: 16 }}>
        <div className="row" style={{ flexWrap: "nowrap" }}>
          <input className="input grow" type="search" aria-label="Search transactions" placeholder="Search payments…" value={search}
            onChange={(e) => setSearch(e.target.value)} />
          <button className="btn" aria-expanded={filters} onClick={() => setFilters(!filters)}>Filter{on > 0 && ` (${on})`}</button>
        </div>
        {filters && <div className="row">
          <select className="input" aria-label="Category" value={category} onChange={(e) => set({ category: e.target.value })}>
            <option value="">All categories</option>{Object.keys(settings?.categories ?? {}).map((c) => <option key={c}>{c}</option>)}</select>
          <select className="input" aria-label="Money in or out" value={direction} onChange={(e) => set({ direction: e.target.value })}>
            <option value="">In and out</option><option value="debit">Money out</option><option value="credit">Money in</option></select>
          <input className="input" aria-label="Month" type="month" value={month} onChange={(e) => set({ month: e.target.value })} />
          {on > 0 && <button className="link" onClick={() => set({ category: "", direction: "", month: "" })}>Clear</button>}
        </div>}
      </div>
      <Card flush>
        {!list.data ? <Loading error={list.error} /> : list.data.items.length === 0 ?
          (q || on ? <Empty mood="curious" title="No matches">Try a shorter search or clear the filters.</Empty> :
            <Empty title="No payments yet">They appear here once Gmail is connected, or you can add one yourself.</Empty>) :
          <TxnList items={list.data.items} onOpen={setOpen} />}
      </Card>
      {list.data && list.data.items.length < list.data.total && <div className="row" style={{ justifyContent: "center", marginTop: 16 }}>
        <button className="btn" disabled={list.loading || limit >= 500} onClick={() => setLimit(Math.min(500, limit + PAGE))}>
          {limit >= 500 ? "Search or filter to see older payments" : `Show more (${list.data.items.length} of ${list.data.total})`}</button></div>}
      <TxnDrawer id={open} onClose={() => setOpen(null)} onChanged={changed} />
      <Sheet open={adding} onClose={stopAdding} label="Add a payment">
        <ManualEntry categories={settings?.categories ?? {}} onCancel={stopAdding} onDone={() => { stopAdding(); changed(); }} />
      </Sheet>
    </>
  );
}

function ManualEntry({ categories, onDone, onCancel }: { categories: Record<string, string[]>; onDone: () => void; onCancel: () => void }) {
  const [f, setF] = useState({ description: "", amount: "", date: today(), direction: "debit",
    payment_method: "cash", category: "", subcategory: "" });
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const set = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value, ...(k === "category" ? { subcategory: "" } : {}) });
  async function save(e: React.FormEvent) {
    e.preventDefault(); setErr(null); setSaving(true);
    try {
      await api("/transactions", { method: "POST", body: JSON.stringify({ ...f, amount: Number(f.amount),
        date: `${f.date}T12:00:00`, category: f.category || null, subcategory: f.subcategory || null }) });
      onDone();
    } catch (e: any) { setErr(e.message); setSaving(false); }
  }
  return (
    <form className="stack" onSubmit={save}>
      <h1>Add a payment</h1>
      <label className="field">What was it?
        <input className="input" required autoComplete="off" placeholder="Lunch at Udupi…" value={f.description} onChange={set("description")} /></label>
      <div className="cols">
        <label className="field">Amount (₹)
          <input className="input" required type="number" inputMode="decimal" min="0.01" step="0.01" value={f.amount} onChange={set("amount")} /></label>
        <label className="field">Date<input className="input" required type="date" value={f.date} onChange={set("date")} /></label>
        <label className="field">Direction
          <select className="input" value={f.direction} onChange={set("direction")}><option value="debit">I paid</option><option value="credit">I received</option></select></label>
        <label className="field">Paid by
          <select className="input" value={f.payment_method} onChange={set("payment_method")}>
            {[["cash", "Cash"], ["upi", "UPI"], ["card", "Card"], ["netbanking", "Net banking"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="field">Category
          <select className="input" value={f.category} onChange={set("category")}><option value="">Work it out for me</option>
            {Object.keys(categories).map((c) => <option key={c}>{c}</option>)}</select></label>
        {f.category && <label className="field">Type
          <select className="input" value={f.subcategory} onChange={set("subcategory")}><option value="">Any</option>
            {(categories[f.category] ?? []).map((c) => <option key={c}>{c}</option>)}</select></label>}
      </div>
      {err && <div className="error" role="alert">{err}</div>}
      <div className="row"><button className="btn primary" disabled={saving}>{saving ? "Adding…" : "Add payment"}</button>
        <button type="button" className="btn" onClick={onCancel}>Cancel</button></div>
    </form>
  );
}

export default function TransactionsPage() {
  return <Suspense fallback={<Loading />}><TransactionsInner /></Suspense>;
}
