"use client";
import { Fragment, useEffect, useState } from "react";
import { Card, Loading, PageHead } from "@/components/ui";
import { api, fmtDate, humanize, useApi } from "@/lib/api";

const when = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString("en-IN") : "never");

export default function Settings() {
  const { data, error, reload } = useApi<any>("/settings");
  const integ = useApi<any>("/integrations");
  const [sync, setSync] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    if (p.get("google") === "connected") setBanner("Gmail connected. The first sync runs on the next scheduled tick, or press Sync now.");
    if (p.get("google") === "error") setBanner(`Gmail was not connected: ${p.get("reason") ?? "unknown error"}`);
    if (p.get("google")) window.history.replaceState(null, "", "/settings");
  }, []);
  const [m, setM] = useState({ name: "", category: "", subcategory: "", patterns: "" });
  const [email, setEmail] = useState({ sender: "", subject: "", body: "" });
  const [ingestResult, setIngestResult] = useState<any>(null);
  if (!data) return <><PageHead title="Settings" /><Loading error={error} /></>;
  const c = data.config;
  async function jobs() { const r = await api("/jobs/run", { method: "POST" }); setSync(`Jobs ran: ${JSON.stringify(r)}`); }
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
      {!integ.data ? <Loading error={integ.error} /> : <Connections d={integ.data} reload={integ.reload} />}
      <div style={{ height: 16 }} />
      <Tokens />
      <div style={{ height: 16 }} />
      <div className="grid g2" style={{ marginBottom: 16, alignItems: "start" }}>
        <Card title="Ledger engine">
          <dl className="kv">
            <dt>Review threshold</dt><dd>confidence below {Math.round(c.review_confidence_threshold * 100)}% goes to review</dd>
            <dt>Receipt matching</dt><dd>±₹{c.receipt_amount_tolerance} within {c.receipt_time_window_minutes} min</dd>
            <dt>Order matching</dt><dd>±₹{c.order_amount_tolerance}, wallets and coupons allowed</dd>
            <dt>Contact matching</dt><dd>name similarity ≥ {Math.round(c.contact_match_threshold * 100)}%</dd>
            <dt>Ingested emails</dt><dd>{Object.entries(data.ingestion.events).map(([k, v]) => `${v} ${k}`).join(" · ") || "—"} · {data.ingestion.receipts} receipts · {data.ingestion.orders} orders</dd>
            <dt>Database</dt><dd>{c.database} · auth {c.auth_mode}</dd>
          </dl>
          <div className="row" style={{ marginTop: 14 }}>
            <button className="btn" onClick={jobs}>Run detection jobs</button>
          </div>
          {sync && <div className="sub" style={{ marginTop: 8 }}>{sync}</div>}
          {data.ingestion.recent_failures.length > 0 && <>
            <h3 style={{ marginTop: 16 }}>Emails that could not be read</h3>
            {data.ingestion.recent_failures.map((f: any, i: number) => <div key={i} className="sub" style={{ fontSize: 12.5 }}>
              {fmtDate(f.received_at, true)} · {f.sender} · {f.subject ?? "—"} <span className="muted">({f.error})</span></div>)}
          </>}
        </Card>
        <Card title="Test a bank alert or receipt">
          <div className="stack">
            <input className="input" placeholder="Sender, e.g. alerts@hdfcbank.net" value={email.sender} onChange={(e) => setEmail({ ...email, sender: e.target.value })} />
            <textarea className="input" rows={4} placeholder="Paste the email text" value={email.body} onChange={(e) => setEmail({ ...email, body: e.target.value })} />
            <div><button className="btn" onClick={ingest} disabled={!email.sender || !email.body}>Ingest</button></div>
            {ingestResult && <pre className="raw">{JSON.stringify(ingestResult, null, 2)}</pre>}
          </div>
        </Card>
      </div>
      <Card title="Accounts" flush>
        <table><thead><tr><th>Account</th><th>Type</th><th>Own identifiers (for own-account transfer detection)</th></tr></thead>
          <tbody>{data.accounts.map((a: any) => <tr key={a.id}><td>{a.name}</td><td>{humanize(a.type)}</td>
            <td><input className="input" style={{ width: "100%" }} defaultValue={a.identifiers.join(", ")} placeholder="your VPAs, e.g. me@okhdfcbank"
              onBlur={(e) => e.target.value !== a.identifiers.join(", ") && saveIds(a.id, e.target.value)} /></td></tr>)}</tbody></table>
      </Card>
      <div style={{ height: 16 }} />
      <Card title="Classification rules" flush>
        {data.rules.length === 0 ? <div className="empty">No rules yet — corrections you make can become rules.</div> :
          <table><thead><tr><th>When</th><th>Then</th><th className="num">Applied</th><th></th></tr></thead>
            <tbody>{data.rules.map((r: any) => <tr key={r.id} style={{ opacity: r.is_active ? 1 : .5 }}>
              <td>{humanize(r.match_field)} = <span className="mono">{r.match_value}</span></td>
              <td>{[r.category, r.subcategory, humanize(r.transaction_type)].filter(Boolean).join(" / ")}</td>
              <td className="num">{r.times_applied}</td>
              <td><button className="btn small" onClick={() => toggleRule(r.id, !r.is_active)}>{r.is_active ? "Disable" : "Enable"}</button></td></tr>)}</tbody></table>}
      </Card>
      <div style={{ height: 16 }} />
      <Card title="Merchants" extra={<span className="muted">{data.merchants.length} known</span>}>
        <div className="row" style={{ marginBottom: 12 }}>
          <input className="input" placeholder="Name" value={m.name} onChange={(e) => setM({ ...m, name: e.target.value })} />
          <select className="input" value={m.category} onChange={(e) => setM({ ...m, category: e.target.value, subcategory: "" })}>
            <option value="">Category</option>{Object.keys(data.categories).map((x) => <option key={x}>{x}</option>)}</select>
          <select className="input" value={m.subcategory} onChange={(e) => setM({ ...m, subcategory: e.target.value })}>
            <option value="">Subcategory</option>{(data.categories[m.category] ?? []).map((x: string) => <option key={x}>{x}</option>)}</select>
          <input className="input" placeholder="Patterns (comma separated)" value={m.patterns} onChange={(e) => setM({ ...m, patterns: e.target.value })} style={{ flex: 1 }} />
          <button className="btn" disabled={!m.name || !m.category || !m.patterns} onClick={addMerchant}>Add merchant</button>
        </div>
        <div className="row" style={{ gap: 6 }}>{data.merchants.map((x: any) => <span key={x.id} className="badge" title={x.patterns.join(", ")}>{x.name} · {x.subcategory ?? x.category}</span>)}</div>
      </Card>
    </>
  );
}

function Connections({ d, reload }: { d: any; reload: () => void }) {
  const g = d.google, wa = d.whatsapp, llm = d.llm, inbound = d.inbound_email;
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [number, setNumber] = useState(wa.number ?? "");
  const [link, setLink] = useState<string | null>(null);   // "From +91…, send LINK 123456 to …"
  async function run(label: string, fn: () => Promise<any>) {
    setBusy(true); setMsg(null);
    try { const r = await fn(); setMsg(`${label}: ${typeof r === "string" ? r : JSON.stringify(r)}`); reload(); }
    catch (e: any) { setMsg(`${label} failed: ${e.message}`); }
    finally { setBusy(false); }
  }
  async function connectGmail() {
    try { const { url } = await api<{ url: string }>("/integrations/google/start"); window.location.href = url; }
    catch (e: any) { setMsg(e.message); }
  }
  const byPurpose = Object.entries(llm.month.by_purpose ?? {});
  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="grid g2" style={{ alignItems: "start" }}>
        <Card title="Gmail" extra={g.connected ? <span className={`badge ${g.status === "connected" ? "good" : "bad"}`}>{humanize(g.status)}</span> :
          <span className="badge">Not connected</span>}>
          {!g.configured ? <div className="sub">Gmail access isn't set up on the server (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET,
            TOKEN_ENCRYPTION_KEY). You can still forward mail to your inbound address.</div> : <>
            <dl className="kv">
              <dt>Account</dt><dd>{g.email ?? "—"}</dd>
              <dt>Reads</dt><dd>bank alerts, ride receipts and shop orders only (read-only access)</dd>
              <dt>Cadence</dt><dd>every <b>{g.cadence.interval_hours}h</b> · {g.cadence.reason}</dd>
              <dt>Last sync</dt><dd>{when(g.last_sync_at)}</dd>
              <dt>Next due</dt><dd>{g.cadence.due ? "now (next scheduled tick)" : when(g.cadence.next_due_at)}</dd>
              {g.backlog > 0 && <><dt>Catching up</dt><dd>{g.backlog} messages left; continues every tick</dd></>}
              {g.retry_queue > 0 && <><dt>Retrying</dt><dd>{g.retry_queue} emails that failed; tried again on later ticks (max 3)</dd></>}
              {g.notice && <><dt>Note</dt><dd>{g.notice}</dd></>}
              {g.push && <><dt>Push</dt><dd>Pub/Sub notifications on</dd></>}
            </dl>
            {g.last_error && <div className="error" style={{ marginTop: 10 }}>{g.status === "error" ?
              "Google stopped accepting the saved access (the grant was revoked or expired). Connect again." : g.last_error}</div>}
            <div className="row" style={{ marginTop: 14 }}>
              {(!g.connected || g.status === "error") && <button className="btn primary" onClick={connectGmail}>Connect Gmail</button>}
              {g.connected && g.status !== "error" && <button className="btn" disabled={busy} onClick={() => run("Sync", () => api("/integrations/google/sync", { method: "POST" }))}>Sync now</button>}
              {g.connected && <button className="btn" disabled={busy} onClick={() => confirm("Disconnect Gmail? The saved access is deleted.") &&
                run("Disconnect", () => api("/integrations/google", { method: "DELETE" }))}>Disconnect</button>}
            </div>
          </>}
        </Card>

        <Card title="Forward email instead">
          <div className="sub" style={{ marginTop: 0 }}>Don't want to give Gmail access? Auto-forward bank, ride and shop emails to an
            inbound-email service that posts them to this private address. Anyone with it can add emails to your ledger — keep it secret.</div>
          {inbound.address && <><h3 style={{ marginTop: 12 }}>Forward to</h3><div className="secret">{inbound.address}</div></>}
          <h3 style={{ marginTop: 12 }}>Webhook URL</h3><div className="secret">{inbound.webhook_url}</div>
          <div className="row" style={{ marginTop: 12 }}>
            <button className="btn small" onClick={() => navigator.clipboard?.writeText(inbound.address ?? inbound.webhook_url)}>Copy</button>
            <button className="btn small" disabled={busy} onClick={() => confirm("Make a new address? The current one stops working.") &&
              run("New address", () => api("/inbound/rotate", { method: "POST" }).then(() => "done"))}>Make a new address</button>
          </div>
        </Card>
      </div>

      <div className="grid g2" style={{ alignItems: "start" }}>
        <Card title="WhatsApp cash check-ins" extra={wa.number && (wa.twilio_configured || wa.meta_configured) ?
          <span className="badge good">On</span> : <span className="badge">Off</span>}>
          <div className="row">
            <input className="input" placeholder="Your WhatsApp number, e.g. +91 98200 12345" value={number}
              onChange={(e) => setNumber(e.target.value)} style={{ flex: 1 }} />
            <button className="btn" disabled={busy || number === (wa.number ?? "")}
              onClick={() => run("Saved", () => api("/me", { method: "PATCH", body: JSON.stringify({ whatsapp_number: number }) })
                .then((r: any) => { setLink(r.link_instructions ?? null); return r.link_code ? "verify the number" : (r.whatsapp_number ?? "cleared"); }))}>Save</button>
          </div>
          {link && <div className="prompt" style={{ marginTop: 8 }}>{link}</div>}
          {!link && wa.pending_number && <div className="muted" style={{ marginTop: 8 }}>
            {wa.pending_number} is waiting for its LINK code. Save the number again for a new code.</div>}
          <dl className="kv" style={{ marginTop: 12 }}>
            <dt>Twilio</dt><dd>{wa.twilio_configured ? <>configured · sender <span className="mono">{wa.sender}</span></> : "not configured on the server"}</dd>
            <dt>Webhook</dt><dd className="mono">{wa.webhook_url}</dd>
            <dt>Mode</dt><dd>{wa.mode === "poll" ? "polling every cron tick (fallback)" : "instant replies via webhook"}</dd>
            <dt>24h window</dt><dd>{wa.in_24h_window ? "open — check-ins go as normal messages" : wa.template_configured ?
              "closed — check-ins use your approved template" : "closed — send any message to the bot to open it (or add a template)"}</dd>
            <dt>Last message</dt><dd>{when(wa.last_inbound_at)}</dd>
            <dt>Next check-in</dt><dd>{wa.reminder?.due ? "due now" : when(wa.reminder?.next_due_at)}</dd>
          </dl>
          {wa.recent.length > 0 && <div className="chat" style={{ marginTop: 12, maxHeight: 200 }}>
            {wa.recent.map((m: any, i: number) => m.in ? <div key={i} className="bubble me">{m.in}</div> :
              <div key={i} className="bubble bot">{m.out}{m.ok === false && <div className="muted">not delivered: {m.error ?? m.skipped}</div>}</div>)}
          </div>}
        </Card>

        <Card title="AI fallback" extra={<span className={`badge ${llm.enabled ? "info" : ""}`}>{llm.enabled ? `${llm.provider} · ${llm.model}` : "Off"}</span>}>
          <div className="sub" style={{ marginTop: 0 }}>Only used when the built-in parsers can't read an email or message, or the assistant
            doesn't recognise a question. Personal details are masked before anything is sent; each new format is learned so it's asked once.</div>
          <dl className="kv" style={{ marginTop: 12 }}>
            <dt>Today</dt><dd>{llm.calls_today} of {llm.daily_limit} calls</dd>
            <dt>This month</dt><dd>{llm.month.calls} calls · {llm.cache_hits} answered from cache</dd>
            {byPurpose.map(([k, v]: any) => <Fragment key={k}><dt>{humanize(k)}</dt><dd>{v.ok} ok · {v.failed} failed · {v.input_tokens + v.output_tokens} tokens</dd></Fragment>)}
          </dl>
          {!llm.enabled && <div className="sub" style={{ marginTop: 8 }}>Set LLM_PROVIDER=gemini (free tier) or anthropic on the server to turn it on.</div>}
        </Card>
      </div>
      {msg && <div className="sub">{msg}</div>}
    </div>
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
    <Card title="Personal access tokens" extra={<span className="muted">for scripts and AI assistants (e.g. Claude) to read your ledger</span>}>
      <div className="row">
        <input className="input" placeholder="Name, e.g. Claude desktop" value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn" disabled={!name.trim()} onClick={create}>Create token</button>
      </div>
      {err && <div className="error" style={{ marginTop: 10 }}>{err}</div>}
      {fresh && <div style={{ marginTop: 12 }}>
        <div className="prompt">Copy this token now — it won't be shown again. Send it as <span className="mono">Authorization: Bearer …</span></div>
        <div className="secret" style={{ marginTop: 8 }}>{fresh}</div>
        <div className="row" style={{ marginTop: 8 }}><button className="btn small" onClick={() => navigator.clipboard?.writeText(fresh)}>Copy</button>
          <button className="btn small" onClick={() => setFresh(null)}>Done</button></div>
      </div>}
      {data && data.length > 0 && <table style={{ marginTop: 12 }}><thead><tr><th>Name</th><th>Token</th><th>Created</th><th>Last used</th><th></th></tr></thead>
        <tbody>{data.map((t) => <tr key={t.id} style={{ opacity: t.revoked ? .5 : 1 }}>
          <td>{t.name}</td><td className="mono">{t.prefix}…</td><td>{fmtDate(t.created_at)}</td><td>{t.last_used_at ? fmtDate(t.last_used_at, true) : "never"}</td>
          <td>{t.revoked ? <span className="badge">Revoked</span> : <button className="btn small" onClick={() => revoke(t.id)}>Revoke</button>}</td></tr>)}</tbody></table>}
    </Card>
  );
}
