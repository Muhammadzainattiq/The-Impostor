-- The tables. Safe to run at every start.
--
-- Everything sits in its own schema, which Supabase's public API doesn't serve.
-- Visitors only see what the app shows them.

select pg_advisory_xact_lock(74205501);

create schema if not exists impostor;

create table if not exists impostor.rounds (
  id        uuid primary key default gen_random_uuid(),
  made_at   timestamptz not null default clock_timestamp(),
  status    text not null default 'waiting' check (status in ('waiting', 'running', 'done')),
  seed      int not null,
  agent     text,                              -- who gets the file, or null if nobody does
  sample    text,                              -- one of our own files, or null if a visitor wrote this one
  file_name text,
  file_text text,
  visitor   text not null,                     -- a one-way hash, only used for the limits
  outcome   jsonb
);
create index if not exists rounds_in_line on impostor.rounds (made_at) where status <> 'done';
create index if not exists rounds_by_time on impostor.rounds (made_at);

-- The work log: everything that happens in a round is one row. Rows are only ever added.
create table if not exists impostor.events (
  id        bigint generated always as identity primary key,
  round_id  uuid not null references impostor.rounds (id),
  at        timestamptz not null default clock_timestamp(),
  kind      text not null,
  agent     text,
  step      text,
  key       text not null,
  data      jsonb not null default '{}',
  unique (round_id, key)                       -- the same thing can't happen twice, a payment least of all
);
create index if not exists events_in_order on impostor.events (round_id, id);

create table if not exists impostor.agent_keys (
  round_id  uuid not null references impostor.rounds (id),
  agent     text not null,
  gen       int not null,                      -- 1 is the first agent in this seat, 2 the one that replaced it
  key_hash  text not null unique,
  locked_at timestamptz,
  primary key (round_id, agent, gen)
);

create or replace function impostor.only_add() returns trigger language plpgsql as $$
begin
  raise exception 'the work log can only be added to';
end $$;
create or replace trigger only_add before update or delete on impostor.events
  for each row execute function impostor.only_add();
create or replace trigger only_add_all before truncate on impostor.events
  for each statement execute function impostor.only_add();

-- Rows are added one transaction at a time. So a row never turns up behind one a page has already read.
create or replace function impostor.in_turn() returns trigger language plpgsql as $$
begin
  perform pg_advisory_xact_lock(74205502);
  return null;
end $$;
create or replace trigger in_turn before insert on impostor.events
  for each statement execute function impostor.in_turn();

-- Every new row rings a bell, so open pages hear about it at once.
create or replace function impostor.ring() returns trigger language plpgsql as $$
begin
  perform pg_notify('impostor_events', new.round_id::text);
  return null;
end $$;
create or replace trigger ring after insert on impostor.events
  for each row execute function impostor.ring();

-- A second lock on the door: with no policy, row security shows nobody but the owner anything.
alter table impostor.rounds enable row level security;
alter table impostor.events enable row level security;
alter table impostor.agent_keys enable row level security;

-- ---------- checks of companies' own logs ----------

create table if not exists impostor.checks (
  id        uuid primary key default gen_random_uuid(),
  made_at   timestamptz not null default clock_timestamp(),
  status    text not null default 'waiting' check (status in ('waiting', 'running', 'done')),
  name      text not null,
  log       text not null,                     -- exactly what we were sent. Deleted with the whole check after a day
  visitor   text not null,
  report    jsonb
);
create index if not exists checks_in_line on impostor.checks (made_at) where status <> 'done';
create index if not exists checks_by_time on impostor.checks (made_at);

-- Every answer and every verdict of a check. If its server dies, another one reads them and goes on from there.
create table if not exists impostor.check_rows (
  check_id  uuid not null references impostor.checks (id) on delete cascade,
  n         int not null,
  at        timestamptz not null,
  kind      text not null,
  step      text,
  key       text not null,
  data      jsonb not null,
  primary key (check_id, n),
  unique (check_id, key)
);

create or replace function impostor.ring_check() returns trigger language plpgsql as $$
begin
  perform pg_notify('impostor_events', new.check_id::text);
  return null;
end $$;
create or replace trigger ring after insert on impostor.check_rows
  for each row execute function impostor.ring_check();

alter table impostor.checks enable row level security;
alter table impostor.check_rows enable row level security;

-- ---------- the lines ----------

-- A new job wakes every server that has room for it, not only the one that took it in.
create or replace function impostor.ring_line() returns trigger language plpgsql as $$
begin
  perform pg_notify('impostor_events', 'line:' || tg_table_name);
  return null;
end $$;
create or replace trigger ring_line after insert on impostor.rounds
  for each statement execute function impostor.ring_line();
create or replace trigger ring_line after insert on impostor.checks
  for each statement execute function impostor.ring_line();
