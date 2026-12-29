"use client";
import { useState } from "react";
import Link from "next/link";
import Anna from "@/components/Anna";
import { authEnabled, supabase } from "@/lib/supabase";

/** Shown only once Google sign-in is also switched on in Supabase; the button fails without it. */
const GOOGLE = process.env.NEXT_PUBLIC_GOOGLE_SIGNIN === "true";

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
    <div className="login">
      <div className="login-art"><Anna size={210} mood={error ? "worried" : sent ? "wink" : busy ? "thinking" : email ? "curious" : "calm"} /><p>Every rupee, accounted for.</p></div>
      <div className="login-form">
        <div className="brand"><Anna size={34} body={false} />Ledger</div>
        {!authEnabled ? (
          <div className="sub">Sign-in is off: this app runs in local mode. Set NEXT_PUBLIC_SUPABASE_URL and
            NEXT_PUBLIC_SUPABASE_ANON_KEY to turn it on. <Link className="link" href="/">Open the app</Link></div>
        ) : sent ? <>
          <h1>Check your email</h1>
          <div className="sub">We sent a sign-in link to <b>{email}</b>. Open it on this device.</div>
          <button className="btn" onClick={() => setSent(false)}>Use a different email</button>
        </> : <>
          <h1>Sign in</h1>
          <form className="stack" onSubmit={magicLink}>
            <label className="field">Your email
              <input className="input" type="email" required placeholder="you@example.com" value={email}
                onChange={(e) => setEmail(e.target.value)} autoComplete="email" /></label>
            <button className="btn primary" disabled={busy || !email}>{busy ? "Sending…" : "Email me a sign-in link"}</button>
          </form>
          {GOOGLE && <button className="btn" onClick={google}>Continue with Google</button>}
          {error && <div className="error" role="alert">{error}</div>}
        </>}
        <div className="sub">Ledger reads payment emails. It can’t move money. <Link className="link" href="/privacy">Privacy policy</Link></div>
      </div>
    </div>
  );
}
