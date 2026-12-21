"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { POLL_MS, useApi } from "@/lib/api";
import { authEnabled, signOut } from "@/lib/supabase";

const NAV = [
  ["/", "Overview"], ["/transactions", "Transactions"], ["/purchases", "Purchases"], ["/analytics", "Analytics"],
  ["/people", "People"], ["/subscriptions", "Subscriptions"], ["/cash", "Cash"], ["/assistant", "AI Assistant"],
  ["/settings", "Settings"],
];

export default function Sidebar() {
  const path = usePathname();
  const { data: review } = useApi<any[]>(`/review?from=${encodeURIComponent(path)}`, { poll: POLL_MS });
  const { data: me } = useApi<any>("/me");
  return (
    <aside className="sidebar">
      <div className="brand">Ledger<small>Personal finance</small></div>
      <nav className="nav">
        {NAV.map(([href, label]) => (
          <Link key={href} href={href} className={(href === "/" ? path === "/" : path.startsWith(href)) ? "active" : ""}>
            {label}
            {href === "/transactions" && review && review.length > 0 && <span className="count">{review.length}</span>}
          </Link>
        ))}
      </nav>
      {authEnabled && <div className="foot">
        {me?.email && <span title={me.email} style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{me.email}</span>}
        <button onClick={signOut}>Sign out</button>
      </div>}
    </aside>
  );
}
