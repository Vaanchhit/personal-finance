"use client";
import Link from "next/link";
import { ReactNode, useEffect, useRef } from "react";
import { inr } from "@/lib/api";
import Anna, { type Mood } from "./Anna";

/** Chart axis text, shared by every chart. */
export const AXIS = { fontSize: 13, fill: "var(--text-3)" };
export const GRID = "var(--border)";

export function Card({ title, extra, children, className = "", flush = false }:
  { title?: ReactNode; extra?: ReactNode; children: ReactNode; className?: string; flush?: boolean }) {
  return (
    <section className={`card ${flush ? "flush" : ""} ${className}`}>
      {(title || extra) && <div className="card-head">{title && <h2>{title}</h2>}{extra}</div>}
      {children}
    </section>
  );
}

/** A quiet row of supporting numbers. */
export function Facts({ items }: { items: { label: string; value: ReactNode; note?: ReactNode }[] }) {
  return <dl className="facts">{items.map((f) => (
    <div key={f.label}><dt>{f.label}</dt><dd>{f.value}</dd>{f.note && <dd className="note">{f.note}</dd>}</div>))}</dl>;
}

export function PageHead({ title, sub, children }: { title: string; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="page-head">
      <div><h1>{title}</h1>{sub && <p className="sub">{sub}</p>}</div>
      {children && <div className="row">{children}</div>}
    </header>
  );
}

/** Extra detail, closed until asked for. */
export function More({ title, children, open }: { title: ReactNode; children: ReactNode; open?: boolean }) {
  return <details className="fold" open={open}><summary>{title}</summary><div className="fold-body">{children}</div></details>;
}

/** Native dialog: focus stays inside, Escape closes, the page behind is inert. */
export function Sheet({ open, onClose, label, bottom = false, children }:
  { open: boolean; onClose: () => void; label: string; bottom?: boolean; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) { d.showModal(); if (!d.contains(document.activeElement) || !document.activeElement?.matches("input")) d.focus(); }   // on the panel itself, so it survives loading
    if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog ref={ref} tabIndex={-1} className={bottom ? "sheet bottom" : "sheet"} aria-label={label} onClose={() => open && onClose()}
      onClick={(e) => e.target === e.currentTarget && onClose()}>
      {open && <div className="sheet-body">{children}</div>}
    </dialog>
  );
}

export function Loading({ error }: { error?: string | null }) {
  if (error) return <div className="empty" role="alert"><Anna mood="worried" /><b>This didn’t load</b>{error}. Check your connection, then refresh the page.</div>;
  return <div className="empty" role="status"><Anna mood="thinking" size={56} body={false} />Loading…</div>;
}

/** Nothing to show, said by Anna. */
export function Empty({ mood = "calm", title, children }: { mood?: Mood; title: ReactNode; children?: ReactNode }) {
  return <div className="empty"><Anna mood={mood} /><b>{title}</b>{children}</div>;
}

export function ChartTip({ active, payload, label, fmt, labelFmt }: any) {
  const rows = (payload ?? []).filter((p: any) => p.value != null);
  if (!active || !rows.length) return null;
  return (
    <div className="chart-tip">
      <div className="t">{labelFmt ? labelFmt(label, rows) : label}</div>
      {rows.map((p: any) => (
        <div key={p.dataKey}><i style={{ background: p.color }} />{p.name}: <b>{fmt ? fmt(p.value) : p.value}</b></div>
      ))}
    </div>
  );
}

/** Ranked bars. With `href`, each row opens the payments behind it. */
export function HBars({ rows, value, label, sub, href }:
  { rows: any[]; value: (r: any) => number; label: (r: any) => string; sub?: (r: any) => string; href?: (r: any) => string }) {
  if (!rows.length) return <div className="muted">Nothing here yet.</div>;
  const max = Math.max(...rows.map(value), 1);
  return <ul className="bars">{rows.map((r) => {
    const body = <>
      <span className="bar-label"><span className="clip">{label(r)}{sub && <span className="muted"> {sub(r)}</span>}</span>
        <span className="amt">{inr(value(r))}</span></span>
      <span className="bar-track"><span className="bar-fill" style={{ width: `${Math.max(0, value(r) / max) * 100}%` }} /></span></>;
    return <li key={label(r)}>{href ? <Link href={href(r)}>{body}</Link> : <div>{body}</div>}</li>;
  })}</ul>;
}
