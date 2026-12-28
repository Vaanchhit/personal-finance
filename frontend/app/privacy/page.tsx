import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = { title: "Privacy — Ledger", description: "What Ledger reads, stores and shares" };

/** Public page (see AuthGate). Keep it in step with what the backend really does. */
export default function Privacy() {
  return (
    <article className="card privacy">
      <div className="brand" style={{ padding: "0 0 14px" }}>Ledger<small>Personal finance</small></div>
      <h1>Privacy policy</h1>
      <p className="sub">Last updated 28 December 2026</p>

      <p>Ledger is a personal finance tracker. It turns bank alerts, receipts and shop order emails into a private
        record of your spending. This page explains what it reads, what it keeps and how to remove it.</p>

      <h2>Gmail access</h2>
      <ul>
        <li>Connecting Gmail is optional. Access is <b>read-only</b>: Ledger cannot send, change or delete email.</li>
        <li>Google&apos;s read-only permission covers the whole mailbox. Ledger limits itself to a fixed list of banks
          (including any official .bank.in address), shops and ride or delivery services. To find those among new messages it checks message headers, such as the
          sender. It opens the full text only of messages from senders on the list.</li>
        <li>If you use a Muse assistant (muse.ai) to note cash spending, Ledger also opens its emails whose subject starts
          with CASH-LOG. Nothing in them is saved until you confirm that the address is yours.</li>
        <li>The access token is encrypted before it is stored.</li>
      </ul>

      <h2>What is stored</h2>
      <ul>
        <li>Your sign-in email address and settings.</li>
        <li>Transactions and purchases taken from emails: amounts, dates, merchants or payees, payment references and
          items bought.</li>
        <li>For each processed email: its sender, subject, date and a fingerprint. The full email text is not stored.
          For one-time codes the subject is not stored either. If a sender looks like a bank Ledger does not read, only
          its web domain is noted, so Settings can tell you.</li>
        <li>Anything you add yourself, such as contacts, notes, cash entries (including those from Muse) and WhatsApp messages about cash
          spending.</li>
      </ul>

      <h2>Who can see it</h2>
      <ul>
        <li>Each account sees only its own data. The person who runs this copy of Ledger manages its database and so
          has technical access to it.</li>
        <li>Data is hosted with Supabase (database and sign-in) and Vercel (website and API).</li>
        <li>If WhatsApp check-ins are turned on, those messages pass through WhatsApp and the messaging provider.</li>
        <li>If the optional AI fallback is turned on, text that the built-in rules cannot read is sent to the
          configured AI provider (Google Gemini or Anthropic). Email addresses, phone numbers, and account and card
          numbers beyond the last four digits are stripped first, using automatic patterns that may miss some.</li>
        <li>Your data is not sold or used for advertising.</li>
      </ul>

      <h2>Google user data</h2>
      <p>Ledger&apos;s use of information received from Google APIs adheres to
        the <a href="https://developers.google.com/terms/api-services-user-data-policy">Google API Services User Data
        Policy</a>, including the Limited Use requirements.</p>

      <h2>Disconnecting and deleting</h2>
      <ul>
        <li>Choose <b>Settings → Gmail → Disconnect</b> to delete the saved access and ask Google to cancel it. You can
          also remove Ledger from
          your <a href="https://myaccount.google.com/permissions">Google Account permissions</a>.</li>
        <li>Disconnecting stops new imports but keeps existing records. To have your data deleted, write to the support
          email shown for Ledger on Google&apos;s permission screen.</li>
      </ul>

      <p><Link href="/">Back to Ledger</Link></p>
    </article>
  );
}
