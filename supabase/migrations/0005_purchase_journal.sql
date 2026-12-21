-- Purchase journal: orders parsed from shop emails and their line items,
-- reconciled to bank transactions.

create table if not exists orders (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references users(id) on delete cascade,
  merchant         text not null,
  order_ref        text not null,                      -- merchant order id, or a content hash
  order_time       timestamptz not null,
  total            numeric(12,2),
  currency         text not null default 'INR',
  status           text not null default 'placed' check (status in ('placed','delivered','cancelled')),
  source_id        uuid references email_events(id) on delete set null,
  parser           text,
  confidence       numeric(4,3) not null default 0,
  details          jsonb not null default '{}'::jsonb, -- fees, discounts, email ids, match candidates
  transaction_id   uuid unique references transactions(id) on delete set null,   -- never two orders per payment
  match_status     text not null default 'unmatched'
                   check (match_status in ('unmatched','matched','proposed','ambiguous','expired','rejected')),
  match_confidence numeric(4,3),
  match_reason     jsonb not null default '[]'::jsonb,
  created_at       timestamptz not null default now(),
  unique (user_id, merchant, order_ref)
);
create index if not exists orders_user_time_idx on orders (user_id, order_time desc);

create table if not exists order_items (
  id               uuid primary key default gen_random_uuid(),
  user_id          uuid not null references users(id) on delete cascade,
  order_id         uuid not null references orders(id) on delete cascade,
  position         integer not null default 0,
  name             text not null,
  normalized_name  text not null,                       -- groups repeat purchases
  quantity         numeric(10,2) not null default 1,
  unit_price       numeric(12,2),
  total_price      numeric(12,2),
  brand            text,
  category         text,
  subcategory      text,
  created_at       timestamptz not null default now()
);
create index if not exists order_items_order_idx on order_items (order_id);
create index if not exists order_items_user_name_idx on order_items (user_id, normalized_name);

do $$
declare t text;
begin
  foreach t in array array['orders','order_items']
  loop
    execute format('alter table %I enable row level security', t);
    execute format('drop policy if exists owner_all on %I', t);
    execute format('create policy owner_all on %I for all using (user_id = app_user_id()) with check (user_id = app_user_id())', t);
  end loop;
end $$;
