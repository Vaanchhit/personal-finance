-- Sync bookkeeping for the Claude-driven Gmail sync and Twilio WhatsApp polling.
create table if not exists sync_state (
  user_id    uuid not null references users(id) on delete cascade,
  key        text not null,
  value      jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  primary key (user_id, key)
);
alter table sync_state enable row level security;
drop policy if exists owner_all on sync_state;
create policy owner_all on sync_state for all using (user_id = app_user_id()) with check (user_id = app_user_id());
