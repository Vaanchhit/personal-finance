import "./globals.css";
import type { Metadata, Viewport } from "next";
import AuthGate from "@/components/AuthGate";

export const metadata: Metadata = { title: "Ledger — personal finance", description: "Where your money goes, sorted for you" };
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#f4f5f7" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <AuthGate>{children}</AuthGate>
      </body>
    </html>
  );
}
