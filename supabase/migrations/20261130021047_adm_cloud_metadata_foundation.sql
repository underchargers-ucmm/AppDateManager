-- ADM cloud metadata only. Local SQLite remains authoritative for execution.
create table public.adm_projects (
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  id uuid not null default gen_random_uuid(),
  name text not null check (char_length(name) between 1 and 200),
  repository_slug text check (repository_slug is null or repository_slug ~ '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$'),
  branch text not null default 'main' check (char_length(branch) between 1 and 200),
  head_sha text check (head_sha is null or head_sha ~ '^[0-9a-f]{40}$'),
  archived_at timestamptz,
  revision bigint not null default 1 check (revision > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id,id)
);
create table public.adm_installations (
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  id uuid not null default gen_random_uuid(),
  label text not null check (char_length(label) between 1 and 160),
  app_version text not null check (char_length(app_version) <= 64),
  platform text not null check (platform in ('macos','linux','windows','other')),
  last_seen_at timestamptz,
  archived_at timestamptz,
  revision bigint not null default 1 check (revision > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id,id)
);
create table public.adm_sessions (
  owner_id uuid not null default auth.uid(),
  id uuid not null default gen_random_uuid(),
  project_id uuid not null,
  installation_id uuid,
  agent_label text not null check (char_length(agent_label) between 1 and 160),
  status text not null default 'active' check (status in ('active','paused','completed','blocked')),
  source_sha text check (source_sha is null or source_sha ~ '^[0-9a-f]{40}$'),
  summary text not null default '' check (char_length(summary) <= 16000),
  next_steps text not null default '' check (char_length(next_steps) <= 16000),
  blockers text not null default '' check (char_length(blockers) <= 8000),
  archived_at timestamptz,
  revision bigint not null default 1 check (revision > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id,id),
  foreign key (owner_id,project_id) references public.adm_projects(owner_id,id) on delete cascade,
  foreign key (owner_id,installation_id) references public.adm_installations(owner_id,id)
);
create table public.adm_features (
  owner_id uuid not null default auth.uid(),
  id uuid not null default gen_random_uuid(),
  project_id uuid not null,
  parent_id uuid,
  name text not null check (char_length(name) between 1 and 200),
  contract text not null default '' check (char_length(contract) <= 16000),
  protection text not null default 'unlocked' check (protection in ('unlocked','protected','locked')),
  validation_state text not null default 'unknown' check (validation_state in ('unknown','passed','failed','pending')),
  source_sha text check (source_sha is null or source_sha ~ '^[0-9a-f]{40}$'),
  archived_at timestamptz,
  revision bigint not null default 1 check (revision > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id,id),
  unique (owner_id,project_id,id),
  foreign key (owner_id,project_id) references public.adm_projects(owner_id,id) on delete cascade,
  foreign key (owner_id,project_id,parent_id) references public.adm_features(owner_id,project_id,id),
  check (parent_id is distinct from id)
);
create table public.adm_notes (
  owner_id uuid not null default auth.uid(),
  id uuid not null default gen_random_uuid(),
  project_id uuid not null,
  category text not null check (category in ('decision','handoff','blocker','finding','recovery','documentation')),
  title text not null check (char_length(title) between 1 and 200),
  body text not null default '' check (char_length(body) <= 24000),
  source_sha text check (source_sha is null or source_sha ~ '^[0-9a-f]{40}$'),
  archived_at timestamptz,
  revision bigint not null default 1 check (revision > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id,id),
  foreign key (owner_id,project_id) references public.adm_projects(owner_id,id) on delete cascade
);
create table public.adm_job_summaries (
  owner_id uuid not null default auth.uid(),
  id uuid not null default gen_random_uuid(),
  project_id uuid not null,
  installation_id uuid not null,
  local_job_id bigint not null check (local_job_id > 0),
  kind text not null check (char_length(kind) between 1 and 80),
  status text not null check (status in ('queued','running','publishing','success','failed','cancelled','skipped','uncertain')),
  source_sha text check (source_sha is null or source_sha ~ '^[0-9a-f]{40}$'),
  summary text not null default '' check (char_length(summary) <= 4000),
  started_at timestamptz,
  finished_at timestamptz,
  archived_at timestamptz,
  revision bigint not null default 1 check (revision > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id,id),
  unique (owner_id,installation_id,local_job_id),
  foreign key (owner_id,project_id) references public.adm_projects(owner_id,id) on delete cascade,
  foreign key (owner_id,installation_id) references public.adm_installations(owner_id,id)
);
create table public.adm_test_results (
  owner_id uuid not null default auth.uid(),
  id uuid not null default gen_random_uuid(),
  project_id uuid not null,
  feature_id uuid,
  installation_id uuid not null,
  name text not null check (char_length(name) between 1 and 200),
  outcome text not null check (outcome in ('passed','failed','skipped','blocked')),
  source_sha text check (source_sha is null or source_sha ~ '^[0-9a-f]{40}$'),
  artifact_sha256 text check (artifact_sha256 is null or artifact_sha256 ~ '^[0-9a-f]{64}$'),
  summary text not null default '' check (char_length(summary) <= 8000),
  tested_at timestamptz not null default now(),
  archived_at timestamptz,
  revision bigint not null default 1 check (revision > 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (owner_id,id),
  foreign key (owner_id,project_id) references public.adm_projects(owner_id,id) on delete cascade,
  foreign key (owner_id,project_id,feature_id) references public.adm_features(owner_id,project_id,id),
  foreign key (owner_id,installation_id) references public.adm_installations(owner_id,id)
);
create schema adm_private;
revoke all on schema adm_private from public,anon,authenticated;
create function adm_private.bump_metadata_revision() returns trigger
language plpgsql set search_path = '' as $$
begin
  if tg_op = 'INSERT' then
    new.revision := 1;
    new.created_at := clock_timestamp();
  else
    if new.owner_id is distinct from old.owner_id or new.id is distinct from old.id then
      raise exception 'ADM record identity is immutable';
    end if;
    new.revision := old.revision + 1;
    new.created_at := old.created_at;
  end if;
  new.updated_at := clock_timestamp();
  return new;
end;
$$;
revoke all on function adm_private.bump_metadata_revision() from public,anon,authenticated;
do $$
declare t text;
begin
  foreach t in array array['adm_projects','adm_installations','adm_sessions','adm_features','adm_notes','adm_job_summaries','adm_test_results'] loop
    execute format('alter table public.%I enable row level security',t);
    execute format('revoke all on table public.%I from public,anon,authenticated',t);
    execute format('grant select,insert,update on table public.%I to authenticated',t);
    execute format('create policy owner_select on public.%I for select to authenticated using (owner_id = (select auth.uid()))',t);
    execute format('create policy owner_insert on public.%I for insert to authenticated with check (owner_id = (select auth.uid()))',t);
    execute format('create policy owner_update on public.%I for update to authenticated using (owner_id = (select auth.uid())) with check (owner_id = (select auth.uid()))',t);
    execute format('create trigger adm_metadata_revision before insert or update on public.%I for each row execute function adm_private.bump_metadata_revision()',t);
    execute format('create index on public.%I (owner_id,updated_at,id)',t);
  end loop;
end $$;
create index on public.adm_sessions(owner_id,project_id);
create index on public.adm_sessions(owner_id,installation_id);
create index on public.adm_features(owner_id,project_id,parent_id);
create index on public.adm_notes(owner_id,project_id);
create index on public.adm_job_summaries(owner_id,project_id);
create index on public.adm_test_results(owner_id,project_id,feature_id);
create index on public.adm_test_results(owner_id,installation_id);
comment on table public.adm_job_summaries is 'Redacted metadata mirror only; never a remote execution queue.';
comment on table public.adm_notes is 'Sanitized development context only; no credentials, customer data, or raw logs.';
