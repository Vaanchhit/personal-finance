"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { accessToken, authEnabled } from "./supabase";

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

/** Fetch from the backend (same origin: /api is rewritten to BACKEND_URL),
 *  with the signed-in user's Supabase session as a bearer token. */
export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const token = await accessToken();
  const isForm = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: {
      ...(isForm ? {} : { "Content-Type": "application/json" }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });
  if (res.status === 401 && authEnabled && typeof window !== "undefined" && window.location.pathname !== "/login") {
    window.location.href = "/login";
  }
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail ?? detail; } catch {}
    throw new ApiError(typeof detail === "string" ? detail : JSON.stringify(detail), res.status);
  }
  return res.json();
}

/** Load `path`; with `poll` (ms) it refreshes quietly while the tab is visible,
 *  so new transactions from the cron sync and WhatsApp appear without a reload. */
export function useApi<T = any>(path: string | null, opts?: { poll?: number }) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const seq = useRef(0);
  const load = useCallback((quiet = false) => {
    if (!path) return;
    const mine = ++seq.current;
    if (!quiet) setLoading(true);
    api<T>(path)
      .then((d) => { if (mine === seq.current) { setData(d); setError(null); } })
      .catch((e) => { if (mine === seq.current && !quiet) setError(e.message); })
      .finally(() => { if (mine === seq.current) setLoading(false); });
  }, [path]);
  const reload = useCallback(() => load(false), [load]);
  useEffect(() => { load(false); }, [load]);
  useEffect(() => {
    if (!opts?.poll || !path) return;
    const tick = () => { if (document.visibilityState === "visible") load(true); };
    const id = window.setInterval(tick, opts.poll);
    document.addEventListener("visibilitychange", tick);
    return () => { window.clearInterval(id); document.removeEventListener("visibilitychange", tick); };
  }, [opts?.poll, path, load]);
  return { data, error, loading, reload };
}

export const POLL_MS = 30_000;

const inrFmt = new Intl.NumberFormat("en-IN", { maximumFractionDigits: 0 });
const inrFmt2 = new Intl.NumberFormat("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const inr = (n: number | null | undefined, exact = false) =>
  n == null ? "—" : `₹${(exact && !Number.isInteger(n) ? inrFmt2 : inrFmt).format(n)}`;

export const inrShort = (n: number) =>
  n >= 100000 ? `₹${+(n / 100000).toFixed(1)}L` : n >= 1000 ? `₹${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k` : `₹${n}`;

export const fmtDate = (iso: string | null | undefined, withTime = false) =>
  !iso ? "—" : new Date(iso).toLocaleString("en-IN", {
    day: "numeric", month: "short", ...(withTime ? { hour: "2-digit", minute: "2-digit" } : {}),
  });

export const pct = (a: number, b: number) => (b ? ((a - b) / b) * 100 : 0);

export const humanize = (s: string | null | undefined) =>
  !s ? "—" : s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

const pad = (n: number) => String(n).padStart(2, "0");
/** Local dates, not UTC: before 5:30 am in India the UTC date is still yesterday. */
export const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; };
export const thisMonth = () => today().slice(0, 7);
export const shiftMonth = (month: string, by: number) => {
  const [y, m] = month.split("-").map(Number), d = new Date(y, m - 1 + by, 1);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
};
export const monthName = (month: string, year = true) => {
  const [y, m] = month.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString("en-IN", { month: "long", ...(year ? { year: "numeric" } : {}) });
};

/** Told to the menu when a payment changes, so its count is never behind the page. */
export const LEDGER_CHANGED = "ledger:changed";
export const ledgerChanged = () => window.dispatchEvent(new Event(LEDGER_CHANGED));
