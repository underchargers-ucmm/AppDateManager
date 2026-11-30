"""Read-only Supabase organization entitlements and locally entered dashboard usage.

The public Management API exposes organization plan and entitlements, not a full
billing-cycle usage feed. Never treat database size or entitlements as billed usage.
"""
import datetime
import json
import math
import re
import time
import urllib.error
import urllib.request

import adm_cloud as cloud
import adm_keychain as keychain
import adm_store as store

ORG = "haucqmfevjnzzavdczma"
API = "https://api.supabase.com/v1/organizations/" + ORG
KEYCHAIN_PROJECT = "adm-billing"
PLANS = {"free","pro","team","enterprise","platform"}
METRICS = {
    "database_size": ("Database size · ADM project","GB"),
    "storage_size": ("Storage · organization","GB"),
    "egress": ("Egress · organization","GB"),
    "cached_egress": ("Cached egress · organization","GB"),
    "monthly_active_users": ("Monthly active users · organization","users"),
    "edge_invocations": ("Edge invocations · organization","invocations"),
    "realtime_messages": ("Realtime messages · organization","messages"),
    "peak_connections": ("Peak realtime connections · organization","connections"),
    "log_ingest": ("Log ingest · organization","GB"),
}
def key(owner):
    return "cloud_billing:" + owner


def validate_pat(value):
    if not isinstance(value,str) or not re.fullmatch(r"sbp_fc[A-Za-z0-9_-]{20,240}",value):
        raise ValueError("Use a locally generated scoped Supabase PAT (sbp_fc...), not a project key or legacy full-access token")
    return value


def get(path, token):
    if path not in ("","/entitlements"):
        raise ValueError("Unsupported provider read")
    request=urllib.request.Request(API+path,headers={"Authorization":"Bearer "+token,"Accept":"application/json"},method="GET")
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}),cloud.NoRedirect()).open(request,timeout=10) as reply:
            body=reply.read(1048577)
        if len(body)>1048576:
            raise ValueError("Provider response is too large")
        return json.loads(body)
    except urllib.error.HTTPError as exc:
        raise ValueError("Supabase Management API returned HTTP %d. Check scoped organization-settings read access."%exc.code) from None
    except (OSError,urllib.error.URLError,json.JSONDecodeError,UnicodeError):
        raise ValueError("Provider read unavailable. Cached local records remain unchanged.") from None


def finite(value):
    return type(value) in (float,int) and math.isfinite(value) and 0<=value<=10**15


def normalize_provider(org,entitlements):
    if not isinstance(org,dict) or org.get("id")!=ORG or org.get("plan") not in PLANS:
        raise ValueError("Management API returned an unexpected ADM organization or plan")
    if not isinstance(entitlements,dict) or not isinstance(entitlements.get("entitlements"),list):
        raise ValueError("Management API returned an invalid entitlement list")
    rows=[]
    for item in entitlements["entitlements"][:200]:
        if not isinstance(item,dict):
            continue
        feature=item.get("feature")
        config=item.get("config")
        if not isinstance(feature,dict) or not isinstance(config,dict):
            continue
        name=feature.get("key")
        if not isinstance(name,str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,120}",name):
            continue
        result={"key":name,"has_access":item.get("hasAccess") is True,"enabled":config.get("enabled") is True}
        if item.get("type")=="numeric":
            if finite(config.get("value")):
                result["value"]=config["value"]
            if config.get("unlimited") is True:
                result["unlimited"]=True
            unit=config.get("unit")
            if isinstance(unit,str) and re.fullmatch(r"[A-Za-z0-9 %/_.-]{1,40}",unit):
                result["unit"]=unit
        elif item.get("type")=="set" and isinstance(config.get("set"),list):
            result["choices"]=[x for x in config["set"][:50] if isinstance(x,str) and re.fullmatch(r"[A-Za-z0-9 %/_.-]{1,80}",x)]
        rows.append(result)
    return {"organization_id":ORG,"plan":org["plan"],"entitlements":rows,"checked_at":time.time(),"source":"supabase_management_api"}


def connect(token, approved):
    if approved is not True:
        raise ValueError("Locally approve read-only provider access")
    token=validate_pat(token)
    with cloud.serialized():
        with store.database() as db:
            owner=cloud.active(db)
        value=normalize_provider(get("",token),get("/entitlements",token))
        keychain.change(KEYCHAIN_PROJECT,owner,token)
        with store.database() as db:
            saved=store.setting(db,key(owner),{})
            saved.update({"connected":True,"provider":value})
            store.put_setting(db,key(owner),saved)
    return {"connected":True,"plan":value["plan"],"checked_at":value["checked_at"]}


def refresh():
    with cloud.serialized():
        with store.database() as db:
            owner=cloud.active(db)
            saved=store.setting(db,key(owner),{})
            if saved.get("connected") is not True:
                raise ValueError("Connect a scoped provider token locally first")
        token=validate_pat(keychain.get(KEYCHAIN_PROJECT,owner))
        value=normalize_provider(get("",token),get("/entitlements",token))
        with store.database() as db:
            saved["provider"]=value
            store.put_setting(db,key(owner),saved)
    return {"plan":value["plan"],"checked_at":value["checked_at"]}


def disconnect(approved):
    if approved is not True:
        raise ValueError("Approve removal of the locally saved provider token")
    with cloud.serialized(),store.database() as db:
        owner=cloud.active(db)
        keychain.change(KEYCHAIN_PROJECT,owner)
        saved=store.setting(db,key(owner),{})
        saved["connected"]=False
        saved.pop("provider",None)
        store.put_setting(db,key(owner),saved)
    return {"connected":False}


def day(value):
    if not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",value):
        raise ValueError("Use an ISO calendar date")
    return datetime.date.fromisoformat(value)


def snapshot(data):
    if not isinstance(data,dict):
        raise ValueError("Provide a dashboard usage record")
    start,end,observed=(day(data.get(k)) for k in ("period_start","period_end","observed_on"))
    today=datetime.date.today()
    if not start<=observed<=end or observed>today or (end-start).days>370:
        raise ValueError("Use the actual billing period and observation date, not future usage")
    rows=data.get("metrics")
    if not isinstance(rows,list) or not 1<=len(rows)<=len(METRICS):
        raise ValueError("Provide at least one supported provider usage metric")
    normalized=[]
    seen=set()
    for row in rows:
        if not isinstance(row,dict) or row.get("metric") not in METRICS or row["metric"] in seen:
            raise ValueError("Each provider metric must be supported and unique")
        code=row["metric"]
        seen.add(code)
        used,limit=row.get("used"),row.get("limit")
        if not finite(used) or (limit is not None and (not finite(limit) or limit<=0)):
            raise ValueError("Usage must be nonnegative and a known quota must be positive")
        label,unit=METRICS[code]
        percent=round(100*used/limit,2) if limit else None
        normalized.append({"metric":code,"label":label,"unit":unit,"used":used,"limit":limit,
                           "percent":percent,"level":cloud.capacity_level(used,limit) if limit else "unknown"})
    return {"period_start":start.isoformat(),"period_end":end.isoformat(),"observed_on":observed.isoformat(),
            "saved_at":time.time(),"source":"operator_entered_supabase_dashboard","metrics":normalized}


def save_usage(data,approved):
    if approved is not True:
        raise ValueError("Confirm that values are copied from the correct Supabase Usage dashboard")
    record=snapshot(data)
    with cloud.serialized(),store.database() as db:
        owner=cloud.active(db)
        saved=store.setting(db,key(owner),{})
        saved["usage"]=record
        store.put_setting(db,key(owner),saved)
    return {"saved":True}


def status():
    with store.database() as db:
        owner=cloud.active(db)
        saved=store.setting(db,key(owner),{})
    provider=saved.get("provider")
    usage=saved.get("usage")
    if usage:
        usage={**usage,"stale":(datetime.date.today()-day(usage["observed_on"])).days>1 or datetime.date.today()>day(usage["period_end"])}
    return {"connected":saved.get("connected") is True,"provider":provider,"usage":usage,
            "organization_id":ORG,"live_billing_usage_available":False}
