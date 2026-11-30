-- Versioned metadata replication. No executable commands, raw logs or secrets.
create table adm_private.sync_clock (
 owner_id uuid primary key references auth.users(id) on delete cascade,
 seq bigint not null default 0 check (seq >= 0)
);
create table adm_private.sync_receipts (
 owner_id uuid not null references auth.users(id) on delete cascade,
 operation_id uuid not null,
 fingerprint text not null,
 result jsonb not null,
 created_at timestamptz not null default clock_timestamp(),
 primary key(owner_id,operation_id)
);
create index on adm_private.sync_receipts(owner_id,created_at);
alter table adm_private.sync_clock enable row level security;
alter table adm_private.sync_receipts enable row level security;
revoke all on adm_private.sync_clock,adm_private.sync_receipts from public,anon,authenticated;

do $$
declare t text;
begin
 foreach t in array array['adm_projects','adm_installations','adm_sessions','adm_features','adm_notes','adm_job_summaries','adm_test_results'] loop
  execute format('alter table public.%I add column sync_seq bigint not null default 0',t);
  execute format('create index on public.%I(owner_id,sync_seq)',t);
  execute format('revoke insert,update,delete,truncate,references,trigger on public.%I from authenticated,anon,public',t);
 end loop;
end $$;

create function adm_private.next_sync_seq(p_owner uuid) returns bigint
language plpgsql set search_path='' as $$
declare n bigint;
begin
 insert into adm_private.sync_clock(owner_id,seq) values(p_owner,1)
 on conflict(owner_id) do update set seq=adm_private.sync_clock.seq+1
 returning seq into n;
 return n;
end $$;
revoke all on function adm_private.next_sync_seq(uuid) from public,anon,authenticated;

create or replace function adm_private.bump_metadata_revision() returns trigger
language plpgsql security definer set search_path='' as $$
begin
 if tg_op='INSERT' then
  new.revision:=1;
  new.created_at:=clock_timestamp();
 else
  if new.owner_id is distinct from old.owner_id or new.id is distinct from old.id then
   raise exception 'ADM record identity is immutable';
  end if;
  new.revision:=old.revision+1;
  new.created_at:=old.created_at;
 end if;
 new.updated_at:=clock_timestamp();
 new.sync_seq:=adm_private.next_sync_seq(new.owner_id);
 return new;
end $$;
revoke all on function adm_private.bump_metadata_revision() from public,anon,authenticated;

-- Existing records, if any, must participate in the new cursor.
do $$
declare t text;
begin
 foreach t in array array['adm_projects','adm_installations','adm_sessions','adm_features','adm_notes','adm_job_summaries','adm_test_results'] loop
  execute format('update public.%I set sync_seq=0 where sync_seq=0',t);
 end loop;
end $$;

create function adm_private.push_metadata(p_table text,p_id uuid,p_expected bigint,p_operation uuid,p_patch jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
 u uuid:=auth.uid();
 allowed text[];
 k text;
 columns_sql text;
 values_sql text;
 sets_sql text;
 before_row jsonb;
 after_row jsonb;
 receipt adm_private.sync_receipts%rowtype;
 fingerprint text;
 result jsonb;
 cyclic boolean;
begin
 if u is null or coalesce((auth.jwt()->>'is_anonymous')::boolean,false) then
  raise exception 'Authenticated ADM user required' using errcode='42501';
 end if;
 if p_id is null or p_operation is null or p_expected is null or p_expected<0
    or p_patch is null or jsonb_typeof(p_patch)<>'object' or p_patch='{}'::jsonb
    or octet_length(p_patch::text)>100000 then
  raise exception 'Invalid metadata operation';
 end if;
 allowed:=case p_table
 when 'adm_projects' then array['name','repository_slug','branch','head_sha','archived_at']
 when 'adm_installations' then array['label','app_version','platform','last_seen_at','archived_at']
 when 'adm_sessions' then array['project_id','installation_id','agent_label','status','source_sha','summary','next_steps','blockers','archived_at']
 when 'adm_features' then array['project_id','parent_id','name','contract','protection','validation_state','source_sha','archived_at']
 when 'adm_notes' then array['project_id','category','title','body','source_sha','archived_at']
 when 'adm_job_summaries' then array['project_id','installation_id','local_job_id','kind','status','source_sha','summary','started_at','finished_at','archived_at']
 when 'adm_test_results' then array['project_id','feature_id','installation_id','name','outcome','source_sha','artifact_sha256','summary','tested_at','archived_at']
 else null end;
 if allowed is null then raise exception 'Unsupported metadata table'; end if;
 for k in select jsonb_object_keys(p_patch) loop
  if not(k=any(allowed)) then raise exception 'Unsupported metadata field: %',k; end if;
  if p_expected>0 and k in ('project_id','installation_id','local_job_id') then
   raise exception 'Metadata relationship is immutable after creation';
  end if;
 end loop;
 -- Serialize one owner's writes and receipts. Cursor order follows commit order.
 insert into adm_private.sync_clock(owner_id) values(u) on conflict do nothing;
 perform 1 from adm_private.sync_clock where owner_id=u for update;
 fingerprint:=encode(sha256(convert_to(jsonb_build_array(p_table,p_id,p_expected,p_patch)::text,'UTF8')),'hex');
 select * into receipt from adm_private.sync_receipts where owner_id=u and operation_id=p_operation;
 if found then
  if receipt.fingerprint<>fingerprint then raise exception 'Operation ID already used with different input'; end if;
  return receipt.result;
 end if;
 execute format('select to_jsonb(t) from public.%I t where owner_id=$1 and id=$2',p_table)
 into before_row using u,p_id;
 if (p_expected=0 and before_row is not null) or
    (p_expected>0 and (before_row is null or (before_row->>'revision')::bigint<>p_expected)) then
  return jsonb_build_object('status','conflict','current',before_row);
 end if;
 if p_table='adm_features' and p_patch ? 'parent_id' and p_patch->>'parent_id' is not null then
  with recursive ancestors(id,parent_id) as (
   select f.id,f.parent_id from public.adm_features f where f.owner_id=u and f.id=(p_patch->>'parent_id')::uuid
   union
   select f.id,f.parent_id from public.adm_features f join ancestors a on f.id=a.parent_id where f.owner_id=u
  ) select exists(select 1 from ancestors where id=p_id) into cyclic;
  if cyclic then raise exception 'Feature hierarchy cycle'; end if;
 end if;
 select string_agg(format('%I',key),',' order by key),
        string_agg(format('x.%I',key),',' order by key),
        string_agg(format('%I=x.%I',key,key),',' order by key)
 into columns_sql,values_sql,sets_sql from jsonb_object_keys(p_patch) as keys(key);
 if p_expected=0 then
  execute format('insert into public.%I as t(owner_id,id,%s) select $1,$2,%s from jsonb_populate_record(null::public.%I,$3) x returning to_jsonb(t)',p_table,columns_sql,values_sql,p_table)
  into after_row using u,p_id,p_patch;
 else
  execute format('update public.%I t set %s from jsonb_populate_record(null::public.%I,$3) x where t.owner_id=$1 and t.id=$2 returning to_jsonb(t)',p_table,sets_sql,p_table)
  into after_row using u,p_id,p_patch;
 end if;
 result:=jsonb_build_object('status','applied','id',p_id,'revision',after_row->'revision','sync_seq',after_row->'sync_seq');
 insert into adm_private.sync_receipts(owner_id,operation_id,fingerprint,result) values(u,p_operation,fingerprint,result);
 return result;
end $$;
revoke all on function adm_private.push_metadata(text,uuid,bigint,uuid,jsonb) from public,anon,authenticated;
grant usage on schema adm_private to authenticated;
grant execute on function adm_private.push_metadata(text,uuid,bigint,uuid,jsonb) to authenticated;

create function public.adm_sync_push(p_table text,p_id uuid,p_expected bigint,p_operation uuid,p_patch jsonb)
returns jsonb language sql security invoker set search_path='' as $$
 select adm_private.push_metadata(p_table,p_id,p_expected,p_operation,p_patch)
$$;
revoke all on function public.adm_sync_push(text,uuid,bigint,uuid,jsonb) from public,anon,authenticated;
grant execute on function public.adm_sync_push(text,uuid,bigint,uuid,jsonb) to authenticated;

create function public.adm_sync_pull(p_after bigint default 0,p_limit integer default 50)
returns jsonb language plpgsql stable security invoker set search_path='' as $$
declare
 u uuid:=auth.uid();
 t text;
 batch jsonb;
 combined jsonb:='[]'::jsonb;
 items jsonb;
 n bigint;
begin
 if u is null or coalesce((auth.jwt()->>'is_anonymous')::boolean,false) then raise exception 'Authenticated ADM user required' using errcode='42501'; end if;
 if p_after is null or p_after<0 or p_limit is null or p_limit not between 1 and 100 then raise exception 'Invalid sync cursor or limit'; end if;
 foreach t in array array['adm_projects','adm_installations','adm_sessions','adm_features','adm_notes','adm_job_summaries','adm_test_results'] loop
  execute format('select coalesce(jsonb_agg(jsonb_build_object(''table'',%L,''row'',to_jsonb(r)) order by r.sync_seq),''[]''::jsonb) from (select * from public.%I where owner_id=$1 and sync_seq>$2 order by sync_seq limit $3) r',t,t)
   into batch using u,p_after,p_limit;
  combined:=combined||batch;
 end loop;
 select coalesce(jsonb_agg(value order by (value->'row'->>'sync_seq')::bigint),'[]'::jsonb),coalesce(max((value->'row'->>'sync_seq')::bigint),p_after)
 into items,n from (select value from jsonb_array_elements(combined) order by (value->'row'->>'sync_seq')::bigint limit p_limit) q;
 return jsonb_build_object('items',items,'next_cursor',n,'has_more',jsonb_array_length(combined)>p_limit);
end $$;
revoke all on function public.adm_sync_pull(bigint,integer) from public,anon,authenticated;
grant execute on function public.adm_sync_pull(bigint,integer) to authenticated;
-- Anonymous Auth sessions must not read metadata directly either.
do $$
declare t text;
begin
 foreach t in array array['adm_projects','adm_installations','adm_sessions','adm_features','adm_notes','adm_job_summaries','adm_test_results'] loop
  execute format('create policy adm_nonanonymous on public.%I as restrictive for select to authenticated using (not coalesce(((select auth.jwt())->>''is_anonymous'')::boolean,false))',t);
 end loop;
end $$;
comment on function public.adm_sync_push(text,uuid,bigint,uuid,jsonb) is 'CAS metadata update, idempotent applied-operation receipt, no local command execution.';
comment on function public.adm_sync_pull(bigint,integer) is 'Owner-scoped latest-state feed. Advance cursor only after atomic local persistence; archived rows are tombstones.';
