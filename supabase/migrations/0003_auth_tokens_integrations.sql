-- Accounts without Claude: Supabase Auth users, personal access tokens,
-- per-user Gmail connections, inbound-email tokens and WhatsApp numbers.
-- Also makes person identifiers per-user (they were globally unique).

-- ---------------------------------------------------------------------------
-- users: identity and per-user channels
-- ---------------------------------------------------------------------------
alter table users add column if not exists email           text;
alter table users add column if not exists whatsapp_number text;   -- E.164, e.g. +919800000000
alter table users add column if not exists ingest_token    text;   -- secret inbound-email address
create unique index if not exists users_email_uq on users (lower(email)) where email is not null;
create unique index if not exists users_whatsapp_uq on users (whatsapp_number) where whatsapp_number is not null;
create unique index if not exists users_ingest_token_uq on users (ingest_token) where ingest_token is not null;

-- ---------------------------------------------------------------------------
-- people: where a person came from; identifiers scoped to their owner
-- ---------------------------------------------------------------------------
alter table people add column if not exists source text not null default 'manual'
  check (source in ('manual','contacts','review'));

alter table person_identifiers add column if not exists user_id uuid references users(id) on delete cascade;
update person_identifiers pi set user_id = p.user_id from people p where p.id = pi.person_id and pi.user_id is null;
alter table person_identifiers alter column user_id set not null;
alter table person_identifiers drop constraint if exists person_identifiers_kind_value_key;
alter table person_identifiers drop constraint if exists person_identifiers_kind_check;
alter table person_identifiers add constraint person_identifiers_kind_check
  check (kind in ('upi','account','alias','phone','email','name'));
create unique index if not exists person_identifiers_user_kind_value_uq on person_identifiers (user_id, kind, value);
create index if not exists person_identifiers_user_idx on person_identifiers (user_id);

drop policy if exists via_person on person_identifiers;
drop policy if exists owner_all on person_identifiers;
create policy owner_all on person_identifiers for all using (user_id = app_user_id()) with check (user_id = app_user_id());

-- ---------------------------------------------------------------------------
-- personal access tokens (only a SHA-256 hash is stored)
-- ---------------------------------------------------------------------------
create table if not exists api_tokens (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users(id) on delete cascade,
  name          text not null,
  token_prefix  text not null,
  token_hash    text not null unique,
  last_used_at  timestamptz,
  revoked_at    timestamptz,
  created_at    timestamptz not null default now()
);
create index if not exists api_tokens_user_idx on api_tokens (user_id);

-- ---------------------------------------------------------------------------
-- connected accounts (Gmail). The refresh token is Fernet-encrypted by the API.
-- ---------------------------------------------------------------------------
create table if not exists integrations (
  id                      uuid primary key default gen_random_uuid(),
  user_id                 uuid not null references users(id) on delete cascade,
  provider                text not null check (provider in ('google')),
  account_email           text,
  encrypted_refresh_token text,
  scopes                  text,
  history_id              text,                 -- Gmail incremental-sync cursor
  status                  text not null default 'connected' check (status in ('connected','error','revoked')),
  last_error              text,
  last_sync_at            timestamptz,
  watch_expires_at        timestamptz,
  created_at              timestamptz not null default now(),
  updated_at              timestamptz not null default now(),
  unique (user_id, provider)
);
create index if not exists integrations_account_email_idx on integrations (lower(account_email));

-- Secrets: RLS on with no policies, so only the service role (the API) can read them.
alter table api_tokens enable row level security;
alter table integrations enable row level security;
