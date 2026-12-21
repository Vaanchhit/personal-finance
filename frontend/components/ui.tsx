"use client";
import { ReactNode, useEffect } from "react";
import { inr } from "@/lib/api";

export function Card({ title, extra, children, className = "", flush = false }:
  { title?: ReactNode; extra?: ReactNode; children: ReactNode; className?: string; flush?: boolean }) {
  return (
    <section className={`card ${flush ? "flush" : ""} ${className}`}>
      {(title || extra) && <div className="card-head" style={flush ? { padding: "16px 20px 0" } : undefined}>
        {title && <h2>{title}</h2>}{extra}</div>}
      {children}
    </section>
  );
}

export function Stat({ label, value, delta }: { label: string; value: ReactNode; delta?: ReactNode }) {
  return (
    <div className="card stat">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {delta && <div className="delta">{delta}</div>}
    </div>
  );
}

export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <div className="page-head">
      <div><h1>{title}</h1>{sub && <div className="sub">{sub}</div>}</div>
      {children && <div className="row">{children}</div>}
    </div>
  );
}

export function Drawer({ open, onClose, children }: { open: boolean; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  if (!open) return null;
  return (<><div className="drawer-bg" onClick={onClose} /><aside className="drawer" role="dialog">{children}</aside></>);
}

export function Confidence({ value, source }: { value: number; source?: string | null }) {
  const pct = Math.round(value * 100);
  const tone = pct >= 90 ? "good" : pct >= 80 ? "info" : "warn";
  return <span className={`badge ${tone}`} title={source ? `Source: ${source}` : undefined}>{pct}%</span>;
}

export function Loading({ error }: { error?: string | null }) {
  if (error) return <div className="error">Could not load: {error}. Is the backend reachable?</div>;
  return <div className="empty">Loading…</div>;
}

export function ChartTip({ active, payload, label, fmt, labelFmt }: any) {
  if (!active || !payload?.length) return null;
  return (
    <div className="chart-tip">
      <div className="t">{labelFmt ? labelFmt(label, payload) : label}</div>
      {payload.map((p: any) => (
        <div key={p.dataKey}><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 2, background: p.color,
          marginRight: 6 }} />{p.name}: <b>{fmt ? fmt(p.value) : p.value}</b></div>
      ))}
    </div>
  );
}

export function HBars({ rows, value, label, sub }:
  { rows: any[]; value: (r: any) => number; label: (r: any) => string; sub?: (r: any) => string }) {
  const max = Math.max(...rows.map(value), 1);
  return <div className="stack" style={{ gap: 9 }}>{rows.map((r) => (
    <div key={label(r)}>
      <div className="row" style={{ justifyContent: "space-between", fontSize: 13 }}>
        <span>{label(r)}{sub && <span className="muted"> · {sub(r)}</span>}</span><span style={{ fontVariantNumeric: "tabular-nums" }}>{inr(value(r))}</span></div>
      <div className="bar-track"><div className="bar-fill" style={{ width: `${(value(r) / max) * 100}%` }} /></div>
    </div>))}</div>;
}
