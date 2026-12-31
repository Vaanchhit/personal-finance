"use client";
import { useState } from "react";
import { TxnDrawer } from "@/components/Transactions";
import { Card, Empty, Facts, Loading, More, PageHead } from "@/components/ui";
import Anna from "@/components/Anna";
import { api, fmtDate, inr, ledgerChanged, monthName, shiftMonth, thisMonth, useApi } from "@/lib/api";

type Mate = { id: string; name: string; owes_you: number; moved_out: boolean };
const first = (n: string) => n.split(" ")[0];

export default function Flat() {
  const [month, setMonth] = useState(thisMonth());
  const { data, error, reload } = useApi<any>(`/flat?month=${month}`);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [gone, setGone] = useState<Set<string>>(new Set());
  const [settling, setSettling] = useState<Mate | null>(null);
  const changed = () => { reload(); ledgerChanged(); };

  async function act(path: string, body?: object, method = "POST") {
    setErr(null);
    try { await api(path, { method, body: body && JSON.stringify(body) }); changed(); return true; }
    catch (e: any) { setErr(e.message); return false; }
  }
  if (!data) return <><PageHead title="Flat" /><Loading error={error} /></>;
  if (!data.members.length) return <><PageHead title="Flat" sub="Share costs with the people you live with, and always know who owes whom." />
    <Card><div className="stack"><h2>Who do you live with?</h2><Setup data={data} onSaved={changed} /></div></Card></>;

  const net = data.net, ways = data.members.length + 1, now = month === thisMonth();
  const maybe = data.maybe.filter((t: any) => !gone.has(t.id));
  const answer = async (id: string, yes: boolean) => {
    setGone((g) => new Set(g).add(id));
    if (!await (yes ? act(`/transactions/${id}/resolve`, { option: "flat" }) : act(`/flat/mine/${id}`)))
      setGone((g) => { const n = new Set(g); n.delete(id); return n; });
  };
  return (
    <>
      <PageHead title="Flat"><div className="month">
        <button aria-label="Previous month" onClick={() => setMonth(shiftMonth(month, -1))}>‹</button>
        <b aria-live="polite">{monthName(month)}</b>
        <button aria-label="Next month" disabled={now} onClick={() => setMonth(shiftMonth(month, 1))}>›</button></div></PageHead>
      <div className="page">
        <section className="hero slim">
          <div className="hero-top"><div>
            <div className="muted">{Math.abs(net) < 1 ? "You and your flatmates" : net < 0 ? `You owe, ${now ? "to pay by" : "as of"} ${fmtDate(data.due)}` : `They owe you, as of ${now ? "today" : fmtDate(data.due)}`}</div>
            <div className="hero-value" style={{ "--n": Math.abs(net) < 1 ? 8 : inr(Math.abs(net)).length } as React.CSSProperties}>{Math.abs(net) < 1 ? "All even" : inr(Math.abs(net))}</div></div>
            <Anna mood={net < -1 ? "thinking" : net > 1 ? "happy" : "proud"} size={104} /></div>
          <ul className="lines">{data.people.map((p: Mate) => <li key={p.id}>
            <span className="clip">{p.name}{p.moved_out && <span className="muted"> (moved out)</span>}</span>
            <span className="row" style={{ flexWrap: "nowrap" }}><span>{Math.abs(p.owes_you) < 1 ? "Even" : p.owes_you < 0 ? <>you owe <b>{inr(-p.owes_you)}</b></> : <>owes you <b>{inr(p.owes_you)}</b></>}</span>
              {now && Math.abs(p.owes_you) >= 1 && <button className="on-panel" onClick={() => setSettling(settling?.id === p.id ? null : p)}>Settle</button>}</span></li>)}</ul>
        </section>
        {settling && <Settle key={settling.id} mate={settling} onCancel={() => setSettling(null)}
          onSave={async (amount, received) => { if (await act("/flat/settle", { person_id: settling.id, amount, received })) setSettling(null); }} />}
        {err && <div className="error" role="alert">{err}</div>}

        {now && <AddItem data={data} ways={ways} onAdd={(b) => act("/flat/items", b)} />}

        {maybe.length > 0 && <Card title="Were these for the flat?" flush>{maybe.map((t: any) => (
          <div key={t.id} className="review-item"><div className="review-head"><b className="clip">{t.counterparty}</b><b className="amt">{inr(t.amount, true)}</b></div>
            <div className="sub">{t.subcategory}, {fmtDate(t.date)}</div>
            <div className="chips"><button className="chip likely" onClick={() => answer(t.id, true)}>For the flat</button>
              <button className="chip" onClick={() => answer(t.id, false)}>Just me</button></div></div>))}</Card>}

        <Card><Facts items={[{ label: `The flat cost in ${monthName(month, false)}`, value: inr(data.month.flat_total) },
          { label: "Your share", value: inr(data.month.your_share), note: "counted in your spending" }]} /></Card>
        <Card title={monthName(month)} flush>{data.items.length === 0 ? <Empty mood="asleep" title="Nothing for the flat yet" /> :
          <ul className="list">{data.items.map((i: any) => <li key={i.id}><button className="item" onClick={() => setOpen(i.id)}>
            <span className="what"><span className="name clip">{i.what}</span><span className="meta clip">{i.settled ? "Not spending" : i.paid_by ? `${first(i.paid_by)} paid` : "You paid"}, {fmtDate(i.date)}</span></span>
            <span className="end"><span className={`amt ${i.settled === "received" ? "credit" : ""}`}>{inr(i.settled ? i.total : i.total ?? i.your_share, true)}</span>
              {!i.settled && <span className="meta">yours {inr(i.your_share, true)}</span>}</span></button></li>)}</ul>}</Card>
        <More title="Flatmates and househelp"><Setup data={data} onSaved={changed} /></More>
      </div>
      <TxnDrawer id={open} onClose={() => setOpen(null)} onChanged={changed} />
    </>
  );
}

function AddItem({ data, ways, onAdd }: { data: any; ways: number; onAdd: (b: object) => Promise<boolean> }) {
  const [who, setWho] = useState<string | null>(data.members[0].id);
  const [amount, setAmount] = useState("");
  const [kind, setKind] = useState("groceries");
  const [note, setNote] = useState("");
  const [mine, setMine] = useState(false);
  const [busy, setBusy] = useState(false);
  const n = Number(amount), share = mine && who ? n : n / ways;
  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true);
    if (await onAdd({ amount: n, paid_by: who, kind, note: note || null, share_only: !!who && mine })) { setAmount(""); setNote(""); }
    setBusy(false);
  }
  return (
    <Card title="Someone paid for the flat">
      <form className="stack" onSubmit={save}>
        <div className="chips" style={{ marginTop: 0 }} role="group" aria-label="Who paid?">
          {data.members.map((m: any) => <button type="button" key={m.id} className="chip" aria-pressed={who === m.id} onClick={() => setWho(m.id)}>{first(m.name)}</button>)}
          <button type="button" className="chip" aria-pressed={who === null} onClick={() => setWho(null)}>Me, in cash</button>
        </div>
        <div className="row" style={{ alignItems: "flex-end" }}>
          <label className="field" style={{ flex: "1 1 110px" }}>Amount
            <input className="input" inputMode="decimal" autoComplete="off" placeholder="₹" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} /></label>
          <label className="field" style={{ flex: "1 1 140px" }}>For
            <select className="input" value={kind} onChange={(e) => setKind(e.target.value)}>{data.kinds.map((k: any) => <option key={k.id} value={k.id}>{k.label}</option>)}</select></label>
          <label className="field" style={{ flex: "2 1 160px" }}>Note (optional)
            <input className="input" autoComplete="off" value={note} maxLength={80} onChange={(e) => setNote(e.target.value)} /></label>
        </div>
        {who && <div className="tabs" role="group" aria-label="What is this amount?" style={{ alignSelf: "flex-start" }}>
          <button type="button" aria-pressed={!mine} onClick={() => setMine(false)}>Split {ways} ways</button>
          <button type="button" aria-pressed={mine} onClick={() => setMine(true)}>Only my share</button></div>}
        <div><button className="btn primary" disabled={busy || !(n > 0)}>{n > 0 ? who ? `Add, I owe ${inr(share, true)}` : `Add, they owe ${inr(n - share, true)}` : "Add"}</button></div>
        <p className="sub" style={{ margin: 0 }}>Paid by UPI or card yourself? It arrives from your bank, so tap “For the flat” on that payment instead.</p>
      </form>
    </Card>
  );
}

function Settle({ mate, onSave, onCancel }: { mate: Mate; onSave: (amount: number, received: boolean) => void; onCancel: () => void }) {
  const [amount, setAmount] = useState(String(Math.abs(mate.owes_you)));
  const theyPay = mate.owes_you > 0, n = Number(amount), name = first(mate.name);
  return (
    <Card title={`Settle with ${name}`}>
      <div className="stack">
        <p className="sub" style={{ margin: 0 }}>{theyPay ? `If ${name} pays by UPI` : "If you pay by UPI"}, do nothing here. The payment shows up in Review, with “Settling the flat” ready to tap.</p>
        <label className="field" style={{ maxWidth: 200 }}>Settled in cash
          <input className="input" inputMode="decimal" value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d.]/g, ""))} /></label>
        <div className="row"><button className="btn primary" disabled={!(n > 0)} onClick={() => onSave(n, theyPay)}>{theyPay ? `${name} gave me cash` : `I gave ${name} cash`}</button>
          <button className="btn" onClick={onCancel}>Cancel</button></div>
      </div>
    </Card>
  );
}

function Setup({ data, onSaved }: { data: any; onSaved: () => void }) {
  const { data: people } = useApi<any[]>("/people?include_contacts=true");
  const [mates, setMates] = useState<string[]>(data.members.map((m: any) => m.name));
  const [always, setAlways] = useState<{ name: string; kind: string }[]>(data.always);
  const [name, setName] = useState("");
  const [payee, setPayee] = useState("");
  const [kind, setKind] = useState("househelp");
  const [msg, setMsg] = useState<{ bad: boolean; text: string } | null>(null);
  const add = (list: string[], v: string) => v.trim() && !list.some((x) => x.toLowerCase() === v.trim().toLowerCase()) ? [...list, v.trim()] : list;
  async function save() {
    const members = add(mates, name);
    const list = payee.trim() ? [...always.filter((a) => a.name.toLowerCase() !== payee.trim().toLowerCase()), { name: payee.trim(), kind }] : always;
    setMsg(null);
    try {
      const r = await api("/flat", { method: "PUT", body: JSON.stringify({ members, always: list }) });
      setMates(members); setAlways(list); setName(""); setPayee("");
      setMsg({ bad: false, text: r.cleared ? `Saved, and ${r.cleared} waiting payment${r.cleared > 1 ? "s" : ""} sorted.` : "Saved." });
      onSaved();
    } catch (e: any) { setMsg({ bad: true, text: e.message }); }
  }
  const label = (k: string) => data.kinds.find((x: any) => x.id === k)?.label ?? k;
  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="stack" style={{ gap: 10 }}>
        {mates.length > 0 && <div className="chips" style={{ marginTop: 0 }}>{mates.map((m) => <button key={m} className="chip" aria-label={`Remove ${m}`} onClick={() => setMates(mates.filter((x) => x !== m))}>{m} ✕</button>)}</div>}
        <form className="row" style={{ alignItems: "flex-end" }} onSubmit={(e) => { e.preventDefault(); setMates(add(mates, name)); setName(""); }}>
          <label className="field grow">Flatmate’s name
            <input className="input" list="flat-people" autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} /></label>
          <button className="btn" disabled={!name.trim()}>Add another</button></form>
        <datalist id="flat-people">{(people ?? []).map((p) => <option key={p.id} value={p.name} />)}</datalist>
        <p className="sub" style={{ margin: 0 }}>Leave yourself out. {mates.length + (name.trim() ? 1 : 0) > 0 && <>Costs are split <b>{mates.length + (name.trim() ? 1 : 0) + 1} ways</b>.</>}</p>
      </div>
      <div className="stack" style={{ gap: 10 }}>
        <div><b>Always for the flat</b><p className="sub" style={{ margin: 0 }}>Househelp, or a shop you only use for the flat. Payments to them split themselves. Write the name the way your bank shows it.</p></div>
        {always.length > 0 && <ul className="lines">{always.map((a) => <li key={a.name}><span className="clip">{a.name} <span className="muted">{label(a.kind)}</span></span>
          <button className="link" onClick={() => setAlways(always.filter((x) => x !== a))}>Remove</button></li>)}</ul>}
        <div className="row"><input className="input" style={{ flex: "2 1 180px" }} aria-label="Name" placeholder="Name" value={payee} onChange={(e) => setPayee(e.target.value)} />
          <select className="input" style={{ flex: "1 1 140px" }} aria-label="What for" value={kind} onChange={(e) => setKind(e.target.value)}>{data.kinds.map((k: any) => <option key={k.id} value={k.id}>{k.label}</option>)}</select></div>
      </div>
      {msg && <div className={msg.bad ? "error" : "sub"} role="status">{msg.text}</div>}
      <div><button className="btn primary" disabled={!mates.length && !name.trim()} onClick={save}>Save</button></div>
    </div>
  );
}
