"use client";
import { useState } from "react";
import { Card, Loading, PageHead } from "@/components/ui";
import { TxnDrawer, TxnTable } from "@/components/Transactions";
import { api, humanize, inr, useApi } from "@/lib/api";

export default function People() {
  const [showContacts, setShowContacts] = useState(false);
  const { data, error, reload } = useApi<any[]>(`/people${showContacts ? "?include_contacts=true" : ""}`);
  const [imp, setImp] = useState<any>(null);
  const [importing, setImporting] = useState(false);
  async function importFile(file: File) {
    setImporting(true); setImp(null);
    const fd = new FormData();
    fd.append("file", file);
    try { setImp(await api("/people/import", { method: "POST", body: fd })); reload(); }
    catch (e: any) { setImp({ error: e.message }); }
    finally { setImporting(false); }
  }
  const [sel, setSel] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [ids, setIds] = useState("");
  const detail = useApi<any>(sel ? `/people/${sel}` : null);
  async function add() {
    await api("/people", { method: "POST", body: JSON.stringify({ name, identifiers: ids.split(",").map((s) => s.trim()).filter(Boolean) }) });
    setName(""); setIds(""); reload();
  }
  return (
    <>
      <PageHead title="People" sub="A transfer to a friend is not necessarily an expense. Each person's ledger separates shared expenses, reimbursements, loans and gifts." />
      <div className="grid" style={{ gridTemplateColumns: "340px 1fr", alignItems: "start" }}>
        <div className="stack">
          <Card flush>
            {!data ? <Loading error={error} /> : data.length === 0 ? <div className="empty">No people yet.{!showContacts && " Imported contacts appear here once you transact with them."}</div> :
              data.map((p) => (
                <div key={p.id} onClick={() => setSel(p.id)} style={{ padding: "12px 18px", borderBottom: "1px solid #f0efec", cursor: "pointer",
                  background: sel === p.id ? "#f6f5f2" : undefined }}>
                  <div className="row" style={{ justifyContent: "space-between" }}><b style={{ fontWeight: 550 }}>{p.name}</b>
                    {p.unreviewed > 0 && <span className="badge warn">{p.unreviewed} to review</span>}</div>
                  <div className="sub">Sent {inr(p.total_sent)} · received {inr(p.total_received)}
                    {p.outstanding_reimbursements > 0 && <> · <span style={{ color: "var(--warn)" }}>owes you {inr(p.outstanding_reimbursements)}</span></>}</div>
                </div>))}
          </Card>
          <Card title="Import contacts" extra={<label className="muted row" style={{ gap: 4, fontSize: 12 }}>
            <input type="checkbox" checked={showContacts} onChange={(e) => setShowContacts(e.target.checked)} />show all</label>}>
            <div className="stack">
              <div className="sub" style={{ marginTop: 0 }}>Upload a .vcf (iPhone: Contacts → select all → Export; Android/Google
                Contacts: Export → vCard) or a .csv. Payee names on bank alerts are then matched to your contacts.</div>
              <input type="file" accept=".vcf,.vcard,.csv,text/vcard,text/csv" disabled={importing}
                onChange={(e) => { const f = e.target.files?.[0]; if (f) importFile(f); e.target.value = ""; }} />
              {importing && <div className="muted">Importing…</div>}
              {imp && (imp.error ? <div className="error">{imp.error}</div> :
                <div className="sub" style={{ marginTop: 0 }}>{imp.total} contacts read · <b>{imp.added}</b> added · {imp.merged} merged ·
                  {" "}{imp.skipped} skipped{imp.skipped_reasons ? ` (${Object.entries(imp.skipped_reasons).map(([k, v]) => `${v} ${k}`).join(", ")})` : ""}
                  {imp.transactions_linked > 0 && <> · {imp.transactions_linked} transactions linked</>}</div>)}
            </div>
          </Card>
          <Card title="Add a person">
            <div className="stack">
              <input className="input" placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} />
              <input className="input" placeholder="UPI IDs / aliases, comma separated" value={ids} onChange={(e) => setIds(e.target.value)} />
              <button className="btn primary" disabled={!name} onClick={add}>Add</button>
            </div>
          </Card>
        </div>
        <div>
          {!sel ? <Card><div className="empty">Select a person to see their ledger.</div></Card> : !detail.data ? <Loading error={detail.error} /> : (() => {
            const p = detail.data;
            return <div className="stack" style={{ gap: 16 }}>
              <div className="grid g3">
                <div className="card stat"><div className="label">Total sent</div><div className="value">{inr(p.total_sent)}</div></div>
                <div className="card stat"><div className="label">Total received</div><div className="value credit">{inr(p.total_received)}</div></div>
                <div className="card stat"><div className="label">Outstanding</div><div className="value">{inr(p.outstanding_reimbursements + p.they_owe_you_loans)}</div>
                  <div className="delta">{p.you_owe_them_loans > 0 ? `you owe ${inr(p.you_owe_them_loans)}` : "owed to you (shares + loans)"}</div></div>
              </div>
              <div className="grid g2">
                <Card title="Breakdown by type">
                  {Object.keys(p.by_type).length === 0 ? <div className="muted">—</div> :
                    <table><tbody>{Object.entries(p.by_type).map(([k, v]: any) => <tr key={k}><td>{humanize(k)}</td><td className="num">{inr(v)}</td></tr>)}
                      <tr><td>Shared expenses (their share)</td><td className="num">{inr(p.shared_expenses)}</td></tr></tbody></table>}
                </Card>
                <Card title="Identifiers">
                  {p.identifiers.map((i: any) => <div key={i.id} className="row"><span className="badge">{i.kind}</span><span className="mono">{i.value}</span></div>)}
                  {p.notes && <div className="sub" style={{ marginTop: 8 }}>{p.notes}</div>}
                </Card>
              </div>
              {p.reimbursements.length > 0 && <Card title="Shared expenses & reimbursements">
                <table><thead><tr><th>Expense</th><th className="num">Their share</th><th className="num">Received</th><th>Status</th></tr></thead>
                  <tbody>{p.reimbursements.map((r: any) => <tr key={r.id}><td>{r.expense.counterparty} · {inr(r.expense.amount)}</td>
                    <td className="num">{inr(r.amount_expected)}</td><td className="num">{inr(r.amount_received)}</td>
                    <td><span className={`badge ${r.status === "settled" ? "good" : "warn"}`}>{humanize(r.status)}</span></td></tr>)}</tbody></table>
              </Card>}
              <Card title="Transaction history" flush><TxnTable items={p.transactions} onOpen={setOpen} compact /></Card>
            </div>;
          })()}
        </div>
      </div>
      <TxnDrawer id={open} onClose={() => setOpen(null)} onChanged={() => { detail.reload(); reload(); }} />
    </>
  );
}
