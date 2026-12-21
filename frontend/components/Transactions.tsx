"use client";
import { useEffect, useMemo, useState } from "react";
import { api, fmtDate, humanize, inr, useApi } from "@/lib/api";
import { Confidence, Drawer } from "./ui";

export type Txn = {
  id: string; date: string; amount: number; direction: "debit" | "credit"; counterparty: string;
  counterparty_type: string; category: string | null; subcategory: string | null; transaction_type: string;
  accounting_treatment: string; payment_method: string | null; classification_source: string | null;
  confidence: number; needs_review: boolean; review_prompt: string | null; status: string; account: string | null;
};

export function TxnTable({ items, onOpen, compact = false }: { items: Txn[]; onOpen: (id: string) => void; compact?: boolean }) {
  if (!items.length) return <div className="empty">No transactions.</div>;
  return (
    <table>
      <thead><tr>
        <th>Date</th><th>Merchant / person</th><th className="num">Amount</th>
        {!compact && <th>Direction</th>}<th>Category</th>{!compact && <th>Subcategory</th>}
        {!compact && <th>Method</th>}<th>Classification</th><th className="num">Confidence</th>
      </tr></thead>
      <tbody>
        {items.map((t) => (
          <tr key={t.id} className="clickable" onClick={() => onOpen(t.id)}>
            <td className="muted" style={{ whiteSpace: "nowrap" }}>{fmtDate(t.date)}</td>
            <td style={{ maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {t.counterparty}
              {t.status !== "success" && <> <span className="badge bad">{t.status}</span></>}
            </td>
            <td className={`num ${t.direction === "credit" ? "credit" : ""}`}>
              {t.direction === "credit" ? "+" : ""}{inr(t.amount, true)}</td>
            {!compact && <td className="muted">{humanize(t.direction)}</td>}
            <td>{t.category ?? <span className="muted">—</span>}</td>
            {!compact && <td className="muted">{t.subcategory ?? "—"}</td>}
            {!compact && <td className="muted">{t.payment_method?.toUpperCase() ?? "—"}</td>}
            <td>{t.needs_review ? <span className="badge warn">Needs review</span> :
              t.classification_source === "manual" ? <span className="badge">Manual</span> :
              <span className="badge">{humanize(t.classification_source ?? "auto")}</span>}
              {!["expense", "expense_reduction", "income", "unclassified"].includes(t.accounting_treatment) &&
                <> <span className="badge info" title="Not counted as expenditure">{humanize(t.accounting_treatment)}</span></>}
            </td>
            <td className="num"><Confidence value={t.confidence} source={t.classification_source} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const DEBIT_TYPES = [
  ["purchase", "Purchase"], ["shared_expense", "Shared expense (others owe me)"], ["bill", "Bill"],
  ["subscription", "Subscription"], ["transfer", "Personal transfer"], ["gift", "Gift"], ["loan", "Loan I gave"],
  ["loan_repayment", "Repaying a loan I took"], ["own_transfer", "Transfer to my own account"],
  ["investment", "Investment"], ["card_bill_payment", "Credit card bill payment"], ["cash_withdrawal", "Cash withdrawal"],
  ["fee", "Fee / charge"],
];
const CREDIT_TYPES = [
  ["reimbursement", "Reimbursement of a shared expense"], ["refund", "Refund"], ["income", "Income"],
  ["gift", "Gift received"], ["loan", "Loan I received"], ["loan_repayment", "Loan repaid to me"],
  ["own_transfer", "From my own account"], ["investment", "Investment redemption"], ["transfer", "Personal transfer"],
];

export function TxnDrawer({ id, onClose, onChanged }: { id: string | null; onClose: () => void; onChanged: () => void }) {
  const { data: t, reload } = useApi<any>(id ? `/transactions/${id}` : null);
  const { data: settings } = useApi<any>("/settings");
  const { data: people } = useApi<any[]>("/people");
  const [editing, setEditing] = useState(false);
  useEffect(() => { setEditing(false); }, [id]);
  if (!id) return null;
  return (
    <Drawer open={!!id} onClose={onClose}>
      {!t ? <div className="empty">Loading…</div> : (
        <div className="stack" style={{ gap: 18 }}>
          <div>
            <div className="row" style={{ justifyContent: "space-between" }}>
              <h1 style={{ fontSize: 20 }}>{t.counterparty}</h1>
              <button className="btn small" onClick={onClose}>Close</button>
            </div>
            <div style={{ fontSize: 26, fontWeight: 650, marginTop: 6 }} className={t.direction === "credit" ? "credit" : ""}>
              {t.direction === "credit" ? "+" : "−"}{inr(t.amount, true)}
            </div>
            <div className="sub">{fmtDate(t.date, true)} · {t.account} · {t.payment_method?.toUpperCase()}</div>
          </div>
          {t.needs_review && t.review_prompt && <div className="prompt">{t.review_prompt}</div>}

          <dl className="kv">
            <dt>Category</dt><dd>{t.category ?? "—"}{t.subcategory ? ` / ${t.subcategory}` : ""}</dd>
            <dt>Type</dt><dd>{humanize(t.transaction_type)}</dd>
            <dt>Accounting</dt><dd>{humanize(t.accounting_treatment)}</dd>
            <dt>Counterparty</dt><dd>{humanize(t.counterparty_type)}{t.counterparty_identifier ? <> · <span className="mono">{t.counterparty_identifier}</span></> : null}</dd>
            <dt>Status</dt><dd>{humanize(t.status)}</dd>
            <dt>Bank reference</dt><dd className="mono">{t.bank_reference ?? "—"}</dd>
            <dt>Confidence</dt><dd><Confidence value={t.confidence} /> via {humanize(t.classification_source)}</dd>
            {t.net_cost != null && t.net_cost !== t.amount && <><dt>Net personal cost</dt><dd><b>{inr(t.net_cost, true)}</b> after reimbursements</dd></>}
          </dl>

          <div>
            <h3>Why it was classified this way</h3>
            <ul className="evidence" style={{ paddingLeft: 18, margin: 0 }}>
              {(t.classification_reason ?? []).map((r: string, i: number) => <li key={i}>{r}</li>)}
            </ul>
          </div>

          {t.receipt && <div>
            <h3>Linked receipt</h3>
            <dl className="kv">
              <dt>Provider</dt><dd>{humanize(t.receipt.provider)}</dd>
              <dt>Actual fare</dt><dd>{inr(t.receipt.fare, true)}</dd>
              <dt>Bank outflow</dt><dd>{inr(t.amount, true)} (recorded in the ledger)</dd>
              <dt>Time apart</dt><dd>{t.receipt.minutes_apart} min</dd>
            </dl>
          </div>}

          {t.order && <OrderSection order={t.order} onUnlink={async () => {
            await api(`/orders/${t.order.id}/transaction`, { method: "PUT", body: JSON.stringify({ transaction_id: null }) });
            reload(); onChanged();
          }} />}

          {!t.order && t.order_candidates?.length > 0 && <div>
            <h3>Is this one of these orders?</h3>
            {t.order_candidates.map((o: any) => (
              <div key={o.id} className="row" style={{ justifyContent: "space-between", padding: "4px 0" }}>
                <span>{o.merchant} · {inr(o.total, true)} · {fmtDate(o.order_time, true)} <span className="muted mono">{o.order_ref}</span></span>
                <button className="btn small" onClick={async () => {
                  await api(`/orders/${o.id}/transaction`, { method: "PUT", body: JSON.stringify({ transaction_id: t.id }) });
                  reload(); onChanged();
                }}>Yes, link it</button>
              </div>))}
          </div>}

          {t.reimbursements?.length > 0 && <div>
            <h3>Reimbursements</h3>
            {t.reimbursements.map((r: any) => (
              <div key={r.id} className="row" style={{ justifyContent: "space-between" }}>
                <span>{r.person ?? "Someone"} owes {inr(r.amount_expected)}</span>
                <span className={`badge ${r.status === "settled" ? "good" : "warn"}`}>{humanize(r.status)} · {inr(r.amount_received)} received</span>
              </div>))}
          </div>}

          {t.related && <div><h3>Related transaction</h3>
            <div className="muted">{humanize(t.related.transaction_type)} · {t.related.counterparty} · {inr(t.related.amount)} on {fmtDate(t.related.date)}</div></div>}

          <div>
            <h3>Original bank text</h3>
            <div className="raw">{t.raw_description}</div>
            {t.source && <div className="sub" style={{ marginTop: 6 }}>Source: {t.source.provider} message from {t.source.sender} ·
              “{t.source.subject}” · parser <span className="mono">{t.source.parser}</span></div>}
          </div>

          {!editing ? <div className="row">
            <button className="btn primary" onClick={() => setEditing(true)}>{t.needs_review ? "Resolve" : "Correct classification"}</button>
          </div> : <CorrectionForm t={t} categories={settings?.categories ?? {}} people={people ?? []}
            onDone={() => { setEditing(false); reload(); onChanged(); }} onCancel={() => setEditing(false)} />}
        </div>
      )}
    </Drawer>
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
  const [rule, setRule] = useState(true);
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const personal = ["transfer", "gift", "loan", "loan_repayment", "reimbursement", "shared_expense"].includes(type) || t.counterparty_type === "person";
  const needsCategory = ["purchase", "shared_expense", "bill", "subscription", "refund", "fee", "gift", "transfer"].includes(type);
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
    <div className="card stack" style={{ background: "var(--surface-2)" }}>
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
      {!personal && <label className="row" style={{ fontSize: 13 }}>
        <input type="checkbox" checked={rule} onChange={(e) => setRule(e.target.checked)} />
        Remember this for future payments to {t.counterparty_identifier || t.counterparty_name || "this counterparty"}</label>}
      {personal && <div className="muted" style={{ fontSize: 12.5 }}>Transfers to people are asked each time — the same person can mean a loan one day and a shared bill the next.</div>}
      {err && <div className="error">{err}</div>}
      <div className="row"><button className="btn primary" disabled={saving} onClick={save}>Save</button>
        <button className="btn" onClick={onCancel}>Cancel</button></div>
    </div>
  );
}


function OrderSection({ order, onUnlink }: { order: any; onUnlink: () => void }) {
  const extras = { ...order.fees, ...Object.fromEntries(Object.entries(order.discounts ?? {}).map(([k, v]: any) => [k, -v])) };
  return (
    <div>
      <div className="row" style={{ justifyContent: "space-between" }}>
        <h3 style={{ margin: 0 }}>{order.merchant} order <span className="muted mono" style={{ fontWeight: 400 }}>{order.order_ref}</span></h3>
        <span className={`badge ${order.match_status === "matched" ? "good" : "warn"}`}>{humanize(order.match_status)}</span>
      </div>
      {order.items?.length > 0 ? <ul className="items" style={{ marginTop: 6 }}>
        {order.items.map((i: any) => <li key={i.id}>
          <span>{i.quantity !== 1 && <span className="muted">{i.quantity} × </span>}{i.name}
            {i.category && <span className="badge" style={{ marginLeft: 6 }}>{i.subcategory ?? i.category}</span>}</span>
          <span>{inr(i.total_price, true)}</span></li>)}
        {Object.entries(extras).map(([k, v]: any) => <li key={k} className="muted"><span>{humanize(k)}</span><span>{inr(v, true)}</span></li>)}
        <li><b>Order total</b><b>{inr(order.total, true)}</b></li>
      </ul> : <div className="muted">Total {inr(order.total, true)} · no item lines in the email</div>}
      {order.match_reason?.length > 0 && <div className="sub" style={{ marginTop: 6 }}>{order.match_reason.join(" · ")}</div>}
      <div className="row" style={{ marginTop: 8 }}><button className="btn small" onClick={onUnlink}>Not this payment</button></div>
    </div>
  );
}
