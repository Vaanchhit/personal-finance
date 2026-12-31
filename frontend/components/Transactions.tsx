"use client";
import { useEffect, useMemo, useState } from "react";
import { api, fmtDate, humanize, inr, useApi } from "@/lib/api";
import { Empty, Loading, More, Sheet } from "./ui";

export type Txn = {
  id: string; date: string; amount: number; direction: "debit" | "credit"; counterparty: string;
  counterparty_type: string; category: string | null; subcategory: string | null; transaction_type: string;
  accounting_treatment: string; payment_method: string | null; classification_source: string | null;
  source_type?: string; confidence: number; needs_review: boolean; review_prompt: string | null; status: string; account: string | null;
};

const COUNTED = ["expense", "expense_reduction", "income", "unclassified"];

const TILES: Record<string, string> = {
  Food: "M7 4v6a2.5 2.5 0 0 0 5 0V4M9.500 4v16M17 20v-7M17 13c-2 0-2.500-2-2.500-4.500S15.500 4 17 4z",
  Transport: "M5 16v-4l1.800-5h10.400L19 12v4M4 16h16M7 16v2.500M17 16v2.500M5.500 12h13",
  Shopping: "M6 8h12l1 12H5zM9 10V7a3 3 0 0 1 6 0v3",
  "Bills & Utilities": "M13 3 6 13.500h5L10 21l8-11h-5.500z",
  Subscriptions: "M19 8a8 8 0 0 0-14.500 2M4 5v5h5M5 16a8 8 0 0 0 14.500-2M20 19v-5h-5",
  Housing: "M4 11 12 4l8 7v9H4zM10 20v-5h4v5",
  Health: "M12 20S4 15 4 9.500A4.200 4.200 0 0 1 12 7.500 4.200 4.200 0 0 1 20 9.500C20 15 12 20 12 20z",
  Entertainment: "M4 8a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v2.500a1.500 1.500 0 0 0 0 3V16a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1v-2.500a1.500 1.500 0 0 0 0-3zM14 7v10",
  Travel: "M5 8h14v11H5zM9 8V5h6v3M9 8v11M15 8v11",
  "Personal care": "M6 6.500a2 2 0 1 0 4 0 2 2 0 1 0-4 0M6 17.500a2 2 0 1 0 4 0 2 2 0 1 0-4 0M9.500 8 19 17M9.500 16 19 7",
  Education: "M12 7c-2-1.500-5-2-8-2v13c3 0 6 .500 8 2 2-1.500 5-2 8-2V5c-3 0-6 .500-8 2zM12 7v13",
  Transfers: "M4 9h15l-4-4M20 15H5l4 4",
  Investments: "M4 17l5-5 4 3 7-8M15 7h5v5",
  in: "M12 5v13M6 12.500l6 6 6-6",
  other: "M7 4h10v16l-2.500-1.500L12 20l-2.500-1.500L7 20zM10 9h4M10 13h4",
};
/** What kind of payment it was, at a glance. A question mark means it is waiting for an answer. */
const Tile = ({ t }: { t: Txn }) => t.needs_review ? <span className="tile ask" aria-hidden="true">?</span> : (
  <span className={`tile ${t.direction === "credit" ? "in" : ""}`} aria-hidden="true">
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d={t.direction === "credit" ? TILES.in : TILES[t.category ?? ""] ?? TILES.other} /></svg></span>);

const dayName = (iso: string) => {
  const d = new Date(iso), now = new Date();
  const days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
    - new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()) / 86400000);
  if (days === 0) return "Today";
  if (days === 1) return "Yesterday";
  return d.toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "long",
    ...(d.getFullYear() !== now.getFullYear() ? { year: "numeric" } : {}) });
};

/** Payments grouped by day. The same list on a phone and a wide screen;
 *  everything else about a payment is one tap away in the panel. */
export function TxnList({ items, onOpen }: { items: Txn[]; onOpen: (id: string) => void }) {
  if (!items.length) return <Empty mood="asleep" title="No payments here" />;
  const days: [string, Txn[]][] = [];
  for (const t of items) {
    const name = dayName(t.date);
    if (days.at(-1)?.[0] === name) days.at(-1)![1].push(t); else days.push([name, [t]]);
  }
  return <>{days.map(([name, rows]) => (
    <section key={name}><h3 className="day">{name}</h3>
      <ul className="list">{rows.map((t) => (
        <li key={t.id}><button className="item" onClick={() => onOpen(t.id)}><Tile t={t} />
          <span className="what"><span className="name clip">{t.counterparty}</span>
            <span className={`meta clip ${t.needs_review ? "ask" : ""}`}>{t.needs_review ? "Needs an answer" : t.subcategory ?? t.category ?? humanize(t.transaction_type)}</span></span>
          <span className="end"><span className={`amt ${t.direction === "credit" ? "credit" : ""}`}>{t.direction === "credit" ? "+" : ""}{inr(t.amount, true)}</span>
            {t.status !== "success" ? <span className="meta">{t.status === "superseded" ? "Removed" : humanize(t.status)}</span> :
              !COUNTED.includes(t.accounting_treatment) && <span className="meta">Not spending</span>}</span>
        </button></li>))}</ul>
    </section>))}</>;
}

const DEBIT_TYPES = [
  ["purchase", "Purchase"], ["shared_expense", "Shared expense (others owe me)"], ["bill", "Bill"],
  ["subscription", "Subscription"], ["transfer", "Personal transfer"], ["gift", "Gift"], ["loan", "Loan I gave"],
  ["loan_repayment", "Repaying a loan I took"], ["own_transfer", "Transfer to my own account"],
  ["investment", "Investment"], ["card_bill_payment", "Credit card bill payment"], ["cash_withdrawal", "Cash withdrawal"],
  ["fee", "Fee / charge"], ["flat_expense", "For the flat"], ["flat_settlement", "Settling the flat"],
];
const CREDIT_TYPES = [
  ["reimbursement", "Reimbursement of a shared expense"], ["refund", "Refund"], ["cashback", "Cashback"],
  ["winnings", "Poker winnings"], ["income", "Income"],
  ["gift", "Gift received"], ["loan", "Loan I received"], ["loan_repayment", "Loan repaid to me"],
  ["own_transfer", "From my own account"], ["investment", "Investment redemption"], ["cash_deposit", "Cash I deposited"],
  ["flat_settlement", "Settling the flat"], ["transfer", "Personal transfer"],
];

export function TxnDrawer({ id, edit = false, onClose, onChanged }: { id: string | null; edit?: boolean; onClose: () => void; onChanged: () => void }) {
  const { data, error, reload } = useApi<any>(id ? `/transactions/${id}` : null);
  const { data: settings } = useApi<any>(id ? "/settings" : null);
  const { data: people } = useApi<any[]>(id ? "/people" : null);
  const [editing, setEditing] = useState(false);
  useEffect(() => { setEditing(edit); }, [id, edit]);
  const t = data?.id === id ? data : null;      // never show the previous payment while the next one loads
  const refresh = () => { reload(); onChanged(); };
  const [err, setErr] = useState<string | null>(null);
  const [sure, setSure] = useState(false);
  useEffect(() => { setErr(null); setSure(false); }, [id]);
  async function quick(path: string, method: string, body?: object, leave = false) {
    setErr(null);
    try { await api(path, { method, body: body && JSON.stringify(body) }); if (leave) { onChanged(); onClose(); } else refresh(); }
    catch (e: any) { setErr(e.message); }
  }
  const byFlatmate = t?.payment_method === "flat";
  return (
    <Sheet open={!!id} onClose={onClose} label={t ? `Payment: ${t.counterparty}` : "Payment"}>
      {!t ? <div className="stack"><div className="row" style={{ justifyContent: "flex-end" }}><button className="btn small" onClick={onClose}>Close</button></div>
        <Loading error={error} /></div> : (
        <div className="stack" style={{ gap: 20 }}>
          <div>
            <div className="row between" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
              <h1>{t.counterparty}</h1>
              <button className="btn small" onClick={onClose}>Close</button>
            </div>
            <div className={`big-amt ${t.direction === "credit" ? "credit" : ""}`}>{t.direction === "credit" ? "+" : ""}{inr(t.amount, true)}</div>
            <div className="sub">{(byFlatmate ? [fmtDate(t.date, true), "from the Flat page"] : [fmtDate(t.date, true), t.account, t.payment_method?.toUpperCase()]).filter(Boolean).join(", ")}</div>
          </div>

          {editing ? <CorrectionForm key={t.id} t={t} categories={settings?.categories ?? {}} people={people ?? []}
            onDone={() => { setEditing(false); refresh(); if (edit) onClose(); }} onCancel={() => edit ? onClose() : setEditing(false)} /> :
            t.needs_review && t.review_prompt ? <div className="prompt row between">{t.review_prompt}
              <button className="btn primary small" onClick={() => setEditing(true)}>Answer</button></div> :
            <div className="row between">
              <div><b>{[t.category, t.subcategory].filter(Boolean).join(", ") || humanize(t.transaction_type)}</b>
                <div className="muted">{COUNTED.includes(t.accounting_treatment) ? humanize(t.transaction_type) : `${humanize(t.transaction_type)}, not counted as spending`}</div></div>
              {!byFlatmate && <button className="btn small" onClick={() => setEditing(true)}>Change</button>}</div>}

          {!editing && t.flat && <div className="row between"><span>Split {t.flat.ways} ways. Your share is <b>{inr(t.flat.your_share, true)}</b>.</span>
            <button className="btn small" onClick={() => quick(`/transactions/${t.id}`, "PATCH", { transaction_type: "purchase" })}>Not for the flat</button></div>}
          {!editing && !t.flat && t.flat_ready && !t.needs_review && ["purchase", "bill", "transfer"].includes(t.transaction_type) &&
            <div><button className="btn" onClick={() => quick(`/transactions/${t.id}/resolve`, "POST", { option: "flat" })}>This was for the flat</button></div>}
          {err && <div className="error" role="alert">{err}</div>}

          {t.net_cost != null && t.net_cost !== t.amount && <div>Your share was <b>{inr(t.net_cost, true)}</b> after others paid you back.</div>}

          {t.reimbursements?.length > 0 && <div><h3>Who owes you</h3>
            <ul className="lines">{t.reimbursements.map((r: any) => (
              <li key={r.id}><span>{r.person ?? "Someone"}</span>
                <span>{r.status === "settled" ? <span className="badge good">Paid back</span> : <>{inr(r.amount_expected - r.amount_received)} to come</>}</span></li>))}</ul></div>}

          {t.receipt && <div>
            <h3>{humanize(t.receipt.provider)} receipt</h3>
            <div>Fare on the receipt: {inr(t.receipt.fare, true)}</div>
          </div>}

          {t.order && <OrderSection order={t.order} onUnlink={async () => {
            await api(`/orders/${t.order.id}/transaction`, { method: "PUT", body: JSON.stringify({ transaction_id: null }) });
            refresh();
          }} />}

          {!t.order && t.order_candidates?.length > 0 && <div>
            <h3>Is this one of these orders?</h3>
            <ul className="lines">{t.order_candidates.map((o: any) => (
              <li key={o.id}><span>{o.merchant}, {inr(o.total, true)}, {fmtDate(o.order_time)}</span>
                <button className="btn small" onClick={async () => {
                  await api(`/orders/${o.id}/transaction`, { method: "PUT", body: JSON.stringify({ transaction_id: t.id }) });
                  refresh();
                }}>Yes, link it</button></li>))}</ul>
          </div>}

          {t.related && <div><h3>Linked payment</h3>
            <div>{t.related.counterparty}, {inr(t.related.amount)} on {fmtDate(t.related.date)}</div></div>}

          <div>
            <More title="Why it was sorted this way">
              <ul className="evidence">{(t.classification_reason ?? []).map((r: string, i: number) => <li key={i}>{r}</li>)}</ul>
              <p className="sub">{t.classification_source === "manual" ? "You set this yourself." : `${Math.round(t.confidence * 100)}% sure.`}</p>
            </More>
            <More title="Bank details">
              <div className="stack">
                <dl className="kv">
                  <dt>Status</dt><dd>{t.status === "superseded" ? "Removed" : humanize(t.status)}</dd>
                  <dt>Paid to or from</dt><dd>{humanize(t.counterparty_type)}{t.counterparty_identifier && <>, <span className="mono">{t.counterparty_identifier}</span></>}</dd>
                  <dt>Bank reference</dt><dd className="mono">{t.bank_reference ?? "—"}</dd>
                  <dt>Counted as</dt><dd>{humanize(t.accounting_treatment)}</dd>
                  {t.source && <><dt>From</dt><dd>{t.source.sender}, “{t.source.subject}”</dd></>}
                </dl>
                <div className="raw">{t.raw_description}</div>
              </div>
            </More>
            {["manual", "cash"].includes(t.source_type) && <div style={{ marginTop: 16 }}>
              <button className="btn small" onClick={() => sure ? quick(`/transactions/${t.id}`, "DELETE", undefined, true) : setSure(true)}>{sure ? "Tap again to delete it" : "Delete"}</button></div>}
          </div>
        </div>
      )}
    </Sheet>
  );
}

function CorrectionForm({ t, categories, people, onDone, onCancel }:
  { t: any; categories: Record<string, string[]>; people: any[]; onDone: () => void; onCancel: () => void }) {
  const types = t.direction === "debit" ? DEBIT_TYPES : CREDIT_TYPES;
  const [type, setType] = useState<string>(types.some(([v]) => v === t.transaction_type) ? t.transaction_type : types[0][0]);
  const [category, setCategory] = useState<string>(t.category ?? "");
  const [subcategory, setSubcategory] = useState<string>(t.subcategory ?? "");
  const [personId, setPersonId] = useState<string>(t.person_id ?? "");
  const [newPerson, setNewPerson] = useState("");
  const [shareName, setShareName] = useState("");
  const [shareAmt, setShareAmt] = useState("");
  const [expenseId, setExpenseId] = useState("");
  const [rule, setRule] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const personal = ["transfer", "gift", "loan", "loan_repayment", "reimbursement", "shared_expense", "flat_settlement"].includes(type) || t.counterparty_type === "person";
  const needsCategory = ["purchase", "flat_expense", "shared_expense", "bill", "subscription", "refund", "fee", "gift", "transfer"].includes(type);
  const { data: expenses } = useApi<any>(type === "reimbursement" ? "/transactions?direction=debit&treatment=expense&limit=60" : null);
  const subs = useMemo(() => categories[category] ?? [], [categories, category]);

  async function save() {
    setSaving(true); setErr(null);
    try {
      await api(`/transactions/${t.id}`, { method: "PATCH", body: JSON.stringify({
        transaction_type: type,
        category: needsCategory ? (category || null) : undefined,
        subcategory: needsCategory ? (subcategory || null) : undefined,
        person_id: personId && personId !== "new" ? personId : undefined,
        new_person_name: personId === "new" && newPerson ? newPerson : undefined,
        shared_with: type === "shared_expense" && shareName && shareAmt ? [{ name: shareName, amount: Number(shareAmt) }] : [],
        expense_transaction_id: type === "reimbursement" && expenseId ? expenseId : undefined,
        create_rule: !personal && rule,
      }) });
      onDone();
    } catch (e: any) { setErr(e.message); } finally { setSaving(false); }
  }

  return (
    <div className="stack">
      <label className="field">What is this?
        <select className="input" value={type} onChange={(e) => setType(e.target.value)}>
          {types.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select></label>
      {needsCategory && <div className="row">
        <label className="field" style={{ flex: 1 }}>Category
          <select className="input" value={category} onChange={(e) => { setCategory(e.target.value); setSubcategory(""); }}>
            <option value="">—</option>{Object.keys(categories).map((c) => <option key={c}>{c}</option>)}
          </select></label>
        <label className="field" style={{ flex: 1 }}>Subcategory
          <select className="input" value={subcategory} onChange={(e) => setSubcategory(e.target.value)}>
            <option value="">—</option>{subs.map((s) => <option key={s}>{s}</option>)}
          </select></label>
      </div>}
      {personal && <label className="field">Person
        <select className="input" value={personId} onChange={(e) => setPersonId(e.target.value)}>
          <option value="">— not a person —</option>
          {people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          <option value="new">+ New person…</option>
        </select>
        {personId === "new" && <input className="input" placeholder="Name" value={newPerson} onChange={(e) => setNewPerson(e.target.value)} />}
        {t.counterparty_identifier && <span className="muted">{t.counterparty_identifier} will be linked to this person.</span>}
      </label>}
      {type === "shared_expense" && <div className="row">
        <label className="field" style={{ flex: 2 }}>Who owes you
          <input className="input" list="people-list" value={shareName} onChange={(e) => setShareName(e.target.value)} placeholder="Name" />
          <datalist id="people-list">{people.map((p) => <option key={p.id} value={p.name} />)}</datalist></label>
        <label className="field" style={{ flex: 1 }}>Amount
          <input className="input" type="number" value={shareAmt} onChange={(e) => setShareAmt(e.target.value)} /></label>
      </div>}
      {type === "reimbursement" && <label className="field">Which expense does this pay back?
        <select className="input" value={expenseId} onChange={(e) => setExpenseId(e.target.value)}>
          <option value="">—</option>
          {(expenses?.items ?? []).map((x: any) => <option key={x.id} value={x.id}>{fmtDate(x.date)} · {x.counterparty} · {inr(x.amount)}</option>)}
        </select></label>}
      {!personal && <label className="row" style={{ flexWrap: "nowrap", minHeight: 40 }}>
        <input type="checkbox" checked={rule} onChange={(e) => setRule(e.target.checked)} />
        <span>Always do this for {t.counterparty || "this shop"}, without asking</span></label>}
      {personal && <div className="sub">Transfers to people are asked until you have given the same answer five times. Loans and shared bills are always asked.</div>}
      {err && <div className="error" role="alert">{err}</div>}
      <div className="row"><button className="btn primary" disabled={saving} onClick={save}>{saving ? "Saving…" : "Save"}</button>
        <button className="btn" onClick={onCancel}>Cancel</button></div>
    </div>
  );
}


function OrderSection({ order, onUnlink }: { order: any; onUnlink: () => void }) {
  const extras = { ...order.fees, ...Object.fromEntries(Object.entries(order.discounts ?? {}).map(([k, v]: any) => [k, -v])) };
  return (
    <div>
      <h3>What you bought from {order.merchant}</h3>
      {order.items?.length > 0 ? <ul className="lines">
        {order.items.map((i: any) => <li key={i.id}>
          <span>{i.quantity !== 1 && <span className="muted">{i.quantity} × </span>}{i.name}</span>
          <span className="amt">{inr(i.total_price, true)}</span></li>)}
        {Object.entries(extras).map(([k, v]: any) => <li key={k} className="muted"><span>{humanize(k)}</span><span>{inr(v, true)}</span></li>)}
        <li><b>Order total</b><b>{inr(order.total, true)}</b></li>
      </ul> : <div className="muted">{inr(order.total, true)} in total. The email didn’t list the items.</div>}
      <button className="link" onClick={onUnlink}>This order isn’t for this payment</button>
    </div>
  );
}
