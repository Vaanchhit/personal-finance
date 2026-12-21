# Ledger — personal financial intelligence

Bank alerts, ride receipts, shop order emails and WhatsApp messages feed one canonical ledger. Every
transaction is classified with a confidence score, the evidence behind it, and a way to correct it. Uncertain
transactions go to a review queue instead of being guessed. Orders from Swiggy, Zomato, Blinkit, Zepto, Nykaa,
Amazon, Flipkart, Myntra and BookMyShow are itemised and matched to the payment that paid for them.

It runs on its own, on free tiers: **Vercel** (Next.js site + FastAPI function), **Supabase** (Postgres + Auth),
**GitHub Actions** (a 30-minute timer). An LLM is an optional, capped fallback.

```
backend/     FastAPI + SQLAlchemy (SQLite locally, Supabase Postgres in production)
frontend/    Next.js 15 + Recharts dashboard, Supabase Auth
supabase/    SQL migrations with row-level security
docs/        SETUP.md (step-by-step deployment) · ARCHITECTURE.md (design, security, LLM controls)
.github/     CI (tests, typecheck, build) and the cron tick
```

- **Deploying it:** [docs/SETUP.md](docs/SETUP.md) — written for non-programmers.
- **How it works:** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Run it locally

```bash
cd backend
python3 -m venv .venv && ./.venv/bin/pip install -r requirements-dev.txt
cp .env.example .env                         # AUTH_MODE=dev: no sign-in, SQLite
./.venv/bin/python -m scripts.seed_demo      # optional: 5 months of synthetic data in finance.db
./.venv/bin/uvicorn app.main:app --port 8000
```

```bash
cd frontend
npm install
npm run dev                                   # http://localhost:3000, proxies /api to :8000
```

Tests and checks:
```bash
cd backend && ./.venv/bin/python -m pytest -q && ./.venv/bin/python -m pyflakes app api scripts tests
cd frontend && npx tsc --noEmit && npm run build
```

## How a transaction flows

1. **Ingestion** (`app/ingestion`, `app/sync`): the cron tick syncs Gmail for users who are due (adaptive
   2–24 h cadence; incremental via Gmail history ids), or email arrives on a user's private inbound webhook.
   Only allow-listed senders are fetched; each message is recorded once in `email_events`; only a hash of the
   body is kept.
2. **Classification of the message** (`app/ingestion/parsers`): order, bank alert, receipt, mandate or ignored.
   Shop mail is checked for orders first.
3. **Parsing**: per-bank parsers (Kotak, HDFC, ICICI, SBI, Axis) and per-shop order parsers, then — if
   configured — a learned template or the LLM, then a generic parser whose results always go to review.
4. **Processing** (`app/processing/ledger.py`): normalisation, deduplication by bank reference and a
   fingerprint, reversal and refund linking, failed payments. `raw_description` is never overwritten.
5. **Classification** (`app/classification/engine.py`): your rules, system semantics (own-account transfers,
   ATM, salary), the merchant master, receipt matches, order matches, people (including fuzzy matches to
   imported contacts), history patterns, then a small token model. Each result has a confidence, a source and
   its evidence.
6. **Reconciliation** (`app/matching`): ride receipts and shop orders are matched to debits by time, amount and
   payee. One payment can match only one receipt/order; ambiguous matches go to review.
7. **Subscriptions, insights, analytics** (`app/subscriptions`, `app/intelligence`, `app/purchases`).

### Financial semantics
`app/intelligence/analytics.py` is the only place that defines expenditure:
- **Gross expenditure**: successful debits treated as `expense`.
- **Net expenditure**: gross minus refunds and reimbursements.
- **Not expenditure**: transfers, investments, card-bill payments, ATM withdrawals, loans, reversals and
  failed payments.

## Moving off the Claude scheduled task

Earlier versions synced through a Claude desktop scheduled task (`ledger-sync`) using Claude's Gmail
connector. That is no longer needed: the GitHub Actions tick does the same work server-side. Once the tick is
running, delete the `ledger-sync` task in the Claude app (Scheduled tasks). The `/api/sync/*` endpoints remain
for any external client that pushes mail with a personal access token; `/api/sync/whatsapp/claude-reply` was
removed because WhatsApp replies are now handled by the webhook (with an LLM fallback).

To move an existing local ledger online, see SETUP → *Moving your existing local data*
(`python -m scripts.copy_to_postgres`).

## Not built yet
- Statement (PDF/CSV) reconciliation.
- Spending forecasts.
- Supabase Realtime (the dashboard polls every 30 s instead; see ARCHITECTURE).
