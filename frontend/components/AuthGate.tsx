"use client";
import { ReactNode, useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import Nav from "./Nav";
import { Loading } from "./ui";
import { authEnabled, supabase } from "@/lib/supabase";

/** Every page needs a session when Supabase Auth is configured, except
 *  /login and /privacy. In local dev mode (no Supabase env) it renders directly. */
export default function AuthGate({ children }: { children: ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const [state, setState] = useState<"checking" | "in" | "out">(authEnabled ? "checking" : "in");

  useEffect(() => {
    const sb = supabase();
    if (!sb) return;
    sb.auth.getSession().then(({ data }) => setState(data.session ? "in" : "out"));
    const { data: sub } = sb.auth.onAuthStateChange((_e, session) => setState(session ? "in" : "out"));
    return () => sub.subscription.unsubscribe();
  }, []);

  useEffect(() => {
    if (state === "out" && path !== "/login" && path !== "/privacy") router.replace("/login");
    if (state === "in" && path === "/login" && authEnabled) router.replace("/");
  }, [state, path, router]);

  if (path === "/privacy") return <main className="privacy-main">{children}</main>;
  if (path === "/login") return <main className="login-main">{children}</main>;
  if (state !== "in") return <main className="login-main"><Loading /></main>;
  return (
    <div className="shell">
      <a className="skip" href="#main">Skip to content</a>
      <Nav />
      <main id="main">{children}</main>
    </div>
  );
}
