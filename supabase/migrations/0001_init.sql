-- Personal Finance Tracker — canonical schema (Supabase / PostgreSQL)
-- Mirrors backend/app/models.py. The backend connects with the service role;
-- RLS keeps every row scoped to its owner for any direct client access.

create extension if not exists "pgcrypto";

-- ---------------------------------------------------------------------------
-- Users & accounts
-- ---------------------------------------------------------------------------
create table if not exists users (
  id            uuid primary key default gen_random_uuid(),
  auth_user_id  uuid unique references auth.users(id) on delete cascade,
  display_name  text,
  currency      text not null default 'INR',
  timezone      text not null default 'Asia/Kolkata',
  preferences   jsonb not null default '{}'::jsonb,
  created_at    timestamptz not null default now()
);

create table if not exists accounts (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users(id) on delete cascade,
  name          text not null,
  institution   text not null,                          -- hdfc, icici, sbi, axis …
  account_type  text not null check (account_type in ('savings','current','credit_card','wallet','cash')),
  mask          text,                                   -- last 4 digits
  identifiers   jsonb not null default '[]'::jsonb,     -- own VPAs / masked numbers, used for own-account transfer detection
  is_active     boolean not null default true,
  created_at    timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Ingestion
-- ---------------------------------------------------------------------------
create table if not exists email_events (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null references users(id) on delete cascade,
  provider        text not null default 'gmail',
  message_id      text not null,
  sender          text,
  subject         text,
  received_at     timestamptz,
  message_kind    text,                                  -- bank_alert, receipt, mandate, ignored
  parser          text,
  status          text not null default 'received' check (status in ('received','parsed','duplicate','ignored','failed')),
  error           text,
  body_sha256     text,                                  -- fingerprint only; full bodies are not stored
  created_at      timestamptz not null default now(),
  unique (user_id, provider, message_id)
);

-- ---------------------------------------------------------------------------
-- Counterparties
-- ---------------------------------------------------------------------------
create table if not exists merchants (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid references users(id) on delete cascade,  -- null = global merchant
  name          text not null,
  category      text not null,
  subcategory   text,
  patterns      jsonb not null default '[]'::jsonb,           -- case-insensitive substrings / VPAs
  default_transaction_type text not null default 'purchase',
  default_accounting_treatment text not null default 'expense',
  is_subscription_merchant boolean not null default false,
  created_at    timestamptz not null default now()
);

create table if not exists people (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users(id) on delete cascade,
  name          text not null,
  notes         text,
  created_at    timestamptz not null default now()
);

create table if not exists person_identifiers (
  id            uuid primary key default gen_random_uuid(),
  person_id     uuid not null references people(id) on delete cascade,
  kind          text not null check (kind in ('upi','account','alias','phone')),
  value         text not null,
  created_at    timestamptz not null default now(),
  unique (kind, value)
);

-- ---------------------------------------------------------------------------
-- Master ledger
-- ---------------------------------------------------------------------------
create table if not exists transactions (
  id                     uuid primary key default gen_random_uuid(),
  user_id                uuid not null references users(id) on delete cascade,
  account_id             uuid references accounts(id),
  source_type            text not null check (source_type in ('email','manual','cash','statement','whatsapp')),
  source_id              uuid references email_events(id),
  bank_reference         text,                                 -- UPI RRN / auth code / txn ref
  fingerprint            text not null,                        -- dedup key when no reference exists
  transaction_date       timestamptz not null,
  amount                 numeric(14,2) not null check (amount >= 0),
  currency               text not null default 'INR',
  direction              text not null check (direction in ('debit','credit')),
  raw_description        text not null,                        -- never overwritten
  counterparty_type      text not null default 'unknown' check (counterparty_type in ('merchant','person','bank','self','unknown')),
  counterparty_identifier text,                                -- VPA / descriptor as seen in the alert
  counterparty_name      text,
  merchant_id            uuid references merchants(id),
  person_id              uuid references people(id),
  category               text,
  subcategory            text,
  transaction_type       text not null default 'unknown',      -- purchase, refund, transfer, own_transfer, investment, loan, loan_repayment, reimbursement, shared_expense, gift, income, cash_withdrawal, card_bill_payment, fee, reversal, unknown
  accounting_treatment   text not null default 'unclassified' check (accounting_treatment in ('expense','expense_reduction','income','asset_movement','liability_movement','adjustment','unclassified')),
  payment_method         text,                                 -- upi, card, netbanking, imps, neft, atm, cash, autopay
  confidence             numeric(4,3) not null default 0,
  classification_source  text,                                 -- rule, merchant, receipt, pattern, model, llm, manual, system
  classification_reason  jsonb not null default '[]'::jsonb,   -- list of evidence strings
  needs_review           boolean not null default false,
  review_prompt          text,
  status                 text not null default 'success' check (status in ('pending','success','failed','reversed','superseded')),
  related_transaction_id uuid references transactions(id),     -- refund→original, reversal→original, auth→settlement
  fixed_or_variable      text check (fixed_or_variable in ('fixed','variable')),
  notes                  text,
  created_at             timestamptz not null default now(),
  updated_at             timestamptz not null default now()
);
create unique index if not exists transactions_bank_ref_uq
  on transactions (user_id, account_id, bank_reference, direction) where bank_reference is not null;
create unique index if not exists transactions_fingerprint_uq on transactions (user_id, fingerprint);
create index if not exists transactions_date_idx on transactions (user_id, transaction_date desc);
create index if not exists transactions_review_idx on transactions (user_id) where needs_review;

create table if not exists classification_rules (
  id              uuid primary key default gen_random_uuid(),
  user_id         uuid not null references users(id) on delete cascade,
  match_field     text not null check (match_field in ('counterparty_identifier','counterparty_name','description_contains')),
  match_value     text not null,
  set_category    text,
  set_subcategory text,
  set_transaction_type text,
  set_accounting_treatment text,
  set_person_id   uuid references people(id) on delete cascade,
  set_merchant_id uuid references merchants(id) on delete cascade,
  created_from_transaction_id uuid references transactions(id) on delete set null,
  times_applied   integer not null default 0,
  is_active       boolean not null default true,
  created_at      timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Receipts & reconciliation
-- ---------------------------------------------------------------------------
create table if not exists receipts (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users(id) on delete cascade,
  source_id     uuid references email_events(id),
  provider      text not null,                   -- uber, rapido, ola …
  receipt_time  timestamptz not null,
  fare          numeric(12,2) not null,
  details       jsonb not null default '{}'::jsonb,
  match_status  text not null default 'unmatched' check (match_status in ('unmatched','matched','ambiguous','expired')),
  created_at    timestamptz not null default now()
);

create table if not exists transaction_matches (
  id              uuid primary key default gen_random_uuid(),
  transaction_id  uuid not null references transactions(id) on delete cascade,
  receipt_id      uuid not null unique references receipts(id) on delete cascade,   -- a receipt cannot be matched twice
  amount_difference numeric(12,2) not null,
  minutes_apart   numeric(8,2) not null,
  confidence      numeric(4,3) not null,
  status          text not null default 'confirmed' check (status in ('proposed','confirmed','rejected')),
  created_at      timestamptz not null default now()
);

create table if not exists reimbursements (
  id                       uuid primary key default gen_random_uuid(),
  user_id                  uuid not null references users(id) on delete cascade,
  expense_transaction_id   uuid not null references transactions(id) on delete cascade,
  reimbursement_transaction_id uuid references transactions(id) on delete set null,
  person_id                uuid references people(id),
  amount_expected          numeric(12,2) not null,
  amount_received          numeric(12,2) not null default 0,
  status                   text not null default 'outstanding' check (status in ('outstanding','partial','settled','written_off')),
  created_at               timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Recurring commitments (mandates and subscriptions are deliberately separate)
-- ---------------------------------------------------------------------------
create table if not exists mandates (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users(id) on delete cascade,
  source_id     uuid references email_events(id),
  payee         text not null,
  umrn          text,                               -- mandate reference
  max_amount    numeric(12,2),
  frequency     text,
  start_date    date,
  status        text not null default 'active' check (status in ('active','paused','revoked','expired')),
  merchant_id   uuid references merchants(id),
  created_at    timestamptz not null default now()
);

create table if not exists subscriptions (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references users(id) on delete cascade,
  name             text not null,
  merchant_id      uuid references merchants(id),
  mandate_id       uuid references mandates(id),
  cadence          text not null check (cadence in ('monthly','quarterly','annual')),
  amount           numeric(12,2) not null,
  previous_amount  numeric(12,2),
  last_charged_at  timestamptz,
  next_expected_at timestamptz,
  status           text not null default 'active' check (status in ('active','paused','cancelled','failing')),
  detection_source text not null,                    -- pattern, mandate, manual
  confidence       numeric(4,3) not null default 0,
  evidence_transaction_ids jsonb not null default '[]'::jsonb,
  failed_attempts  integer not null default 0,
  user_marked_unused boolean not null default false,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Cash
-- ---------------------------------------------------------------------------
create table if not exists cash_entries (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references users(id) on delete cascade,
  transaction_id uuid references transactions(id) on delete cascade,
  description    text not null,
  amount         numeric(12,2) not null,
  category       text,
  spent_on       date not null,
  channel        text not null check (channel in ('dashboard','whatsapp')),
  raw_message    text,
  created_at     timestamptz not null default now()
);

create table if not exists reminder_history (
  id             uuid primary key default gen_random_uuid(),
  user_id        uuid not null references users(id) on delete cascade,
  sent_at        timestamptz not null,
  responded_at   timestamptz,
  status         text not null default 'sent' check (status in ('sent','in_conversation','completed','no_response')),
  -- 'no_response' never implies zero cash spend; the period stays "unknown".
  interval_days_used numeric(5,2) not null,
  entries_recorded integer not null default 0,
  created_at     timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- Insights
-- ---------------------------------------------------------------------------
create table if not exists insights (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users(id) on delete cascade,
  kind          text not null,
  message       text not null,
  severity      text not null default 'info' check (severity in ('info','notice','warning')),
  evidence      jsonb not null default '{}'::jsonb,   -- the numbers behind the sentence
  period        text,
  generated_at  timestamptz not null default now(),
  dismissed     boolean not null default false
);

-- ---------------------------------------------------------------------------
-- Row-level security: each row belongs to the user whose auth id owns it.
-- ---------------------------------------------------------------------------
create or replace function app_user_id() returns uuid
language sql stable security definer set search_path = public as $$
  select id from users where auth_user_id = auth.uid()
$$;

do $$
declare t text;
begin
  foreach t in array array['accounts','email_events','people','transactions','classification_rules',
                           'receipts','reimbursements','mandates','subscriptions','cash_entries',
                           'reminder_history','insights']
  loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists owner_all on %I', t);
    execute format('create policy owner_all on %I for all using (user_id = app_user_id()) with check (user_id = app_user_id())', t);
  end loop;
end $$;

alter table users enable row level security;
drop policy if exists self_access on users;
create policy self_access on users for all using (auth_user_id = auth.uid()) with check (auth_user_id = auth.uid());

alter table merchants enable row level security;
drop policy if exists merchants_read on merchants;
create policy merchants_read on merchants for select using (user_id is null or user_id = app_user_id());
drop policy if exists merchants_write on merchants;
create policy merchants_write on merchants for all using (user_id = app_user_id()) with check (user_id = app_user_id());

alter table person_identifiers enable row level security;
drop policy if exists via_person on person_identifiers;
create policy via_person on person_identifiers for all
  using (exists (select 1 from people p where p.id = person_id and p.user_id = app_user_id()))
  with check (exists (select 1 from people p where p.id = person_id and p.user_id = app_user_id()));

alter table transaction_matches enable row level security;
drop policy if exists via_txn on transaction_matches;
create policy via_txn on transaction_matches for all
  using (exists (select 1 from transactions x where x.id = transaction_id and x.user_id = app_user_id()))
  with check (exists (select 1 from transactions x where x.id = transaction_id and x.user_id = app_user_id()));
