"use client";
import Link from "next/link";
import { useState } from "react";
import { api, fmtDate, inr } from "@/lib/api";
import Anna from "./Anna";

type Fix = { id: string; counterparty: string; amount: number; direction: string; date: string; option: string; label: string; sure: boolean; why: string };
type Result = { checks: { kind: string; text: string; href?: string; action?: string; transaction_id?: string }[]; ai: { status: string; fixes: Fix[]; insights: string[] } };
const TROUBLE: Record<string, string> = {
  disabled: "The AI part isn’t switched on, so these are Ledger’s own checks.",
  capped: "Today’s AI limit is used up. Try again tomorrow.",
  error: "The AI couldn’t be reached. Try again in a minute.",
  invalid: "The AI’s answer made no sense, so it was thrown away. Try again.",
};

/** Runs only when pressed. Suggestions are saved one by one, when tapped. */
export default function Checkup({ onChanged, onOpen }: { onChanged: () => void; onOpen: (id: string) => void }) {
  const [res, setRes] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<Record<string, "saving" | "saved">>({});
  const [err, setErr] = useState<string | null>(null);

  async function run() {
    setBusy(true); setErr(null); setDone({});
    try { setRes(await api("/checkup", { method: "POST" })); } catch (e: any) { setErr(e.message); }
    setBusy(false);
  }
  async function save(list: Fix[]) {
    setErr(null);
    for (const f of list) {
      setDone((d) => ({ ...d, [f.id]: "saving" }));
      try { await api(`/transactions/${f.id}/resolve`, { method: "POST", body: JSON.stringify({ option: f.option }) }); setDone((d) => ({ ...d, [f.id]: "saved" })); }
      catch (e: any) { setDone(({ [f.id]: _, ...rest }) => rest); setErr(`Could not save ${f.counterparty}: ${e.message}`); break; }
    }
    onChanged();
  }
  async function undo(f: Fix) {
    try { await api(`/transactions/${f.id}/reopen`, { method: "POST" }); setDone(({ [f.id]: _, ...rest }) => rest); onChanged(); }
    catch (e: any) { setErr(`Could not undo: ${e.message}`); }
  }
  const sure = res?.ai.fixes.filter((f) => f.sure && !done[f.id]) ?? [];
  const nothing = res && !res.checks.length && !res.ai.fixes.length && !res.ai.insights.length;
  return (
    <section className="checkup" aria-label="Check my money" aria-busy={busy}>
      <div className="callout"><span><Anna size={44} body={false} mood={busy ? "thinking" : nothing ? "proud" : "curious"} />
        <span>{busy ? "Looking through your payments…" : res ? "Here’s what I found." : "Let me look for mistakes, money owed and quick answers."}</span></span>
        <button className="btn primary" disabled={busy} onClick={run}>{res ? "Check again" : "Check my money"}</button></div>
      {err && <div className="error" role="alert">{err}</div>}
      {res && !busy && <div className="card stack" aria-live="polite">
        {nothing && <div>Everything looks tidy.</div>}
        {res.ai.fixes.length > 0 && <div>
          <div className="card-head"><h2>Suggested answers</h2>
            {sure.length > 1 && <button className="btn small" onClick={() => save(sure)}>Save the {sure.length} sure ones</button>}</div>
          <ul className="fixes">{res.ai.fixes.map((f) => <li key={f.id}>
            <div className="grow"><b className="clip">{f.counterparty}</b> <span className="muted">{f.direction === "credit" ? "+" : ""}{inr(f.amount, true)}, {fmtDate(f.date)}</span>
              {f.why && <div className="sub" style={{ margin: 0 }}>{f.why}</div>}</div>
            {done[f.id] === "saved" ? <span className="row"><span className="badge good">{f.label}</span><button className="link" onClick={() => undo(f)}>Undo</button></span> :
              <button className={`chip ${f.sure ? "likely" : ""}`} disabled={!!done[f.id]} onClick={() => save([f])}>{f.label}{!f.sure && "?"}</button>}</li>)}</ul></div>}
        {(res.checks.length > 0 || res.ai.insights.length > 0) && <div><h2 style={{ marginBottom: 10 }}>Worth knowing</h2><ul className="notes">
          {res.checks.map((c, i) => <li key={i}>{c.text}{" "}
            {c.href ? <Link className="link" href={c.href}>{c.action}</Link> : c.transaction_id && <button className="link" onClick={() => onOpen(c.transaction_id!)}>Look at it</button>}</li>)}
          {res.ai.insights.map((x) => <li key={x}>{x}</li>)}</ul></div>}
        {TROUBLE[res.ai.status] && <p className="sub" style={{ margin: 0 }}>{TROUBLE[res.ai.status]}</p>}
      </div>}
    </section>
  );
}
