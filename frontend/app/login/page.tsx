"use client";
import { useState } from "react";
import Link from "next/link";
import { authEnabled, supabase } from "@/lib/supabase";

export default function Login() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const redirectTo = typeof window !== "undefined" ? window.location.origin : undefined;

  async function magicLink(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null);
    const { error } = await supabase()!.auth.signInWithOtp({ email: email.trim(), options: { emailRedirectTo: redirectTo } });
    setBusy(false);
    if (error) setError(error.message); else setSent(true);
  }
  async function google() {
    setError(null);
    const { error } = await supabase()!.auth.signInWithOAuth({ provider: "google", options: { redirectTo } });
    if (error) setError(error.message);
  }

  return (
    <div className="card login-card">
      <div className="brand" style={{ padding: "0 0 14px" }}>Ledger<small>Personal finance</small></div>
      {!authEnabled ? (
        <div className="sub">Sign-in is off: this app runs in local mode. Set NEXT_PUBLIC_SUPABASE_URL and
          NEXT_PUBLIC_SUPABASE_ANON_KEY to turn it on. <a href="/" style={{ textDecoration: "underline" }}>Open the app</a></div>
      ) : sent ? (
        <div className="stack">
          <h2 style={{ margin: 0 }}>Check your email</h2>
          <div className="sub">We sent a sign-in link to <b>{email}</b>. Open it on this device.</div>
          <button className="btn" onClick={() => setSent(false)}>Use a different email</button>
        </div>
      ) : (
        <div className="stack">
          <h2 style={{ margin: 0 }}>Sign in</h2>
          <button className="btn" onClick={google}>Continue with Google</button>
          <div className="muted" style={{ textAlign: "center", fontSize: 12 }}>or</div>
          <form className="stack" onSubmit={magicLink}>
            <input className="input" type="email" required placeholder="you@example.com" value={email}
              onChange={(e) => setEmail(e.target.value)} autoComplete="email" />
            <button className="btn primary" disabled={busy || !email}>{busy ? "Sending…" : "Email me a sign-in link"}</button>
          </form>
          {error && <div className="error">{error}</div>}
        </div>
      )}
      <div className="sub" style={{ marginTop: 14 }}><Link href="/privacy" style={{ textDecoration: "underline" }}>Privacy policy</Link></div>
    </div>
  );
}
