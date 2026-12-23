-- Owner decisions from another device. NOT APPLIED: needs the owner's separate approval for this hosted project.
-- The Mac publishes and reads with its ordinary session (aal1). Only a session that passed MFA (aal2) can decide.
create table public.adm_approvals (
  owner_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  id text not null check (id ~ '^[0-9a-f]{32}$'),
  digest text not null check (digest ~ '^[0-9a-f]{64}$'),
  body text not null check (char_length(body) between 1 and 4000),
  choices text[] not null check (cardinality(choices) <= 5 and choices <@ array['once','session','project','window','reject','apply']),
  created_at timestamptz not null default clock_timestamp(),
  expires_at timestamptz not null,
  choice text,
  decided_at timestamptz,
  outcome text check (char_length(outcome) <= 300),
  primary key (owner_id,id)
);
alter table public.adm_approvals enable row level security;
revoke all on table public.adm_approvals from public,anon,authenticated;
grant select on table public.adm_approvals to authenticated;
create policy owner_select on public.adm_approvals for select to authenticated using (owner_id = (select auth.uid()));

create function adm_private.approval_owner() returns uuid
language plpgsql stable set search_path = '' as $$
begin
  if auth.uid() is null or coalesce((auth.jwt()->>'is_anonymous')::boolean,false) then
    raise exception 'Sign in to ADM Cloud' using errcode = '42501';
  end if;
  return auth.uid();
end;
$$;

-- True once a second factor exists. Supabase then requires MFA to add another, so the Mac's session cannot enrol one.
create function public.adm_approval_ready() returns boolean
language sql stable security definer set search_path = '' as $$
  select exists (select 1 from auth.mfa_factors f where f.user_id = adm_private.approval_owner() and f.status = 'verified');
$$;

create function public.adm_approval_publish(p_id text,p_digest text,p_body text,p_choices text[],p_expires timestamptz) returns boolean
language plpgsql security definer set search_path = '' as $$
declare v_owner uuid := adm_private.approval_owner();
begin
  if not public.adm_approval_ready() then
    raise exception 'Add a second factor to this account first' using errcode = '42501';
  end if;
  delete from public.adm_approvals where owner_id = v_owner and created_at < clock_timestamp() - interval '7 days';
  if (select count(*) from public.adm_approvals where owner_id = v_owner and outcome is null) >= 50 then
    raise exception 'Too many open approvals';
  end if;
  -- The first text for a request is the only text. It can never be swapped after the owner has read it.
  insert into public.adm_approvals(owner_id,id,digest,body,choices,expires_at)
    values (v_owner,p_id,p_digest,p_body,p_choices,least(p_expires,clock_timestamp() + interval '24 hours'))
    on conflict (owner_id,id) do nothing;
  return found;
end;
$$;

create function public.adm_approval_decide(p_id text,p_digest text,p_choice text) returns text
language plpgsql security definer set search_path = '' as $$
declare v_owner uuid := adm_private.approval_owner(); v_row public.adm_approvals%rowtype;
begin
  if coalesce(auth.jwt()->>'aal','') <> 'aal2' then
    raise exception 'Confirm your second factor to decide' using errcode = '42501';
  end if;
  select * into v_row from public.adm_approvals where owner_id = v_owner and id = p_id for update;
  if not found or v_row.digest <> p_digest then
    raise exception 'This request changed. Reload it.';
  end if;
  if not exists (select 1 from auth.mfa_factors f where f.user_id = v_owner and f.status = 'verified' and f.created_at < v_row.created_at) then
    raise exception 'The second factor is newer than this request' using errcode = '42501';
  end if;
  if v_row.choice is not null or v_row.outcome is not null then
    raise exception 'This request was already decided';
  end if;
  if v_row.expires_at <= clock_timestamp() then
    raise exception 'This request expired';
  end if;
  if not p_choice = any(v_row.choices) then
    raise exception 'Choose one of the offered decisions';
  end if;
  update public.adm_approvals set choice = p_choice, decided_at = clock_timestamp() where owner_id = v_owner and id = p_id;
  return p_choice;
end;
$$;

-- The Mac records what happened. This closes a request; it can never set or change the owner's choice.
create function public.adm_approval_close(p_id text,p_outcome text) returns boolean
language plpgsql security definer set search_path = '' as $$
begin
  update public.adm_approvals set outcome = p_outcome
    where owner_id = adm_private.approval_owner() and id = p_id and outcome is null;
  return found;
end;
$$;

create function public.adm_approval_decisions() returns table(id text,digest text,choice text)
language sql stable security definer set search_path = '' as $$
  select a.id,a.digest,a.choice from public.adm_approvals a
    where a.owner_id = adm_private.approval_owner() and a.choice is not null and a.outcome is null
      and a.decided_at > clock_timestamp() - interval '1 hour';
$$;

revoke all on function adm_private.approval_owner() from public,anon,authenticated;
do $$
declare f text;
begin
  foreach f in array array['adm_approval_ready()','adm_approval_publish(text,text,text,text[],timestamptz)',
      'adm_approval_decide(text,text,text)','adm_approval_close(text,text)','adm_approval_decisions()'] loop
    execute 'revoke all on function public.' || f || ' from public,anon';
    execute 'grant execute on function public.' || f || ' to authenticated';
  end loop;
end $$;
