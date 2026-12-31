# Architecture

Ledger turns bank alerts, ride receipts, shop order emails and WhatsApp messages into one classified,
reconciled ledger per user. It runs on free tiers with no long-running process: a Next.js site and a
FastAPI function on Vercel, Postgres and Auth on Supabase, and a GitHub Actions timer as the heartbeat.
Deterministic parsers do the work; an LLM is a capped, optional fallback.

## Data flow

```mermaid
flowchart LR
  subgraph Sources
    GM[Gmail API<br/>history.list / messages.list]
    IN[Inbound email webhook<br/>Cloudflare · Postmark · SendGrid]
    TW[Twilio WhatsApp webhook]
    CT[Contacts upload<br/>.vcf / .csv]
  end
  CRON[GitHub Actions<br/>every 30 min] -->|POST /api/cron/tick<br/>CRON_SECRET| TICK
  subgraph API [FastAPI on Vercel]
    TICK[sync/cron.py<br/>per-user, time-budgeted]
    SYNC[sync/gmail_sync.py]
    PIPE[ingestion/pipeline.py]
    CLS[classify_message<br/>order · bank_alert · receipt · mandate · ignored]
    BP[bank parsers<br/>Kotak HDFC ICICI SBI Axis]
    OP[order parsers<br/>9 shops + Razorpay + generic]
    LLM[llm/<br/>learned templates → provider]
    LED[processing/ledger.py<br/>dedupe · reversals · refunds]
    CL[classification/engine.py]
    MO[matching/orders.py]
    MR[matching/receipts.py]
    CONV[cash/conversation.py]
  end
  DB[(Supabase Postgres<br/>RLS on every table)]
  WEB[Next.js on Vercel] -->|/api/* rewrite<br/>Bearer Supabase JWT| API
  TICK --> SYNC --> GM
  GM --> PIPE
  IN --> PIPE
  PIPE --> CLS
  CLS -->|bank_alert| BP -->|unparsed| LLM
  CLS -->|order| OP -->|unknown layout| LLM
  BP --> LED --> CL
  OP --> MO --> CL
  LED --> MR
  TW --> CONV -->|unparsable| LLM
  CT --> CL
  LED --> DB
  MO --> DB
  CONV --> DB
```

## Components

| Path | Responsibility |
|---|---|
| `backend/app/api/deps.py` | Authentication: Supabase JWT (HS256 legacy secret or JWKS for ES256/RS256), personal access tokens, dev mode, `ALLOWED_EMAILS`, cron secret |
| `backend/app/api/routes.py` | Dashboard API (transactions, review, people, analytics, cash, assistant) |
| `backend/app/api/account_routes.py` | Profile, PATs, Gmail connect/disconnect/sync, inbound address, connection status, LLM usage |
| `backend/app/api/purchases_routes.py` | Purchase journal, item analytics, manual order↔payment linking |
| `backend/app/api/public_routes.py` | Machine endpoints, each with its own proof: cron tick, Pub/Sub push, inbound email, Twilio and Meta webhooks |
| `backend/app/api/sync_routes.py` | Push-style ingestion for external clients (scripts, Claude via PAT) |
| `backend/app/integrations/google.py` | Gmail REST over httpx: OAuth code exchange, token refresh, history, list, get, watch |
| `backend/app/sync/gmail_sync.py` | Incremental sync per user (history id; sender-query fallback) |
| `backend/app/sync/gmail_cadence.py` | Adaptive per-user interval (2–24 h) from the observed rate of new transactions |
| `backend/app/sync/cron.py` | The tick: Gmail if due, watch renewal, Twilio poll (fallback mode), background jobs, WhatsApp check-ins |
| `backend/app/ingestion/` | Sender allow-list, message classification, bank and order parsers, inbound-email normalisation |
| `backend/app/purchases/` | Orders and items persistence, item categorisation, item analytics |
| `backend/app/matching/` | Receipt↔debit and order↔debit reconciliation |
| `backend/app/people/` | vCard/CSV import, dedupe/merge, fuzzy name similarity |
| `backend/app/llm/` | Providers (none/open/gemini/anthropic over httpx), redaction, cache, daily cap, learned templates, typed extractors |
| `backend/app/cash/muse.py` | Daily cash log emailed as JSON by a Muse assistant (format: `ingestion/parsers/cash_log.py`): address confirmed once, each email replaces its day, doubts go to review |
| `backend/app/cash/` | WhatsApp conversation (regex first, LLM fallback), Twilio/Meta transports, adaptive check-ins |
| `frontend/lib/supabase.ts`, `components/AuthGate.tsx` | Session handling; every page except `/login` requires a session when Supabase env vars are set |
| `frontend/lib/api.ts` | Fetch wrapper adding the bearer token; `useApi(path, { poll })` for 30 s refresh |
| `supabase/migrations/` | Authoritative Postgres schema with RLS (SQLite uses `create_all` plus in-place column adds) |

### Ingestion details
- **Allow-list first.** `ingestion/senders.py` builds the Gmail query (`from:(banks OR shops OR ride apps)
  -subject:OTP after:…`). In history mode only headers are fetched before the sender is checked, so unrelated
  mail bodies are never downloaded. Bodies are not stored — only a SHA-256 and the parsed fields.
- **Orders before bank alerts.** Mail from a known shop is an *order* if it looks like one (order hints, total
  or order id, no promotion wording) — even if it mentions a delivery OTP — and is otherwise ignored.
- **Idempotent.** `email_events (user_id, provider, message_id)` is unique; re-delivery returns `duplicate`.
  The same email arriving by two routes (Gmail and forwarding) is caught by its content hash, taken over the
  text as read (HTML reduced to text, whitespace collapsed), so a text/plain copy and an HTML forward match;
  forwarding wrappers can still differ, so the transaction-level dedup below remains the final guard; receipts also
  dedupe on provider + fare + time, mandates on UMRN, transactions on bank reference / fingerprint.
- **Retries.** An email that failed (e.g. the LLM was briefly down, or a parser raised) keeps its
  `email_events` row with `attempts`; a re-delivery reuses that row, up to 3 attempts, after which it stays in
  *Emails that could not be read*. Because Gmail history lists a message only once, Gmail failures go on a
  per-user retry list (`sync_state["gmail_retry"]`) that later ticks re-fetch (no sooner than 25 min, up to 10
  per tick) until the email parses or its attempts run out. Inbound/forwarded mail is retried when re-sent.
- **One bad message never blocks the rest.** An exception while ingesting a message is caught per message
  (recorded as failed, put on the retry list). A message Gmail keeps refusing (non-404 error) is retried on the
  next two ticks, then moved to the retry list so the backlog and cursor move on. Running out of time
  (`GoogleTimeout`: the request budget or a network timeout) just ends the tick and never counts against the
  message. Ids are never dropped for fetch errors: on the retry list they back off exponentially up to a day.
  Each id gets at most one attempt per tick, and processing it from the backlog restarts its retry wait.
- **One sync per user at a time.** Cron, Gmail push and "Check now" can overlap, so `sync_user` takes a lease
  (`sync_state["gmail_lock"]`, 120 s, taken by an atomic UPDATE/INSERT, serialised with a transaction-level
  advisory lock on Postgres). A second caller returns `busy`. Session-level advisory locks are not used because
  Supabase's transaction pooler may run consecutive statements on different connections.
- **Resumable, lossless sync.** A Gmail sync is a backlog run stored in `sync_state["gmail_run"]`: the candidate
  ids (all history pages, or sender-query pages with their `pageToken`) and the target history id. Each tick
  processes up to `GMAIL_MAX_MESSAGES_PER_SYNC` within its time budget; each id leaves the backlog once handled
  (ingested, another sender's mail, or deleted since listing — Gmail's 404 is skipped). The history cursor and
  the cadence move only when the backlog is empty, and a run in progress is resumed on the next tick.
  The backlog holds at most 5 000 ids, which bounds memory, never mail: a listing keeps its page token and goes
  on once the backlog drains, and once history paging passes that many new messages it stops and the run
  switches to the sender-filtered listing instead. Settings shows the remaining backlog, the retry list and that notice.
- **Time budgets.** The tick is capped at 45 s (Vercel `maxDuration` is 60 s), WhatsApp webhooks get 10 s to
  build a reply (Twilio gives up at 15 s), and Gmail push syncs for 6 s before acking (Pub/Sub's deadline is
  10 s; the tick finishes the rest). Under a deadline, `app/budget.py` makes every outbound call (Gmail,
  Twilio, Meta, LLM) refuse to start when too little time is left, and gives it an httpx timeout whose four
  phases together fit in what remains. An LLM fallback that can't fit is skipped: the WhatsApp message gets the
  deterministic reply, an email goes on the retry list. Users are processed in a rotating order.
- **Matching once per batch.** Receipt/order matching scans waiting items, so the Gmail sync and the batch API
  run it once at the end; single-email paths (inbound, manual) run it immediately.

### Order ↔ payment matching (`matching/orders.py`)
Candidates: successful email/statement debits not already linked to an order, inside a window
(delivered orders: 48 h before to 1 h after the email; otherwise ±3 h), with amount within
`ORDER_AMOUNT_TOLERANCE` or up to `ORDER_WALLET_TOLERANCE_PCT` *less* (wallet / coupon).
- one candidate whose payee resembles the merchant → `matched`
- several strong candidates → the single exact-amount one, else `ambiguous` (all candidates flagged for review;
  the drawer asks "Is this one of these orders?")
- no merchant evidence, one exact amount within 3 h → `proposed` (linked, transaction forced to review)
- nothing after `ORDER_RETRY_HOURS` → `expired`
`orders.transaction_id` is unique, so a payment can never belong to two orders; manual linking refuses with 409.

## Tenancy and security

- **Every row has `user_id`.** The API resolves the user once per request (`current_user`) and every query
  filters by it. Global rows exist only for the seeded merchant master (`merchants.user_id IS NULL`).
  `person_identifiers` became per-user in migration 0003 (it was globally unique before).
- **No direct table access from clients.** The browser uses Supabase only to sign in; all data goes through the
  API, which connects with the database owner role. Migration 0006 revokes every table, sequence and default
  privilege from the `anon` and `authenticated` roles, so the public anon key (or a user JWT) cannot read or
  write tables through PostgREST. RLS stays enabled on every table as a second line of defence, with the owner
  policies reduced to select-only (`app_user_id()` maps `auth.uid()` to `users.id`); `api_tokens` and
  `integrations` have no policies at all.
- **Users.** First Supabase sign-in creates a `users` row keyed by `auth_user_id`; a row with the same email and
  no auth link (data copied from SQLite) is claimed instead. `ALLOWED_EMAILS` gates who can sign in at all.
  With it empty, only the first person to sign in gets a ledger (`OPEN_SIGNUP=true` lifts that).
- **Forged emails.** An email counts only if Gmail's own check says it really came from the bank or shop
  (`doubt_about` in `integrations/google.py`: DMARC, or aligned DKIM/SPF) and Gmail didn't file it as spam.
  A doubtful one is never booked and never dropped silently: it is listed in Settings with the reason.
- **Browser protection.** `frontend/middleware.ts` sends a content security policy with a one-time code per page
  view; `backend/app/hardening.py` marks every API answer private and uncacheable. API docs pages are off when deployed.
- **No payment ability.** Gmail access is read-only, no bank credentials are stored, and no code path pays or transfers.
- **Attack tests** live in `backend/tests/test_security.py` and run on every push.
- **Secrets at rest.** Gmail refresh tokens are Fernet-encrypted (`TOKEN_ENCRYPTION_KEY`); PATs are stored as
  SHA-256 hashes with a display prefix; OAuth `state` is HMAC-signed and expires in 15 minutes.
- **Machine endpoints** (`public_routes.py`) each verify their own proof: `CRON_SECRET` (constant-time),
  Twilio `X-Twilio-Signature` (HMAC-SHA1 over URL + sorted params, auth token), Meta `X-Hub-Signature-256`,
  `GMAIL_PUSH_TOKEN`, and the per-user secret inbound token. Webhook retries are de-duplicated by message id.
- **WhatsApp numbers are verified.** Saving a number stores it as *pending* with a hashed one-time code; it
  becomes `users.whatsapp_number` only when a signed webhook delivers `LINK <code>` from that number. Messages
  from unverified numbers never touch a ledger. Five wrong codes from the pending number cancel the code.
- **Gmail OAuth is bound to the user.** Google redirects to the website (`/integrations/google`), which posts the
  code with the user's session to `POST /api/integrations/google/complete`; the signed state must name that same
  user. A Gmail address can be connected to only one user (checked on connect, unique index in 0006).
- **JWTs**: audience, expiry and issuer are verified, 30 s leeway. The issuer is `SUPABASE_JWT_ISSUER` if set
  (needed with a custom Supabase Auth domain), otherwise `{SUPABASE_URL}/auth/v1`.
- **Dev mode** (`AUTH_MODE=dev`, no sign-in) must be set explicitly (the default is `supabase`) and refuses to
  serve on Vercel or with any non-SQLite database.
- **PATs** can read and write ledger data but cannot create PATs, connect Gmail or change the profile.

## Flat, pocket and check-up

- **Flat** (`app/flat.py`): shared costs live in their own account (`payment_method = 'flat'`). A bank payment for the
  flat keeps its full amount (`flat_expense`); a hidden credit (`flat_share`) takes off the flatmates' part, so
  spending totals show only your share. What a flatmate paid is a `flat_share` debit for your share. Settling is
  `flat_settlement`, never spending. Who took part is stored with each payment, so a later move-in changes nothing old.
- **Pocket** (`app/cash/wallet.py`): last count plus every cash move since. A noted bank/cash move gives way to the
  bank's own record of it, so it is counted once.
- **Check-up** (`app/assistant/checkup.py`, `POST /api/checkup`): plain checks first, then one optional model call.
  The model may only pick from a payment's real buttons. A suggestion is "sure" only if the model and Ledger's own
  ranking agree, and an insight is dropped unless every figure in it is one Ledger worked out. It never saves.

## LLM cost and privacy controls (`app/llm/`)

Used only for: (a) a bank alert no parser reads, (b) an order email from a known shop in an unknown layout,
(c) a WhatsApp message the regex can't read, (d) an assistant question with no matching intent.

1. **Off by default** (`LLM_PROVIDER=none`); everything degrades to "needs review".
2. **Redaction** before sending: salutation names → "Customer", the names of the user's people/contacts →
   `PERSON_n` (restored on the server after the answer), emails, phone numbers, card/account numbers
   (last 4 kept), address blocks dropped, footers cut, input capped at 2 000 chars. The assistant receives only
   aggregates (`summary_for_llm`), never transactions or people's names.
3. **Learned templates.** After a successful bank-alert extraction, a regex is built from the email with the
   extracted values as named groups and verified against the source. The next alert in that format is parsed
   locally — no call.
4. **Cache.** Extracted *values* are cached only per exact email content (`hash(sender, text)`), so a retry of
   the same email is free but another email in the same layout never reuses its amount, date or reference.
   Per layout (`hash(sender, number-masked text)`) only a failure count is kept: after two unusable or
   rejected answers (e.g. an amount or reference that isn't in the email) that layout is no longer sent.
5. **Strict output.** Responses must be JSON matching a pydantic schema; anything else is `invalid` → review.
6. **Daily cap** per user (`LLM_DAILY_CALL_LIMIT`, default 50); every call is logged in `llm_calls`
   (purpose, status, tokens, latency). Settings shows today's count and the month's breakdown.
7. LLM-derived transactions say so in their classification reasons and carry an `llm_parsed` hint.

## Real-time and external access

- **Dashboard freshness:** pages poll every 30 s while visible (`useApi(path, { poll: POLL_MS })`). Supabase
  Realtime was not used: the browser would need direct table access (anon key + RLS), adding a second data path
  to secure, for a single-user app where 30 s is plenty.
- **Claude or scripts:** create a personal access token in Settings and call the API with
  `Authorization: Bearer pat_…` (e.g. `GET /api/overview`, `GET /api/transactions?needs_review=true`,
  `POST /api/assistant`). `/api/sync/gmail` and `/api/sync/gmail/external-parsed` still accept emails pushed by
  an external reader.
- **Supabase MCP:** gives an assistant SQL access to the database. Use it in read-only mode scoped to this
  project. It bypasses the API's per-user filtering — fine for the owner of a single-user deployment, not for a
  shared one.

## Onboarding another user

1. Add their email to `ALLOWED_EMAILS` (API project) and redeploy.
2. Gmail: add them as a *test user* in Google Cloud (or publish the app; see SETUP Part 5), or have them use
   their own inbound address (Settings → Advanced → Forward emails), which needs no Google access.
3. They sign in, enter their WhatsApp number in Settings and send the shown `LINK <code>` from that phone (each
   verified number maps to exactly one user); on the Twilio sandbox they first send the join code.
Everything else — cadence, LLM cap, rules, people, merchants they add — is per user.

## Local vs production

| | Local | Production |
|---|---|---|
| DB | SQLite (`DATABASE_URL=sqlite:///…`); tables via `create_all`, new columns added in place on start-up | Supabase Postgres via the transaction pooler; schema from `supabase/migrations` |
| Auth | `AUTH_MODE=dev`, first user | `AUTH_MODE=supabase` |
| Server | `uvicorn app.main:app` | `backend/api/index.py` on Vercel (`vercel.json` routes everything to it) |
| Timer | `curl -X POST …/api/cron/tick` | `.github/workflows/cron.yml` |

Note on old local SQLite databases: unique constraints added in this version (e.g. per-user
`person_identifiers`, `users.whatsapp_number`) are not retrofitted onto existing SQLite tables; the columns are
added and `bootstrap.py` backfills `person_identifiers.user_id`. Postgres gets the constraints from the
migrations.
