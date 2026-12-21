-- 0006: sync/linking state, dedup support, and locking the tables away from
-- the browser.
--
-- Note on 0002: its header still says "Claude-driven Gmail sync". That table
-- now holds the in-app Gmail sync state (resumable backlog run, cadence) and
-- WhatsApp bookkeeping. Applied migrations are not edited, hence this note.

-- Failed emails are retried on later deliveries, up to 3 attempts.
alter table email_events add column if not exists attempts integer not null default 1;
-- the same email arriving via Gmail and via forwarding is recognised by content
create index if not exists email_events_body_sha on email_events (user_id, body_sha256);

-- WhatsApp numbers are verified: the number is stored in whatsapp_number only
-- after a message from it carries the one-time code (stored hashed).
alter table users add column if not exists whatsapp_pending_number  text;
alter table users add column if not exists whatsapp_link_code_hash  text;
alter table users add column if not exists whatsapp_link_expires_at timestamptz;

-- One Gmail mailbox belongs to one Ledger user (push notifications are routed by address).
create unique index if not exists integrations_google_account_unique
  on integrations (lower(account_email)) where provider = 'google' and account_email is not null;

-- ---------------------------------------------------------------------------
-- Row-level security, tightened.
--
-- The browser holds only the public anon key and uses Supabase for sign-in;
-- every read and write goes through the API, which connects with the
-- database owner role. Earlier migrations gave signed-in users "for all"
-- policies, which would let a browser write straight to PostgREST and skip
-- the API's validation. Clients now get no table privileges at all; RLS stays
-- enabled (with the owner policies left as select-only) as a second line of
-- defence should a grant ever be re-added.
-- ---------------------------------------------------------------------------
revoke all on all tables    in schema public from anon, authenticated;
revoke all on all sequences in schema public from anon, authenticated;
alter default privileges in schema public revoke all on tables    from anon, authenticated;
alter default privileges in schema public revoke all on sequences from anon, authenticated;

do $$
declare
  r record;
begin
  -- every "for all" owner policy becomes read-only
  for r in select schemaname, tablename, policyname, qual from pg_policies
           where schemaname = 'public' and cmd = 'ALL' loop
    execute format('drop policy %I on %I.%I', r.policyname, r.schemaname, r.tablename);
    execute format('create policy %I on %I.%I for select using (%s)', r.policyname, r.schemaname, r.tablename, r.qual);
  end loop;
end $$;
