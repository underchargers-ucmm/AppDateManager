-- Cloud coordination is advisory; it does not authorize or execute local jobs.
create table adm_private.resource_leases (
 owner_id uuid not null references auth.users(id) on delete cascade,
 project_id uuid not null,
 resource_key text not null check (resource_key ~ '^[a-z][a-z0-9_.:/-]{0,159}$'),
 session_id uuid not null,
 lease_id uuid not null,
 fence bigint not null check(fence>0),
 expires_at timestamptz not null,
 primary key(owner_id,project_id,resource_key),
 foreign key(owner_id,project_id) references public.adm_projects(owner_id,id) on delete cascade,
 foreign key(owner_id,session_id) references public.adm_sessions(owner_id,id)
);
create index on adm_private.resource_leases(owner_id,session_id);
alter table adm_private.resource_leases enable row level security;
revoke all on adm_private.resource_leases from public,anon,authenticated;

create function adm_private.coordinate_lease(p_action text,p_project uuid,p_resource text,p_session uuid,p_lease uuid,p_fence bigint,p_ttl integer)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
 u uuid:=auth.uid();
 l adm_private.resource_leases%rowtype;
 n timestamptz;
begin
 if u is null or coalesce((auth.jwt()->>'is_anonymous')::boolean,false) then
  raise exception 'Authenticated ADM user required' using errcode='42501';
 end if;
 if p_action is null or p_action not in ('acquire','renew','release','inspect')
    or p_project is null or p_resource is null or p_resource !~ '^[a-z][a-z0-9_.:/-]{0,159}$' then
  raise exception 'Invalid lease request';
 end if;
 if not exists(select 1 from public.adm_projects where owner_id=u and id=p_project and archived_at is null) then
  raise exception 'Project unavailable' using errcode='42501';
 end if;
 -- Use the same per-owner serialization as metadata writes.
 insert into adm_private.sync_clock(owner_id) values(u) on conflict do nothing;
 perform 1 from adm_private.sync_clock where owner_id=u for update;
 n:=clock_timestamp();
 select * into l from adm_private.resource_leases where owner_id=u and project_id=p_project and resource_key=p_resource;
 if p_action='inspect' then
  if l.fence is null or l.expires_at<=n then return jsonb_build_object('status','available'); end if;
  return jsonb_build_object('status','held','session_id',l.session_id,'fence',l.fence,'expires_at',l.expires_at);
 end if;
 if p_session is null or p_lease is null or not exists (
  select 1 from public.adm_sessions s where s.owner_id=u and s.id=p_session and s.project_id=p_project
   and (p_action='release' or (s.status='active' and s.archived_at is null))
 ) then raise exception 'Session unavailable' using errcode='42501'; end if;
 if p_action in ('acquire','renew') and (p_ttl is null or p_ttl not between 15 and 300) then
  raise exception 'Lease TTL must be 15 to 300 seconds';
 end if;
 if p_action='acquire' then
  if l.fence is not null and l.expires_at>n then
   if l.session_id=p_session and l.lease_id=p_lease then
    return jsonb_build_object('status','acquired','lease_id',l.lease_id,'fence',l.fence,'expires_at',l.expires_at);
   end if;
   return jsonb_build_object('status','busy','session_id',l.session_id,'fence',l.fence,'expires_at',l.expires_at);
  end if;
  if l.fence is not null and l.lease_id=p_lease then
   return jsonb_build_object('status','expired','fence',l.fence);
  end if;
  insert into adm_private.resource_leases(owner_id,project_id,resource_key,session_id,lease_id,fence,expires_at)
  values(u,p_project,p_resource,p_session,p_lease,1,n+make_interval(secs=>p_ttl))
  on conflict(owner_id,project_id,resource_key) do update set session_id=excluded.session_id,
   lease_id=excluded.lease_id,fence=adm_private.resource_leases.fence+1,expires_at=excluded.expires_at
  returning * into l;
  return jsonb_build_object('status','acquired','lease_id',l.lease_id,'fence',l.fence,'expires_at',l.expires_at);
 end if;
 if l.fence is null or p_fence is null or l.session_id<>p_session or l.lease_id<>p_lease or l.fence<>p_fence then
  return jsonb_build_object('status','lost');
 end if;
 if p_action='release' then
  update adm_private.resource_leases set expires_at=least(expires_at,n)
   where owner_id=u and project_id=p_project and resource_key=p_resource;
  return jsonb_build_object('status','released','fence',l.fence);
 end if;
 if l.expires_at<=n then return jsonb_build_object('status','expired','fence',l.fence); end if;
 update adm_private.resource_leases set expires_at=n+make_interval(secs=>p_ttl)
  where owner_id=u and project_id=p_project and resource_key=p_resource returning * into l;
 return jsonb_build_object('status','renewed','lease_id',l.lease_id,'fence',l.fence,'expires_at',l.expires_at);
end $$;
revoke all on function adm_private.coordinate_lease(text,uuid,text,uuid,uuid,bigint,integer) from public,anon,authenticated;
grant execute on function adm_private.coordinate_lease(text,uuid,text,uuid,uuid,bigint,integer) to authenticated;

create function public.adm_resource_lease(p_action text,p_project uuid,p_resource text,p_session uuid default null,p_lease uuid default null,p_fence bigint default null,p_ttl integer default 60)
returns jsonb language sql security invoker set search_path='' as $$
 select adm_private.coordinate_lease(p_action,p_project,p_resource,p_session,p_lease,p_fence,p_ttl)
$$;
revoke all on function public.adm_resource_lease(text,uuid,text,uuid,uuid,bigint,integer) from public,anon,authenticated;
grant execute on function public.adm_resource_lease(text,uuid,text,uuid,uuid,bigint,integer) to authenticated;
comment on function public.adm_resource_lease(text,uuid,text,uuid,uuid,bigint,integer) is 'Cooperative cloud coordination only; local worker locks and approvals remain authoritative. Fence increases on each new acquisition.';
