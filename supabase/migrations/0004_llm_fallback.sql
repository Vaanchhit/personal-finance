-- Optional LLM fallback: call log (audit + daily cap), result cache and
-- templates learned from successful extractions.

create table if not exists llm_calls (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users(id) on delete cascade,
  provider      text not null,
  model         text,
  purpose       text not null check (purpose in ('bank_alert','order','whatsapp','assistant')),
  status        text not null check (status in ('ok','invalid','error')),
  input_tokens  integer,
  output_tokens integer,
  latency_ms    integer,
  cache_key     text,
  error         text,
  created_at    timestamptz not null default now()
);
create index if not exists llm_calls_user_time_idx on llm_calls (user_id, created_at desc);

create table if not exists llm_cache (
  id          uuid primary key default gen_random_uuid(),
  user_id     uuid not null references users(id) on delete cascade,
  purpose     text not null,
  cache_key   text not null,
  status      text not null check (status in ('ok','invalid','negative')),
  result      jsonb,
  hits        integer not null default 0,
  created_at  timestamptz not null default now(),
  unique (user_id, purpose, cache_key)
);

create table if not exists learned_templates (
  id            uuid primary key default gen_random_uuid(),
  user_id       uuid not null references users(id) on delete cascade,
  purpose       text not null default 'bank_alert',
  sender        text not null,
  pattern       text not null,                      -- regex; values are named groups
  constants     jsonb not null default '{}'::jsonb, -- direction, payment_method, institution …
  hits          integer not null default 0,
  is_active     boolean not null default true,
  created_at    timestamptz not null default now(),
  last_used_at  timestamptz
);
create index if not exists learned_templates_user_sender_idx on learned_templates (user_id, sender);

do $$
declare t text;
begin
  foreach t in array array['llm_calls','llm_cache','learned_templates']
  loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists owner_all on %I', t);
    execute format('create policy owner_all on %I for all using (user_id = app_user_id()) with check (user_id = app_user_id())', t);
  end loop;
end $$;
