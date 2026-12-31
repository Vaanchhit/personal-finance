"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, fmtDate, inr, useApi } from "@/lib/api";
import Anna from "./Anna";
import { Card, Empty, Loading } from "./ui";
import type { Txn } from "./Transactions";

type Option = { id: string; label: string; why: string | null; needs: "people" | "flatmate" | null };
type Item = Txn & { suggest: { question: string; highlight: boolean; options: Option[]; more: Option[] } };
type Done = { id: string; text: string; also: number };

/** One tap per payment. The server ranks the buttons (backend classification/suggest.py). */
export default function ReviewQueue({ items, error, onReload, onMore }:
  { items: Item[] | null; error: string | null; onReload: () => void; onMore: (id: string) => void }) {
  const [hidden, setHidden] = useState<Set<string>>(new Set());   // answered; gone before the reload confirms it
  const [splitting, setSplitting] = useState<string | null>(null);
  const [wide, setWide] = useState<string | null>(null);          // showing every button
  const [settling, setSettling] = useState<{ id: string; o: Option } | null>(null);
  const [done, setDone] = useState<Done | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const { data: people } = useApi<any[]>("/people?include_contacts=true");

  // after an app update, waiting items are re-checked once with the new rules
  useEffect(() => {
    api("/review/recheck", { method: "POST" }).then((r) => { if (r.cleared) onReload(); }).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const show = (id: string) => setHidden((h) => { const n = new Set(h); n.delete(id); return n; });

  async function answer(t: Item, o: Option, split_with: string[] = [], flatmate?: string) {
    setErr(null); setSplitting(null); setSettling(null); setWide(null);
    setHidden((h) => new Set(h).add(t.id));
    try {
      const r = await api(`/transactions/${t.id}/resolve`, { method: "POST", body: JSON.stringify({ option: o.id, split_with, flatmate }) });
      const label = o.id === "accept" ? (r.transaction.subcategory ?? r.transaction.category) : o.label;
      setDone({ id: t.id, text: `${inr(t.amount, true)} ${t.counterparty} → ${label}`, also: r.also_resolved });
      onReload();
    } catch (e: any) { show(t.id); setErr(`Could not save ${t.counterparty}: ${e.message}`); }
  }
  async function undo(d: Done) {
    setErr(null);
    try { await api(`/transactions/${d.id}/reopen`, { method: "POST" }); setDone(null); show(d.id); onReload(); }
    catch (e: any) { setErr(`Could not undo: ${e.message}`); }
  }

  if (!items) return <Card flush><Loading error={error} /></Card>;
  const rows = items.filter((t) => !hidden.has(t.id));
  const [first, ...rest] = rows;
  const tap = (t: Item, o: Option) => o.needs === "people" ? setSplitting(t.id) : o.needs === "flatmate" ? setSettling({ id: t.id, o }) : answer(t, o);
  const all = (t: Item) => [...t.suggest.options, ...(wide === t.id ? t.suggest.more : [])];
  const choices = (t: Item) => settling?.id === t.id
    ? <Flatmates label={t.direction === "debit" ? "Who did you pay?" : "Who paid you?"} onPick={(id) => answer(t, settling.o, [], id)} onCancel={() => setSettling(null)} />
    : splitting === t.id
    ? <Split t={t} people={people ?? []} onCancel={() => setSplitting(null)}
        onSave={(names) => answer(t, all(t).concat(t.suggest.more).find((o) => o.needs === "people")!, names)} />
    : <div className="chips">
        {all(t).map((o, i) => (
          <button key={o.id} title={o.why ?? undefined} className={`chip ${i === 0 && t.suggest.highlight ? "likely" : ""}`}
            onClick={() => tap(t, o)}>{o.label}</button>))}
        {wide === t.id ? <button className="chip more" onClick={() => onMore(t.id)}>Something else…</button>
          : <button className="chip more" aria-expanded={false} onClick={() => setWide(t.id)}>More…</button>}
      </div>;
  const amount = (t: Item) => `${t.direction === "credit" ? "+" : ""}${inr(t.amount, true)}`;
  const noContacts = people && !people.some((p) => p.source === "contacts");
  return (
    <>
      {noContacts && rows.length > 0 && <div className="prompt" style={{ marginBottom: 12 }}>
        Your contacts aren’t loaded, so friends look like strangers here. <Link href="/people?import=1">Import them once</Link> to
        tell the two apart.</div>}
      {err && <div className="error" role="alert" style={{ marginBottom: 12 }}>{err}</div>}
      {!first ? <Card><Empty mood={done ? "proud" : "asleep"} title="All caught up">New payments that need an answer will show up here.</Empty></Card> :
        <section className="asking" aria-label="Next payment">
          <Anna key={first.id} mood={first.amount >= 5000 ? "surprised" : "curious"} size={132} />
          <div className="speech">
            <div className="who"><b className="clip" title={first.counterparty}>{first.counterparty}</b><span>{fmtDate(first.date)}</span></div>
            <div className={`big-amt ${first.direction === "credit" ? "credit" : ""}`}>{amount(first)}</div>
            <div className="q">{first.suggest.question}</div>
            {choices(first)}
          </div>
        </section>}
      {rest.length > 0 && <Card title={`${rest.length} more`} flush>{rest.map((t) => (
        <div key={t.id} className="review-item">
          <div className="review-head"><b className="clip" title={t.counterparty}>{t.counterparty}</b>
            <b className={`amt ${t.direction === "credit" ? "credit" : ""}`}>{amount(t)}</b></div>
          <div className="sub">{fmtDate(t.date)}. {t.suggest.question}</div>
          {choices(t)}
        </div>))}</Card>}
      {done && <div className="toast" role="status">
        <span><Anna mood="happy" size={30} body={false} />{done.text}{done.also > 0 && ` (and ${done.also} more like it)`}</span>
        <button onClick={() => undo(done)}>Undo</button>
        <button aria-label="Dismiss" onClick={() => setDone(null)}>✕</button>
      </div>}
    </>
  );
}

function Flatmates({ label, onPick, onCancel }: { label: string; onPick: (id: string) => void; onCancel: () => void }) {
  const { data } = useApi<any>("/flat");
  return <div style={{ marginTop: 10 }}><div className="sub">{label}</div><div className="chips">
    {(data?.people ?? []).map((p: any) => <button key={p.id} className="chip" onClick={() => onPick(p.id)}>{p.name}</button>)}
    <button className="chip more" onClick={onCancel}>Cancel</button></div></div>;
}

function Split({ t, people, onSave, onCancel }: { t: Item; people: any[]; onSave: (names: string[]) => void; onCancel: () => void }) {
  const [names, setNames] = useState<string[]>([]);
  const [text, setText] = useState("");
  const add = (n: string) => {
    const v = n.trim();
    if (v && !names.some((x) => x.toLowerCase() === v.toLowerCase())) setNames([...names, v]);
    setText("");
  };
  const all = text.trim() ? [...names, text.trim()] : names;
  return (
    <div className="stack" style={{ marginTop: 10, gap: 8 }}>
      <div className="chips" style={{ marginTop: 0 }}>
        {names.map((n) => <button key={n} className="chip likely" aria-label={`Remove ${n}`} onClick={() => setNames(names.filter((x) => x !== n))}>{n} ✕</button>)}
        <input className="input" autoFocus autoComplete="off" aria-label="Who else shared this?" list={`split-${t.id}`} placeholder={names.length ? "Add another…" : "Who was there?"} value={text}
          onChange={(e) => people.some((p) => p.name === e.target.value) ? add(e.target.value) : setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === ",") { e.preventDefault(); add(text); } }} />
        <datalist id={`split-${t.id}`}>{people.map((p) => <option key={p.id} value={p.name} />)}</datalist>
      </div>
      <div className="row">
        <button className="btn primary" disabled={!all.length} onClick={() => onSave(all)}>
          {all.length ? `Split equally · ${inr(t.amount / (all.length + 1), true)} each` : "Split equally"}</button>
        <button className="btn" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}
