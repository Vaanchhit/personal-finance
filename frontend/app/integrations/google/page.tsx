"use client";
import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { Card, PageHead } from "@/components/ui";
import { api } from "@/lib/api";

/** Google sends the browser here after consent. The code is handed to the API
 *  together with *your* session, so it can only be attached to your account. */
export default function GoogleReturn() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const once = useRef(false);
  useEffect(() => {
    if (once.current) return;
    once.current = true;
    const p = new URLSearchParams(window.location.search);
    const code = p.get("code"), state = p.get("state");
    window.history.replaceState(null, "", "/integrations/google");   // don't leave the code in history
    if (p.get("error") || !code || !state) { setError(p.get("error") ?? "Google did not return a code."); return; }
    api("/integrations/google/complete", { method: "POST", body: JSON.stringify({ code, state }) })
      .then(() => router.replace("/settings?google=connected"))
      .catch((e) => setError(e.message));
  }, [router]);
  return (
    <>
      <PageHead title="Connecting Gmail" />
      <Card>{error ? <div className="stack"><div className="error">{error}</div>
        <div><a className="btn" href="/settings">Back to Settings</a></div></div> : <div className="muted">Finishing up…</div>}</Card>
    </>
  );
}
