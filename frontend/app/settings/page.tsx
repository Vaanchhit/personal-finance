"use client";
import { Fragment, useEffect, useState } from "react";
import Link from "next/link";
import { Card, Loading, More, PageHead } from "@/components/ui";
import { api, fmtDate, humanize, useApi } from "@/lib/api";

const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "never");

/** Bank emails that added no payment, so a missed one can be spotted. */
function Skipped({ ingestion }: { ingestion: any }) {
  const { data, error } = useApi<any[]>("/emails/skipped");
  const [open, setOpen] = useState(false);
  useEffect(() => { if (window.location.hash === "#skipped") setOpen(true); }, []);
  useEffect(() => { if (open && data && window.location.hash === "#skipped") document.getElementById("skipped")?.scrollIntoView(); }, [open, data]);
  const unread = data?.filter((e) => e.unread).length ?? 0;
  return (
    <>
      {ingestion.unread_banks.length > 0 && <div className="prompt">Ledger saw emails from {ingestion.unread_banks.join(", ")} but doesn’t read them yet. Add those payments yourself for now.</div>}
      <div id="skipped"><More open={open} title={`Skipped bank emails${data ? ` (${data.length})` : ""}${unread ? `, ${unread} couldn’t be read` : ""}`}>
        <p className="sub" style={{ margin: "0 0 12px" }}>Bank emails from the last 60 days that added no payment. If one of these was a payment, add it yourself.</p>
        {!data ? <Loading error={error} /> : data.length === 0 ? <div className="muted">Nothing was skipped.</div> :
          <ul className="lines">{data.map((e) => <li key={e.id}>
            <span style={{ minWidth: 0, overflowWrap: "anywhere" }}>{e.subject ?? (e.unread ? "No subject" : "Subject not kept")}
              <span className="muted" style={{ display: "block" }}>{e.unread ? <b>{e.reason}</b> : e.reason}. {e.sender}, {fmtDate(e.received_at, true)}</span></span>
            {e.gmail_id && <a className="btn small" style={{ flexShrink: 0 }} href={`https://mail.google.com/mail/u/0/#all/${e.gmail_id}`} target="_blank" rel="noreferrer"
              aria-label={`Open in Gmail: ${e.subject ?? e.reason}`}>Open</a>}</li>)}</ul>}
        <div style={{ marginTop: 14 }}><Link className="btn" href="/transactions?add=1">Add a payment</Link></div>
      </More></div>
      <More title="Banks Ledger reads">
        <p style={{ margin: 0 }}><b>{ingestion.banks.join(", ")}</b>: read automatically.</p>
        <p style={{ margin: "8px 0 0" }}><b>Yes Bank and any other bank that emails from an address ending in .bank.in</b>: read too, and you confirm each payment.</p>
      </More>
    </>
  );
}

export default function Settings() {
  const { data, error, reload } = useApi<any>("/settings");
  const integ = useApi<any>("/integrations");
  const [sync, setSync] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    if (p.get("google") === "connected") setBanner("Gmail connected. The first check runs at the next scheduled time, or press Check now.");
    if (p.get("google") === "error") setBanner(`Gmail was not connected: ${p.get("reason") ?? "unknown error"}`);
    if (p.get("google")) window.history.replaceState(null, "", "/settings");
  }, []);
  const [m, setM] = useState({ name: "", category: "", subcategory: "", patterns: "" });
  const [email, setEmail] = useState({ sender: "", subject: "", body: "" });
  const [ingestResult, setIngestResult] = useState<any>(null);
  if (!data) return <><PageHead title="Settings" /><Loading error={error} /></>;
  const c = data.config;
  async function jobs() { const r = await api("/jobs/run", { method: "POST" }); setSync(`Done. ${r.subscriptions?.new ?? 0} new subscriptions, ${r.insights ?? 0} insights.`); }
  async function saveIds(id: string, value: string) {
    await api(`/accounts/${id}`, { method: "PATCH", body: JSON.stringify({ identifiers: value.split(",") }) }); reload();
  }
  async function toggleRule(id: string, is_active: boolean) {
    await api(`/rules/${id}`, { method: "PATCH", body: JSON.stringify({ is_active }) }); reload();
  }
  async function addMerchant() {
    await api("/merchants", { method: "POST", body: JSON.stringify({ ...m, subcategory: m.subcategory || null,
      patterns: m.patterns.split(",").map((s) => s.trim()).filter(Boolean) }) });
    setM({ name: "", category: "", subcategory: "", patterns: "" }); reload();
  }
  async function ingest() {
    try { setIngestResult(await api("/ingest/email", { method: "POST", body: JSON.stringify(email) })); }
    catch (e: any) { setIngestResult({ error: e.message }); }
  }
  return (
    <>
      <PageHead title="Settings" />
      {banner && <div className={banner.startsWith("Gmail connected") ? "prompt" : "error"} style={{ marginBottom: 16 }}>{banner}</div>}
      <div className="page">
        {!integ.data ? <Loading error={integ.error} /> : <Connections d={integ.data} reload={integ.reload} />}
        <Skipped ingestion={data.ingestion} />
        <Card title="Your accounts">
          <p className="sub" style={{ margin: "0 0 12px" }}>Add your own UPI IDs so moving money between your accounts isn’t counted as spending.</p>
          <div className="stack">{data.accounts.map((a: any) => <label key={a.id} className="field">{a.name} ({humanize(a.type).toLowerCase()})
            <input className="input" autoComplete="off" spellCheck={false} defaultValue={a.identifiers.join(", ")} placeholder="me@okhdfcbank…"
              onBlur={(e) => e.target.value !== a.identifiers.join(", ") && saveIds(a.id, e.target.value)} /></label>)}
            {data.accounts.length === 0 && <div className="muted">Accounts appear after the first bank alert.</div>}</div>
        </Card>
        <More title={`Always do this (${data.rules.length})`}>
          {data.rules.length === 0 ? <div className="muted">Nothing yet. Tick “Always do this” when you change a payment.</div> :
            <ul className="lines">{data.rules.map((r: any) => <li key={r.id} style={{ alignItems: "center" }}>
              <span style={{ opacity: r.is_active ? 1 : .55, overflowWrap: "anywhere" }}><b>{r.match_value}</b> is {[r.subcategory ?? r.category, humanize(r.transaction_type).toLowerCase()].filter(Boolean).join(", ")}
                <span className="muted"> used {r.times_applied} times</span></span>
              <button className="btn small" onClick={() => toggleRule(r.id, !r.is_active)}>{r.is_active ? "Turn off" : "Turn on"}</button></li>)}</ul>}
        </More>
        <More title={`Shops Ledger knows (${data.merchants.length})`}>
          <div className="cols">
            <label className="field">Shop name<input className="input" value={m.name} onChange={(e) => setM({ ...m, name: e.target.value })} /></label>
            <label className="field">Text in the bank alert (commas for several)<input className="input" value={m.patterns} onChange={(e) => setM({ ...m, patterns: e.target.value })} /></label>
            <label className="field">Category<select className="input" value={m.category} onChange={(e) => setM({ ...m, category: e.target.value, subcategory: "" })}>
              <option value="">Choose…</option>{Object.keys(data.categories).map((x) => <option key={x}>{x}</option>)}</select></label>
            <label className="field">Type<select className="input" value={m.subcategory} onChange={(e) => setM({ ...m, subcategory: e.target.value })}>
              <option value="">Any</option>{(data.categories[m.category] ?? []).map((x: string) => <option key={x}>{x}</option>)}</select></label>
          </div>
          <button className="btn" style={{ margin: "12px 0 16px" }} disabled={!m.name || !m.category || !m.patterns} onClick={addMerchant}>Add shop</button>
          <div className="row" style={{ gap: 6 }}>{data.merchants.map((x: any) => <span key={x.id} className="badge" title={x.patterns.join(", ")}>{x.name}: {x.subcategory ?? x.category}</span>)}</div>
        </More>
        <More title="Advanced">
          {integ.data && <Forwarding inbound={integ.data.inbound_email} reload={integ.reload} />}
          {integ.data && <Ai llm={integ.data.llm} />}
          <Tokens />
          <More title="How payments are matched">
            <dl className="kv">
              <dt>Asks you when</dt><dd>it is less than {Math.round(c.review_confidence_threshold * 100)}% sure</dd>
              <dt>Ride receipts</dt><dd>within ₹{c.receipt_amount_tolerance} and {c.receipt_time_window_minutes} minutes</dd>
              <dt>Shop orders</dt><dd>within ₹{c.order_amount_tolerance}, allowing wallets and coupons</dd>
              <dt>Contact names</dt><dd>at least {Math.round(c.contact_match_threshold * 100)}% alike</dd>
              <dt>Emails read</dt><dd>{Object.entries(data.ingestion.events).map(([k, v]) => `${v} ${k}`).join(", ") || "none"}; {data.ingestion.receipts} receipts, {data.ingestion.orders} orders</dd>
              <dt>Database</dt><dd>{c.database}, sign-in {c.auth_mode}</dd>
            </dl>
            <button className="btn" style={{ marginTop: 14 }} onClick={jobs}>Match everything again</button>
            {sync && <div className="sub" role="status">{sync}</div>}
          </More>
          <More title="Test an email">
            <div className="stack">
              <label className="field">Sender<input className="input" type="email" autoComplete="off" placeholder="alerts@hdfcbank.net…" value={email.sender} onChange={(e) => setEmail({ ...email, sender: e.target.value })} /></label>
              <label className="field">Email text<textarea className="input" rows={4} value={email.body} onChange={(e) => setEmail({ ...email, body: e.target.value })} /></label>
              <p className="sub" style={{ margin: 0 }}>This adds the payment to your ledger if it can be read.</p>
              <div><button className="btn" onClick={ingest} disabled={!email.sender || !email.body}>Read this email</button></div>
              {ingestResult && <pre className="raw">{JSON.stringify(ingestResult, null, 2)}</pre>}
            </div>
          </More>
        </More>
      </div>
    </>
  );
}

function Forwarding({ inbound, reload }: { inbound: any; reload: () => void }) {
  const [msg, setMsg] = useState<string | null>(null);
  async function rotate() {
    if (!confirm("Make a new address? The current one stops working.")) return;
    try { await api("/inbound/rotate", { method: "POST" }); setMsg("New address made."); reload(); } catch (e: any) { setMsg(e.message); }
  }
  return (
    <More title="Forward emails instead of connecting Gmail">
      <p className="sub" style={{ marginTop: 0 }}>Forward bank, ride and shop emails to this private address. Anyone who has it can add to your ledger, so keep it secret.</p>
      {inbound.address && <><h3 style={{ marginTop: 12 }}>Forward to</h3><div className="secret">{inbound.address}</div></>}
      <h3 style={{ marginTop: 12 }}>Webhook URL</h3><div className="secret">{inbound.webhook_url}</div>
      <div className="row" style={{ marginTop: 12 }}>
        <button className="btn small" onClick={() => { navigator.clipboard?.writeText(inbound.address ?? inbound.webhook_url); setMsg("Copied."); }}>Copy</button>
        <button className="btn small" onClick={rotate}>Make a new address</button></div>
      <div className="sub" role="status">{msg}</div>
    </More>
  );
}

function Ai({ llm }: { llm: any }) {
  return (
    <More title={`AI help (${llm.enabled ? "on" : "off"})`}>
      <p className="sub" style={{ marginTop: 0 }}>Used only when the built-in rules can’t read an email or a question. Personal details are masked first, and each new format is only asked about once.</p>
      <dl className="kv" style={{ marginTop: 12 }}>
        {llm.enabled && <><dt>Model</dt><dd>{llm.provider}, {llm.model}</dd></>}
        <dt>Today</dt><dd>{llm.calls_today} of {llm.daily_limit} calls</dd>
        <dt>This month</dt><dd>{llm.month.calls} calls, {llm.cache_hits} answered from memory</dd>
        {Object.entries(llm.month.by_purpose ?? {}).map(([k, v]: any) => <Fragment key={k}><dt>{humanize(k)}</dt><dd>{v.ok} worked, {v.failed} failed, {v.input_tokens + v.output_tokens} tokens</dd></Fragment>)}
      </dl>
      {!llm.enabled && <p className="sub">To turn it on, set LLM_PROVIDER=gemini (free) or anthropic on the server.</p>}
    </More>
  );
}

function Connections({ d, reload }: { d: any; reload: () => void }) {
  const g = d.google, wa = d.whatsapp;
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [number, setNumber] = useState(wa.number ?? "");
  const [link, setLink] = useState<string | null>(null);   // "From +91…, send LINK 123456 to …"
  async function run(label: string, fn: () => Promise<string>) {
    setBusy(true); setMsg(null);
    try { const r = await fn(); setMsg(`${label} ${r}`); reload(); }
    catch (e: any) { setMsg(`${label} failed: ${e.message}`); }
    finally { setBusy(false); }
  }
  async function connectGmail() {
    try { const { url } = await api<{ url: string }>("/integrations/google/start"); window.location.href = url; }
    catch (e: any) { setMsg(e.message); }
  }
  const waOn = wa.number && (wa.twilio_configured || wa.meta_configured);
  return (
    <>
      <Card title="Gmail" extra={g.connected ? <span className={`badge ${g.status === "connected" ? "good" : "bad"}`}>{g.status === "connected" ? "Connected" : "Needs attention"}</span> :
        <span className="badge">Not connected</span>}>
        {!g.configured ? <div className="muted">Gmail isn’t set up on the server yet. It needs GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET and TOKEN_ENCRYPTION_KEY.</div> : <>
          <p className="sub" style={{ margin: 0 }}>Reads bank alerts, ride receipts and shop orders. It can’t send or change anything.</p>
          {g.connected && <dl className="kv" style={{ marginTop: 14 }}>
            <dt>Account</dt><dd>{g.email ?? "—"}</dd>
            <dt>Last checked</dt><dd>{when(g.last_sync_at)}</dd>
            <dt>Next check</dt><dd>{g.cadence.due ? "at the next scheduled run" : when(g.cadence.next_due_at)} (every {g.cadence.interval_hours} hours)</dd>
            {g.backlog > 0 && <><dt>Catching up</dt><dd>{g.backlog} emails left</dd></>}
            {g.retry_queue > 0 && <><dt>Trying again</dt><dd>{g.retry_queue} emails</dd></>}
            {g.notice && <><dt>Note</dt><dd>{g.notice}</dd></>}
          </dl>}
          {g.last_error && <div className="error" style={{ marginTop: 12 }}>{g.status === "error" ? "Google stopped accepting the saved access. Connect Gmail again." : g.last_error}</div>}
          <div className="row" style={{ marginTop: 14 }}>
            {(!g.connected || g.status === "error") && <button className="btn primary" onClick={connectGmail}>Connect Gmail</button>}
            {g.connected && g.status !== "error" && <button className="btn" disabled={busy} onClick={() => run("Gmail check", () => api("/integrations/google/sync", { method: "POST" }).then((r: any) => {
              if (r.status === "ok") return "finished."; if (r.status === "busy") return "already running."; throw new Error(r.error ?? humanize(r.status)); }))}>{busy ? "Checking…" : "Check now"}</button>}
            {g.connected && <button className="btn" disabled={busy} onClick={() => confirm("Disconnect Gmail? The saved access is deleted.") &&
              run("Gmail", () => api("/integrations/google", { method: "DELETE" }).then(() => "disconnected."))}>Disconnect</button>}
          </div></>}
        {msg && <div className="sub" role="status">{msg}</div>}
      </Card>
      <More title={`WhatsApp check-ins (${waOn ? "on" : "off"})`}>
        <p className="sub" style={{ margin: "0 0 12px" }}>A message now and then asking what you spent in cash.</p>
        <label className="field" htmlFor="wa-number">Your WhatsApp number</label>
        <div className="row" style={{ marginTop: 5 }}>
          <input id="wa-number" className="input grow" type="tel" autoComplete="tel" placeholder="+91 98200 12345…" value={number} onChange={(e) => setNumber(e.target.value)} />
          <button className="btn" disabled={busy || number === (wa.number ?? "")}
            onClick={() => run("WhatsApp", () => api("/me", { method: "PATCH", body: JSON.stringify({ whatsapp_number: number }) })
              .then((r: any) => { setLink(r.link_instructions ?? null); return r.link_code ? "now confirm the number." : r.whatsapp_number ? "number saved." : "number removed."; }))}>Save</button>
        </div>
        {link && <div className="prompt" style={{ marginTop: 8 }}>{link}</div>}
        {!link && wa.pending_number && <div className="muted" style={{ marginTop: 8 }}>{wa.pending_number} is waiting for its LINK code. Save the number again for a new code.</div>}
        <More title="Connection details"><dl className="kv">
          <dt>Twilio</dt><dd>{wa.twilio_configured ? <>set up, sender <span className="mono">{wa.sender}</span></> : "not set up on the server"}</dd>
          <dt>Webhook</dt><dd className="mono">{wa.webhook_url}</dd>
          <dt>Replies</dt><dd>{wa.mode === "poll" ? "read at each scheduled run" : "instant"}</dd>
          <dt>24-hour window</dt><dd>{wa.in_24h_window ? "open" : wa.template_configured ? "closed, so your approved template is used" : "closed: send the bot any message to open it"}</dd>
          <dt>Last message</dt><dd>{when(wa.last_inbound_at)}</dd>
          <dt>Next check-in</dt><dd>{wa.reminder?.due ? "due now" : when(wa.reminder?.next_due_at)}</dd>
        </dl>
        {wa.recent.length > 0 && <div className="chat" style={{ marginTop: 12, maxHeight: 200 }}>
          {wa.recent.map((m: any, i: number) => m.in ? <div key={i} className="bubble me">{m.in}</div> :
            <div key={i} className="bubble bot">{m.out}{m.ok === false && <div className="muted">Not delivered: {m.error ?? m.skipped}</div>}</div>)}
        </div>}</More>
      </More>
    </>
  );
}

function Tokens() {
  const { data, reload } = useApi<any[]>("/tokens");
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function create() {
    setErr(null);
    try { const r = await api("/tokens", { method: "POST", body: JSON.stringify({ name }) }); setFresh(r.token); setName(""); reload(); }
    catch (e: any) { setErr(e.message); }
  }
  async function revoke(id: string) { await api(`/tokens/${id}`, { method: "DELETE" }); reload(); }
  return (
    <More title="Access tokens">
      <p className="sub" style={{ margin: "0 0 12px" }}>Let a script or an AI assistant read your ledger.</p>
      <div className="row">
        <input className="input" aria-label="Token name" placeholder="Claude desktop…" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn" disabled={!name.trim()} onClick={create}>Create token</button>
      </div>
      {err && <div className="error" style={{ marginTop: 10 }}>{err}</div>}
      {fresh && <div style={{ marginTop: 12 }}>
        <div className="prompt">Copy this token now — it won't be shown again. Send it as <span className="mono">Authorization: Bearer …</span></div>
        <div className="secret" style={{ marginTop: 8 }}>{fresh}</div>
        <div className="row" style={{ marginTop: 8 }}><button className="btn small" onClick={() => navigator.clipboard?.writeText(fresh)}>Copy</button>
          <button className="btn small" onClick={() => setFresh(null)}>Done</button></div>
      </div>}
      {data && data.length > 0 && <div className="scroll"><table style={{ marginTop: 12 }}><thead><tr><th>Name</th><th>Token</th><th>Created</th><th>Last used</th><th></th></tr></thead>
        <tbody>{data.map((t) => <tr key={t.id} style={{ opacity: t.revoked ? .5 : 1 }}>
          <td>{t.name}</td><td className="mono">{t.prefix}…</td><td>{fmtDate(t.created_at)}</td><td>{t.last_used_at ? fmtDate(t.last_used_at, true) : "never"}</td>
          <td>{t.revoked ? <span className="badge">Revoked</span> : <button className="btn small" onClick={() => revoke(t.id)}>Revoke</button>}</td></tr>)}</tbody></table></div>}
    </More>
  );
}
