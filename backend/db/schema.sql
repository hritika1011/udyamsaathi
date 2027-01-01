-- UdyamSaathi database schema. Run this once in the Supabase SQL editor.
-- Safe to re-run (everything uses 'if not exists').

create extension if not exists vector;
create extension if not exists pgcrypto;

create table if not exists users (
  id uuid primary key default gen_random_uuid(),
  wa_id text unique not null,              -- WhatsApp number (e.g. 9198xxxxxxxx)
  name text,
  language text,                           -- 'kn' | 'hi' | 'en' | null (not chosen yet)
  journey_token text unique not null default encode(gen_random_bytes(9),'hex'),
  last_inbound_at timestamptz,             -- for the 24-hour window
  created_at timestamptz default now()
);

create table if not exists business_profiles (
  user_id uuid primary key references users(id) on delete cascade,
  data jsonb not null default '{}'::jsonb, -- see §6.4 for fields
  is_complete boolean default false,
  updated_at timestamptz default now()
);

create table if not exists messages (
  id bigserial primary key,
  user_id uuid references users(id) on delete cascade,
  role text not null,                      -- 'user' | 'assistant' | 'tool'
  content text not null,
  meta jsonb default '{}'::jsonb,
  created_at timestamptz default now()
);

create table if not exists processed_wa_messages (   -- dedupe webhook retries
  wa_message_id text primary key,
  received_at timestamptz default now()
);

create table if not exists tasks (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references users(id) on delete cascade,
  rule_id text not null,                   -- id from requirements.yaml
  stage text not null,                     -- establish | comply | sell | grow
  position int not null,
  status text not null default 'todo',     -- todo | in_progress | done | skipped
  due_date date,
  reminder_sent_at timestamptz,
  notes jsonb default '{}'::jsonb,         -- e.g. {"fssai_number": "..."}
  updated_at timestamptz default now(),
  unique (user_id, rule_id)
);

create table if not exists documents (
  id uuid primary key default gen_random_uuid(),
  user_id uuid references users(id) on delete cascade,
  kind text not null,                      -- label_pdf | label_png | listing | datasheet | checklist
  title text,
  url text not null,
  created_at timestamptz default now()
);

create table if not exists sources (       -- one row per entry in knowledge/sources.yaml
  id text primary key,                     -- source id, e.g. 'fssai_labelling_regs'
  title text not null,
  url text not null,
  kind text not null default 'document',   -- 'document' | 'watch_page' (a "what's new" list)
  review_status text not null default 'ok',-- 'ok' | 'needs_review' (changed, team hasn't checked)
  last_checked_at timestamptz,
  last_changed_at timestamptz
);

create table if not exists source_versions (
  id bigserial primary key,
  source_id text references sources(id) on delete cascade,
  sha256 text not null,                    -- fingerprint of the NORMALISED extracted text
  fetched_at timestamptz default now(),
  status text not null default 'active',   -- 'active' | 'superseded'
  text_path text,                          -- where the extracted text is stored
  unique (source_id, sha256)
);
-- The extracted text itself (Phase 5), so a later change can be compared with it.
alter table source_versions add column if not exists text text;

create table if not exists source_changes (
  id bigserial primary key,
  source_id text references sources(id) on delete cascade,
  kind text not null,                      -- 'changed' | 'new_document' | 'unreachable'
  old_version_id bigint references source_versions(id),
  new_version_id bigint references source_versions(id),
  new_url text,                            -- for 'new_document' found on a watch page
  summary text,                            -- LLM "what changed" note
  affected_rule_ids text[] default '{}',
  users_notified_at timestamptz,
  reviewed_by text,
  reviewed_at timestamptz,
  created_at timestamptz default now()
);

create table if not exists knowledge_chunks (
  id bigserial primary key,
  source_id text not null references sources(id) on delete cascade,
  version_id bigint not null references source_versions(id) on delete cascade,
  source_title text not null,
  source_url text not null,
  page int,
  chunk_index int not null,
  content text not null,
  embedding vector(768),
  unique (version_id, chunk_index)
);
create index if not exists knowledge_chunks_embedding_idx
  on knowledge_chunks using hnsw (embedding vector_cosine_ops);

create table if not exists answer_cache (
  key text primary key,                    -- hash of (language, normalized question)
  answer text not null,
  source_ids text[] default '{}',          -- deleted when any of these sources change
  created_at timestamptz default now()
);

create table if not exists outbox (        -- DRY_RUN log of outbound messages
  id bigserial primary key,
  wa_id text not null,
  payload jsonb not null,
  created_at timestamptz default now()
);

-- Phase 5: fast lookups for search and the answer cache
create index if not exists source_versions_active_idx
  on source_versions (source_id) where status = 'active';
create index if not exists answer_cache_source_ids_idx on answer_cache using gin (source_ids);

-- Phase 9: "a rule changed" notices already sent (each user is told once per change)
create table if not exists change_notices (
  change_id bigint not null references source_changes(id) on delete cascade,
  user_id uuid not null references users(id) on delete cascade,
  sent_at timestamptz default now(),
  primary key (change_id, user_id)
);
create index if not exists tasks_open_due_idx on tasks (due_date) where status in ('todo', 'in_progress');
