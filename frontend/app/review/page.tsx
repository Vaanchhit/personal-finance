"use client";
import { useState } from "react";
import Link from "next/link";
import { PageHead } from "@/components/ui";
import { TxnDrawer } from "@/components/Transactions";
import Checkup from "@/components/Checkup";
import ReviewQueue from "@/components/ReviewQueue";
import { ledgerChanged, POLL_MS, useApi } from "@/lib/api";

export default function Review() {
  const [open, setOpen] = useState<string | null>(null);
  const { data, error, reload } = useApi<any[]>("/review", { poll: POLL_MS });
  const changed = () => { reload(); ledgerChanged(); };
  return (
    <>
      <PageHead title="Review" sub="Tap what each payment was. Your answers move the likeliest button to the front next time." />
      <Checkup onChanged={changed} onOpen={setOpen} />
      <ReviewQueue items={data} error={error} onReload={changed} onMore={setOpen} />
      <p className="sub" style={{ marginTop: 16 }}>Is a payment missing? <Link className="link" href="/settings#skipped">See skipped bank emails</Link></p>
      <TxnDrawer id={open} edit onClose={() => setOpen(null)} onChanged={changed} />
    </>
  );
}
