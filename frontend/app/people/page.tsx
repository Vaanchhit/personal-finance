"use client";
import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Card, Empty, Facts, Loading, More, PageHead, Sheet } from "@/components/ui";
import { TxnDrawer, TxnList } from "@/components/Transactions";
import { api, humanize, inr, ledgerChanged, useApi } from "@/lib/api";

/** Contact photos can make an export many times larger than the upload limit, and
 *  are never used: drop them before anything leaves the browser. */
async function withoutPhotos(file: File): Promise<Blob> {
  if (!/\.(vcf|vcard)$/i.test(file.name)) return file;
  let skipping = false;
  const kept = (await file.text()).split(/\r?\n/).filter((line) => {
    if (/^[ \t]/.test(line)) return !skipping;             // continuation of the previous line
    skipping = /^(?:[\w-]+\.)?(PHOTO|LOGO|SOUND)[;:]/i.test(line);
    return !skipping;
  });
  return new Blob([kept.join("\n")], { type: "text/vcard" });
}

function PeopleInner() {
  const params = useSearchParams(), router = useRouter();
  const sel = params.get("id"), sheet = params.get("import") ? "import" : params.get("add") ? "add" : null;
  const [all, setAll] = useState(false);
  const { data, error, reload } = useApi<any[]>(`/people${all ? "?include_contacts=true" : ""}`);
  const [find, setFind] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const detail = useApi<any>(sel ? `/people/${sel}` : null);
  const p = detail.data?.id === sel ? detail.data : null;
  const go = (q = "") => router.push(`/people${q}`, { scroll: false });
  const rows = (data ?? []).filter((x) => x.name.toLowerCase().includes(find.trim().toLowerCase())).slice(0, 200);
  const changed = () => { detail.reload(); reload(); ledgerChanged(); };

  return (
    <>
      {sel ? <PageHead title={p?.name ?? "People"}><button className="btn" onClick={() => go()}>All people</button></PageHead> :
        <PageHead title="People" sub="Who you send money to, who owes you, and what you owe.">
          <button className="btn" onClick={() => go("?import=1")}>Import contacts</button>
          <button className="btn" onClick={() => go("?add=1")}>Add someone</button></PageHead>}

      {sel ? (!p ? <Loading error={detail.error} /> : <Person p={p} onOpen={setOpen} />) : <div className="stack">
        <div className="row">
          <input className="input grow" style={{ flexBasis: 220 }} type="search" aria-label="Find a person" placeholder="Find a person…" value={find} onChange={(e) => setFind(e.target.value)} />
          <label className="row" style={{ minHeight: 40 }}><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />Include contacts I haven’t paid</label>
        </div>
        <Card flush>
          {!data ? <Loading error={error} /> : rows.length === 0 ? find ? <Empty mood="curious" title="No one by that name">Try a shorter search.</Empty> :
            <Empty title="No one here yet">People appear once you’ve sent or received money with them.</Empty> :
            <ul className="list" style={{ paddingTop: 6 }}>{rows.map((x) => {
              const owed = x.outstanding_reimbursements + x.they_owe_you_loans;
              return <li key={x.id}><button className="item" onClick={() => go(`?id=${x.id}`)}>
                <span className="tile initial" aria-hidden="true">{x.name.trim()[0]?.toUpperCase()}</span>
                <span className="what"><span className="name clip">{x.name}</span>
                  <span className="meta clip">{x.transaction_count ? `Sent ${inr(x.total_sent)}, received ${inr(x.total_received)}` : "No payments yet"}</span></span>
                <span className="end">{owed > 0 ? <span className="badge warn">Owes you {inr(owed)}</span> :
                  x.you_owe_them_loans > 0 ? <span className="badge bad">You owe {inr(x.you_owe_them_loans)}</span> :
                  x.unreviewed > 0 ? <span className="badge info">{x.unreviewed} to review</span> : null}</span></button></li>;
            })}</ul>}
        </Card>
      </div>}

      <Sheet open={sheet === "import"} onClose={() => go()} label="Import contacts"><Import onClose={() => go()} onDone={changed} /></Sheet>
      <Sheet open={sheet === "add"} onClose={() => go()} label="Add someone"><AddPerson onClose={() => go()} onDone={() => { reload(); go(); }} /></Sheet>
      <TxnDrawer id={open} onClose={() => setOpen(null)} onChanged={changed} />
    </>
  );
}

function Person({ p, onOpen }: { p: any; onOpen: (id: string) => void }) {
  const owed = p.outstanding_reimbursements + p.they_owe_you_loans, owe = p.you_owe_them_loans;
  return (
    <div className="page">
      <Card>
        {owed === owe ? <div className="big-amt" style={{ marginBottom: 12 }}>All settled</div> : <>
          <div className="muted">{owe > owed ? "You owe" : "Owes you"}</div>
          <div className="hero-value" style={{ fontSize: 56 }}>{inr(Math.abs(owed - owe))}</div></>}
        <Facts items={[{ label: "Sent", value: inr(p.total_sent) }, { label: "Received", value: inr(p.total_received) },
          ...(p.shared_expenses > 0 ? [{ label: "Their share of bills", value: inr(p.shared_expenses) }] : [])]} />
      </Card>
      {p.reimbursements.length > 0 && <Card title="Shared bills">
        <ul className="lines">{p.reimbursements.map((r: any) => <li key={r.id}>
          <span>{r.expense.counterparty} <span className="muted">their share {inr(r.amount_expected)}</span></span>
          {r.status === "settled" ? <span className="badge good">Paid back</span> : <span className="amt">{inr(r.amount_expected - r.amount_received)} to come</span>}</li>)}</ul>
      </Card>}
      <Card title="Payments" flush><TxnList items={p.transactions} onOpen={onOpen} /></Card>
      <More title="Details">
        <dl className="kv">
          {Object.entries(p.by_type).map(([k, v]: any) => <Row key={k} k={humanize(k)} v={inr(v)} />)}
          {p.identifiers.map((i: any) => <Row key={i.id} k={i.kind === "vpa" ? "UPI ID" : humanize(i.kind)} v={<span className="mono">{i.value}</span>} />)}
          {p.notes && <Row k="Notes" v={p.notes} />}
        </dl>
      </More>
    </div>
  );
}
const Row = ({ k, v }: { k: string; v: React.ReactNode }) => <><dt>{k}</dt><dd>{v}</dd></>;

function Import({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [imp, setImp] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  async function importFile(file: File) {
    setBusy(true); setImp(null);
    const fd = new FormData();
    try {
      fd.append("file", await withoutPhotos(file), file.name);
      setImp(await api("/people/import", { method: "POST", body: fd })); onDone(); }
    catch (e: any) { setImp({ error: e.message }); }
    finally { setBusy(false); }
  }
  return (
    <div className="stack">
      <div className="row between"><h1>Import contacts</h1><button className="btn small" onClick={onClose}>Close</button></div>
      <p className="sub">Ledger uses names and numbers to tell friends from shops. Photos are removed before anything is sent. Import again whenever your contacts change.</p>
      <h3 style={{ margin: "8px 0 0" }}>From a Mac or iPhone</h3>
      <div>Open Contacts on your Mac, press ⌘A, then choose File, Export, Export vCard.</div>
      <h3 style={{ margin: "8px 0 0" }}>From Google</h3>
      <div>Open contacts.google.com, choose Export, then vCard.</div>
      <label className="btn primary" style={{ position: "relative", marginTop: 8, opacity: busy ? .6 : 1 }}>{busy ? "Importing…" : "Choose the exported file"}
        <input type="file" style={{ position: "absolute", inset: 0, opacity: 0, width: "100%", cursor: "pointer" }} accept=".vcf,.vcard,.csv,text/vcard,text/csv" disabled={busy}
          onChange={(e) => { const f = e.target.files?.[0]; if (f) importFile(f); e.target.value = ""; }} /></label>
      <div aria-live="polite">{imp && (imp.error ? <div className="error">{imp.error}</div> :
        <div className="callout"><span><b>{imp.added} added</b>{imp.merged > 0 && `, ${imp.merged} already here`}{imp.skipped > 0 &&
          `, ${imp.skipped} skipped${imp.skipped_reasons ? ` (${Object.entries(imp.skipped_reasons).map(([k, v]) => `${v} ${k}`).join(", ")})` : ""}`}.
          {imp.transactions_linked > 0 && ` ${imp.transactions_linked} payments matched to people you know.`}</span></div>)}</div>
    </div>
  );
}

function AddPerson({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState(""), [ids, setIds] = useState("");
  const [err, setErr] = useState<string | null>(null);
  async function add(e: React.FormEvent) {
    e.preventDefault(); setErr(null);
    try { await api("/people", { method: "POST", body: JSON.stringify({ name, identifiers: ids.split(",").map((s) => s.trim()).filter(Boolean) }) }); onDone(); }
    catch (e: any) { setErr(e.message); }
  }
  return (
    <form className="stack" onSubmit={add}>
      <h1>Add someone</h1>
      <label className="field">Name<input className="input" required autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} /></label>
      <label className="field">UPI IDs or other names (optional, separate with commas)
        <input className="input" autoComplete="off" spellCheck={false} placeholder="riya@okaxis, Riya K…" value={ids} onChange={(e) => setIds(e.target.value)} /></label>
      {err && <div className="error" role="alert">{err}</div>}
      <div className="row"><button className="btn primary">Add person</button><button type="button" className="btn" onClick={onClose}>Cancel</button></div>
    </form>
  );
}

export default function People() {
  return <Suspense fallback={<Loading />}><PeopleInner /></Suspense>;
}
