import "./globals.css";
import { headers } from "next/headers";
import type { Metadata, Viewport } from "next";
import { Anek_Latin } from "next/font/google";      // downloaded at build time and served from our own site
import AuthGate from "@/components/AuthGate";

const font = Anek_Latin({ subsets: ["latin", "latin-ext"], variable: "--font", display: "swap" });   // latin-ext holds ₹

export const metadata: Metadata = { title: "Ledger — personal finance", description: "Where your money goes, sorted for you" };
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: [
  { media: "(prefers-color-scheme: light)", color: "#f1f4f0" }, { media: "(prefers-color-scheme: dark)", color: "#0c1310" }] };

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  await headers();     // rendered per request, so scripts carry the one-time code from middleware.ts
  return (
    <html lang="en" className={font.variable}>
      <body>
        <AuthGate>{children}</AuthGate>
      </body>
    </html>
  );
}
