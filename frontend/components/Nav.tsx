"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import { LEDGER_CHANGED, POLL_MS, useApi } from "@/lib/api";
import { authEnabled, signOut } from "@/lib/supabase";
import Anna from "./Anna";
import { Sheet } from "./ui";

const ICONS: Record<string, string> = {
  home: "M4 11 12 4l8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z",
  review: "M20 12a8 8 0 1 1-4.5-7.2M9 11.5l3 3 8-8.5",
  list: "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01",
  chart: "M5 20v-7M12 20V5M19 20v-10",
  people: "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7ZM3 20c0-3.3 2.7-5.5 6-5.5s6 2.2 6 5.5M16 4.5a3.5 3.5 0 0 1 0 6.2M17.5 14.8c2.1.7 3.5 2.6 3.5 5.2",
  more: "M5 12h.01M12 12h.01M19 12h.01",
};
const Icon = ({ name }: { name: string }) => (
  <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth={name === "more" ? 3 : 1.8}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={ICONS[name]} /></svg>);

const MAIN = [["/", "Home", "home"], ["/review", "Review", "review"], ["/transactions", "Transactions", "list"],
  ["/analytics", "Insights", "chart"], ["/people", "People", "people"]];
const MORE = [["/flat", "Flat"], ["/subscriptions", "Subscriptions"], ["/purchases", "Items bought"], ["/cash", "Cash"],
  ["/assistant", "Ask a question"], ["/settings", "Settings"]];

const isOn = (path: string, href: string) => (href === "/" ? path === "/" : path.startsWith(href));

/** Side menu on wide screens, bottom bar on narrow ones. */
export default function Nav() {
  const path = usePathname();
  const [sheet, setSheet] = useState(false);
  const { data: waiting, reload } = useApi<any>("/transactions?needs_review=true&limit=1", { poll: POLL_MS });
  const { data: me } = useApi<any>("/me");
  useEffect(() => { setSheet(false); }, [path]);
  useEffect(() => {
    window.addEventListener(LEDGER_CHANGED, reload);
    return () => window.removeEventListener(LEDGER_CHANGED, reload);
  }, [reload]);
  const count = waiting?.total ?? 0;
  const badge = count > 0 && <span className="count" aria-label={`${count} waiting`}>{count > 99 ? "99+" : count}</span>;
  const account = authEnabled && <div className="foot">
    {me?.email && <span className="clip" title={me.email}>{me.email}</span>}
    <button onClick={signOut}>Sign out</button>
  </div>;
  const link = ([href, label, icon]: string[]) => (
    <Link key={href} href={href} aria-current={isOn(path, href) ? "page" : undefined}>
      {icon && <Icon name={icon} />}<span>{label}</span>{href === "/review" && badge}
    </Link>);

  return (
    <>
      <aside className="sidebar">
        <div className="brand"><Anna size={34} body={false} />Ledger</div>
        <nav aria-label="Main" className="nav">{MAIN.map(link)}</nav>
        <nav aria-label="More" className="nav minor">{MORE.map(link)}</nav>
        {account}
      </aside>
      <nav aria-label="Main" className="tabbar">
        {MAIN.slice(0, 4).map(link)}
        <button aria-haspopup="dialog" aria-current={[MAIN[4], ...MORE].some(([h]) => isOn(path, h)) ? "page" : undefined}
          onClick={() => setSheet(true)}><Icon name="more" /><span>More</span></button>
      </nav>
      <Sheet open={sheet} onClose={() => setSheet(false)} label="More" bottom>
        <nav aria-label="More" className="nav">{[MAIN[4].slice(0, 2), ...MORE].map(link)}</nav>
        {account}
      </Sheet>
    </>
  );
}
