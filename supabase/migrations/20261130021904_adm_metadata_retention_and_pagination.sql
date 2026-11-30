-- Owner-scoped logical usage estimates and explicit bounded maintenance.
-- Never automatically delete project metadata, protected features, notes, or tests.
create function adm_private.metadata_usage()
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare u uuid:=auth.uid(); t text; b bigint; n bigint; total bigint:=0; details jsonb:='{}'::jsonb;
begin
 if u is null or coalesce((auth.jwt()->>'is_anonymous')::boolean,false) then
  raise exception 'Authenticated ADM user required' using errcode='42501';
 end if;
 foreach t in array array['adm_projects','adm_installations','adm_sessions','adm_features','adm_notes','adm_job_summaries','adm_test_results'] loop
  execute format('select count(*),coalesce(sum(pg_column_size(r)),0) from public.%I r where owner_id=$1',t) into n,b using u;
  details:=details||jsonb_build_object(t,jsonb_build_object('rows',n,'estimated_bytes',b));
  total:=total+b;
 end loop;
 foreach t in array array['sync_receipts','resource_leases','sync_clock'] loop
  execute format('select count(*),coalesce(sum(pg_column_size(r)),0) from adm_private.%I r where owner_id=$1',t) into n,b using u;
  details:=details||jsonb_build_object(t,jsonb_build_object('rows',n,'estimated_bytes',b));
  total:=total+b;
 end loop;
 return jsonb_build_object('estimated_owner_bytes',total,'tables',details,
  'measurement','Estimated row bytes; excludes indexes, shared overhead, and database bloat. Not provider quota usage.');
end $$;
revoke all on function adm_private.metadata_usage() from public,anon,authenticated;
grant execute on function adm_private.metadata_usage() to authenticated;
create function public.adm_metadata_usage()
returns jsonb language sql stable security invoker set search_path='' as $$
 select adm_private.metadata_usage()
$$;
revoke all on function public.adm_metadata_usage() from public,anon,authenticated;
grant execute on function public.adm_metadata_usage() to authenticated;

create function adm_private.maintain_metadata(p_receipt_days integer,p_archive_days integer,p_limit integer,p_apply boolean)
returns jsonb language plpgsql security definer set search_path='' as $$
declare u uuid:=auth.uid(); receipt_n integer; archive_n integer; n timestamptz:=clock_timestamp();
begin
 if u is null or coalesce((auth.jwt()->>'is_anonymous')::boolean,false) then
  raise exception 'Authenticated ADM user required' using errcode='42501';
 end if;
 if p_receipt_days is null or p_receipt_days not between 90 and 3650
    or p_archive_days is null or p_archive_days not between 30 and 3650
    or p_limit is null or p_limit not between 1 and 500 or p_apply is null then
  raise exception 'Invalid retention limits';
 end if;
 if p_apply then
  insert into adm_private.sync_clock(owner_id) values(u) on conflict do nothing;
  perform 1 from adm_private.sync_clock where owner_id=u for update;
  with candidates as (
   select operation_id from adm_private.sync_receipts
   where owner_id=u and created_at<n-make_interval(days=>p_receipt_days)
   order by created_at,operation_id limit p_limit
  ) delete from adm_private.sync_receipts r using candidates c where r.owner_id=u and r.operation_id=c.operation_id;
  get diagnostics receipt_n=row_count;
  with candidates as (
   select id from public.adm_job_summaries
   where owner_id=u and archived_at is null and finished_at<n-make_interval(days=>p_archive_days)
    and status in ('success','failed','cancelled','skipped')
   order by finished_at,id limit p_limit
  ) update public.adm_job_summaries j set archived_at=n
   from candidates c where j.owner_id=u and j.id=c.id;
  get diagnostics archive_n=row_count;
 else
  select count(*) into receipt_n from (select 1 from adm_private.sync_receipts where owner_id=u and created_at<n-make_interval(days=>p_receipt_days) limit p_limit) q;
  select count(*) into archive_n from (select 1 from public.adm_job_summaries where owner_id=u and archived_at is null and finished_at<n-make_interval(days=>p_archive_days) and status in ('success','failed','cancelled','skipped') limit p_limit) q;
 end if;
 return jsonb_build_object('applied',p_apply,'expired_receipts',receipt_n,'archived_job_summaries',archive_n,
  'receipt_retention_days',p_receipt_days,'archive_after_days',p_archive_days,'batch_limit',p_limit,
  'archive_preserves_content',true,'may_have_more',receipt_n=p_limit or archive_n=p_limit);
end $$;
revoke all on function adm_private.maintain_metadata(integer,integer,integer,boolean) from public,anon,authenticated;
grant execute on function adm_private.maintain_metadata(integer,integer,integer,boolean) to authenticated;
create function public.adm_metadata_maintenance(p_receipt_days integer default 90,p_archive_days integer default 180,p_limit integer default 100,p_apply boolean default false)
returns jsonb language sql security invoker set search_path='' as $$
 select adm_private.maintain_metadata(p_receipt_days,p_archive_days,p_limit,p_apply)
$$;
revoke all on function public.adm_metadata_maintenance(integer,integer,integer,boolean) from public,anon,authenticated;
grant execute on function public.adm_metadata_maintenance(integer,integer,integer,boolean) to authenticated;

-- Fetch one extra row per table to detect a single-table backlog correctly.
create or replace function public.adm_sync_pull(p_after bigint default 0,p_limit integer default 50)
returns jsonb language plpgsql stable security invoker set search_path='' as $$
declare u uuid:=auth.uid(); t text; batch jsonb; combined jsonb:='[]'::jsonb; items jsonb; n bigint;
begin
 if u is null or coalesce((auth.jwt()->>'is_anonymous')::boolean,false) then raise exception 'Authenticated ADM user required' using errcode='42501'; end if;
 if p_after is null or p_after<0 or p_limit is null or p_limit not between 1 and 100 then raise exception 'Invalid sync cursor or limit'; end if;
 foreach t in array array['adm_projects','adm_installations','adm_sessions','adm_features','adm_notes','adm_job_summaries','adm_test_results'] loop
  execute format('select coalesce(jsonb_agg(jsonb_build_object(''table'',%L,''row'',to_jsonb(r)) order by r.sync_seq),''[]''::jsonb) from (select * from public.%I where owner_id=$1 and sync_seq>$2 order by sync_seq limit $3) r',t,t)
   into batch using u,p_after,p_limit+1;
  combined:=combined||batch;
 end loop;
 select coalesce(jsonb_agg(value order by (value->'row'->>'sync_seq')::bigint),'[]'::jsonb),coalesce(max((value->'row'->>'sync_seq')::bigint),p_after)
 into items,n from (select value from jsonb_array_elements(combined) order by (value->'row'->>'sync_seq')::bigint limit p_limit) q;
 return jsonb_build_object('items',items,'next_cursor',n,'has_more',jsonb_array_length(combined)>p_limit);
end $$;
revoke all on function public.adm_sync_pull(bigint,integer) from public,anon,authenticated;
grant execute on function public.adm_sync_pull(bigint,integer) to authenticated;
