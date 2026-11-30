-- Dedicated ADM database capacity telemetry; aggregate only, not billing or per-owner rows.
create function adm_private.database_capacity()
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare bytes bigint;
begin
 if auth.uid() is null or coalesce((auth.jwt()->>'is_anonymous')::boolean,false) then
  raise exception 'Authenticated ADM user required' using errcode='42501';
 end if;
 select sum(pg_catalog.pg_database_size(datname))::bigint into bytes from pg_catalog.pg_database;
 return jsonb_build_object('database_bytes',bytes,'measured_at',statement_timestamp(),
   'measurement','Aggregate PostgreSQL database size; excludes WAL and provider billing adjustments.');
end $$;
revoke all on function adm_private.database_capacity() from public,anon,authenticated;
grant execute on function adm_private.database_capacity() to authenticated;
create function public.adm_database_capacity()
returns jsonb language sql stable security invoker set search_path='' as $$
 select adm_private.database_capacity()
$$;
revoke all on function public.adm_database_capacity() from public,anon,authenticated;
grant execute on function public.adm_database_capacity() to authenticated;
