"""Optional ADM cloud metadata client. Local execution is never driven by cloud state."""
import contextlib
import datetime
import fcntl
import json
import re
import time
import urllib.error
import urllib.request
import uuid

import adm_store as store
import adm_keychain as keychain
from adm_files import PRIVATE_TEXT
from adm_regression import snapshot as regression_snapshot

URL = "https://noxnlmaiozclakrvfjyg.supabase.co"
PUBLISHABLE = "sb_publishable_6_a7v69KD9zeW78fCvbvMQ_CoLSeBtN"
KEYCHAIN_PROJECT = "adm-cloud"
KEYCHAIN_NAME = "session"
TABLES = {"adm_projects", "adm_installations", "adm_features", "adm_notes", "adm_sessions",
          "adm_job_summaries", "adm_test_results"}
MAX_PENDING = 1000
MAX_MIRROR = 20000


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(path, payload, token=None):
    # Only fixed internal endpoint paths, no redirects or user-controlled destination.
    if not re.fullmatch(r"/(?:auth/v1/(?:signup|token\?grant_type=(?:password|refresh_token)|logout\?scope=local)|rest/v1/rpc/adm_[a-z_]+)", path):
        raise ValueError("Unsupported cloud endpoint")
    headers = {"apikey": PUBLISHABLE, "Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(URL + path, json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=8) as reply:
            data = reply.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise ValueError("Cloud response exceeds the safe limit")
        return json.loads(data) if data else {}
    except urllib.error.HTTPError as exc:
        raise ValueError("ADM Cloud request rejected (HTTP %d); check sign-in, permissions or conflict status" % exc.code) from None
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        raise ValueError("ADM Cloud unavailable; local work and queued metadata are preserved") from None


@contextlib.contextmanager
def serialized():
    store.ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (store.ROOT / "cloud-sync.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another ADM cloud operation is running") from None
        yield


def owner_id(value):
    return str(uuid.UUID(value))


def active(db):
    value = store.setting(db, "cloud_owner", None)
    if not value:
        raise ValueError("Sign in to ADM Cloud locally first")
    return owner_id(value)


def state_key(owner):
    return "cloud_state:" + owner


def state(db, owner):
    return store.setting(db, state_key(owner), {"enabled": [], "cursor": 0, "mirror": {}, "outbox": [], "last_sync": None})


def persist(db, owner, data):
    store.put_setting(db, state_key(owner), data)


def store_session(reply, expected=None):
    user = reply.get("user") or {}
    try:
        owner = owner_id(user["id"])
        access = reply["access_token"]
        refresh = reply["refresh_token"]
        expires = int(reply.get("expires_at") or (time.time() + int(reply["expires_in"])))
        if not isinstance(access, str) or not isinstance(refresh, str) or not access or not refresh or user.get("is_anonymous") is True:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise ValueError("ADM Cloud did not return a valid signed-in session") from None
    if expected is not None and owner != expected:
        raise ValueError("Cloud account changed during refresh")
    value = {"owner": owner, "access": access, "refresh": refresh, "expires": expires}
    keychain.change(KEYCHAIN_PROJECT, KEYCHAIN_NAME, json.dumps(value))
    with store.database() as db:
        store.put_setting(db, "cloud_owner", owner)
    return value


def token(owner):
    try:
        value = json.loads(keychain.get(KEYCHAIN_PROJECT, KEYCHAIN_NAME))
    except (ValueError, KeyError, TypeError):
        raise ValueError("Unlock Keychain or sign in to ADM Cloud again") from None
    if value.get("owner") != owner:
        raise ValueError("Cloud session account mismatch; sign in locally")
    if value.get("expires", 0) < time.time() + 60:
        value = store_session(request("/auth/v1/token?grant_type=refresh_token",
                                      {"refresh_token": value["refresh"]}), expected=owner)
    return value["access"]


def account(action, email=None, password=None):
    with serialized():
        if action == "signout":
            # Revoke only the current session when online; always remove local credentials.
            revoked = False
            with store.database() as db:
                owner = store.setting(db, "cloud_owner", None)
            if owner:
                try:
                    request("/auth/v1/logout?scope=local", {}, token(owner))
                    revoked = True
                except ValueError:
                    pass
            keychain.change(KEYCHAIN_PROJECT, KEYCHAIN_NAME)
            with store.database() as db:
                store.put_setting(db, "cloud_owner", None)
            return {"signed_in": False, "server_revoked": revoked}
        if action not in {"signin", "signup"} or not isinstance(email, str) or len(email) > 320 or "@" not in email or not isinstance(password, str) or not 8 <= len(password) <= 1024:
            raise ValueError("Enter your ADM account email and password (at least eight characters)")
        with store.database() as db:
            if store.setting(db, "cloud_owner", None):
                raise ValueError("Sign out of the current ADM account before switching")
        path = "/auth/v1/signup" if action == "signup" else "/auth/v1/token?grant_type=password"
        reply = request(path, {"email": email.strip(), "password": password})
        if action == "signup" and not reply.get("access_token"):
            return {"signed_in": False, "confirmation_required": True}
        value = store_session(reply)
        return {"signed_in": True, "owner": value["owner"]}


def project_identity(project):
    # GitHub repository and branch identity is stable across installations.
    match = re.fullmatch(r"https://github\.com/([\w.-]+/[\w.-]+?)(?:\.git)?", project["repo"])
    slug = match.group(1) if match else None
    stable = ("github:" + slug.lower() + ":" + project["branch"]) if slug else ("local:" + project["id"])
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "adm:" + stable)), slug


def installation(db):
    value = store.setting(db, "cloud_installation", None)
    if not value:
        value = str(uuid.uuid4())
        store.put_setting(db, "cloud_installation", value)
    return owner_id(value)


def checked_text(value, limit, label):
    if not isinstance(value, str) or len(value) > limit or "\0" in value or PRIVATE_TEXT.search(value):
        raise ValueError("Review sanitized " + label + " before cloud synchronization")
    return value


def require_enabled(db, owner, project):
    local = store.project_row(db, project)
    data = state(db, owner)
    if project not in data["enabled"]:
        raise ValueError("Enable cloud metadata for this project locally")
    return local, data


def set_enabled(project, enabled, approved):
    if approved is not True or type(enabled) is not bool:
        raise ValueError("Review and approve the project cloud preference locally")
    with serialized(), store.database() as db:
        owner = active(db)
        store.project_row(db, project)
        data = state(db, owner)
        if enabled and project not in data["enabled"]:
            data["enabled"].append(project)
        elif not enabled and project in data["enabled"]:
            data["enabled"].remove(project)
        persist(db, owner, data)
        return {"enabled": enabled}


def ref(table, ident):
    return table + ":" + ident


def enqueue(data, project, table, ident, patch):
    ident = owner_id(ident)
    key = ref(table, ident)
    remote = data["mirror"].get(key)
    if remote and all(remote.get(k) == v for k, v in patch.items()):
        return None
    # Never replace an in-flight operation UUID/payload. Wait for acknowledgement or
    # explicit conflict discard before enqueuing another edit to this same record.
    for queued in data["outbox"]:
        if queued["table"] == table and queued["id"] == ident:
            if queued["patch"] == patch:
                return queued["operation"]
            raise ValueError("This record already has a pending edit; synchronize or resolve it first")
    if len(data["outbox"]) >= MAX_PENDING:
        raise ValueError("Cloud outbox is full; synchronize before adding more metadata")
    operation = str(uuid.uuid4())
    data["outbox"].append({"project": project, "table": table, "id": ident,
                           "expected": int(remote["revision"]) if remote else 0,
                           "operation": operation, "patch": patch, "state": "pending"})
    return operation


def queue_project(project, approved):
    if approved is not True:
        raise ValueError("Review and approve the sanitized metadata snapshot")
    with serialized(), store.database() as db:
        owner = active(db)
        local, data = require_enabled(db, owner, project)
        pid, slug = project_identity(local)
        iid = installation(db)
        count = 0
        patch = {"name": checked_text(local["name"], 200, "project name"), "repository_slug": slug,
                 "branch": checked_text(local["branch"], 200, "branch")}
        if local.get("remote_sha"):
            patch["head_sha"] = local["remote_sha"]
        count += enqueue(data, project, "adm_projects", pid, patch) is not None
        count += enqueue(data, project, "adm_installations", iid,
                         {"label": "ADM installation", "platform": "macos", "app_version": "0.4.1"}) is not None
        registry = regression_snapshot(db, project)
        records = registry["features"]
        emitted = set()
        while len(emitted) < len(records):
            ready = [f for f in records if f["id"] not in emitted and (not f["parent_id"] or f["parent_id"] in emitted)]
            if not ready:
                raise ValueError("Resolve the feature hierarchy locally before syncing")
            for f in ready:
                ident = owner_id(f["id"])
                patch = {"project_id": pid, "parent_id": owner_id(f["parent_id"]) if f["parent_id"] else None,
                         "name": checked_text(f["name"], 200, "feature name"),
                         "contract": checked_text(f["contract"], 16000, "feature contract"),
                         "protection": f["protection"]}
                # Immutable foreign key is supplied for creation only.
                if ref("adm_features", ident) in data["mirror"]:
                    del patch["project_id"]
                count += enqueue(data, project, "adm_features", ident, patch) is not None
                emitted.add(f["id"])
        persist(db, owner, data)
        return {"queued": count, "pending": len(data["outbox"])}


def queue_note(project, title, body, category, approved):
    if approved is not True or category not in {"decision", "handoff", "blocker", "finding", "recovery", "documentation"}:
        raise ValueError("Approve a supported sanitized note")
    with serialized(), store.database() as db:
        owner = active(db)
        local, data = require_enabled(db, owner, project)
        pid, _ = project_identity(local)
        if ref("adm_projects", pid) not in data["mirror"] and not any(x["table"] == "adm_projects" and x["id"] == pid for x in data["outbox"]):
            raise ValueError("Queue the project snapshot before adding cloud notes")
        ident = str(uuid.uuid4())
        op = enqueue(data, project, "adm_notes", ident,
                     {"project_id": pid, "category": category, "title": checked_text(title, 200, "note title"),
                      "body": checked_text(body, 24000, "note body")})
        persist(db, owner, data)
        return {"id": ident, "operation": op}


def iso_timestamp(value):
    return datetime.datetime.fromtimestamp(value, datetime.timezone.utc).isoformat() if value is not None else None


def known_record(data, table, ident):
    return data["mirror"].get(ref(table, ident))


def queue_job_history(project, approved):
    if approved is not True:
        raise ValueError("Approve the redacted job and test-result metadata export")
    with serialized(), store.database() as db:
        owner = active(db)
        local, data = require_enabled(db, owner, project)
        pid, _ = project_identity(local)
        iid = installation(db)
        if not known_record(data, "adm_projects", pid) or not known_record(data, "adm_installations", iid):
            raise ValueError("Synchronize the project and installation first")
        count = 0
        for row in db.execute("SELECT id,kind,state,sha,started,finished FROM jobs WHERE project=? ORDER BY id DESC LIMIT 30", (project,)):
            status_value = row["state"]
            if status_value not in {"queued","running","publishing","success","failed","cancelled","skipped","uncertain"}:
                continue
            ident = str(uuid.uuid5(uuid.UUID(iid), "job:" + str(row["id"])))
            patch = {"kind": row["kind"], "status": status_value, "source_sha": row["sha"],
                     "started_at": iso_timestamp(row["started"]), "finished_at": iso_timestamp(row["finished"])}
            if not known_record(data, "adm_job_summaries", ident):
                patch.update(project_id=pid, installation_id=iid, local_job_id=row["id"])
            count += enqueue(data, project, "adm_job_summaries", ident, patch) is not None
            if row["kind"] == "tests" and row["finished"] is not None and status_value in {"success","failed","skipped","cancelled"}:
                tid = str(uuid.uuid5(uuid.UUID(iid), "test-job:" + str(row["id"])))
                outcome = {"success":"passed","failed":"failed","skipped":"skipped","cancelled":"blocked"}[status_value]
                test_patch = {"name": "Local configured validation pipeline", "outcome": outcome,
                              "source_sha": row["sha"], "tested_at": iso_timestamp(row["finished"]),
                              "summary": "Recorded local test job outcome, not physical-device acceptance."}
                if not known_record(data, "adm_test_results", tid):
                    test_patch.update(project_id=pid, installation_id=iid)
                count += enqueue(data, project, "adm_test_results", tid, test_patch) is not None
        persist(db, owner, data)
        return {"queued": count, "pending": len(data["outbox"])}


def queue_session(project, label, status_value, summary, next_steps, blockers, session_id, approved):
    if approved is not True or status_value not in {"active","paused","completed","blocked"}:
        raise ValueError("Approve a supported development session state")
    with serialized(), store.database() as db:
        owner = active(db)
        local, data = require_enabled(db, owner, project)
        pid, _ = project_identity(local)
        iid = installation(db)
        if not known_record(data, "adm_projects", pid) or not known_record(data, "adm_installations", iid):
            raise ValueError("Synchronize project and installation metadata first")
        ident = owner_id(session_id) if session_id else str(uuid.uuid4())
        old = known_record(data, "adm_sessions", ident)
        if session_id and (not old or old.get("project_id") != pid or old.get("installation_id") != iid):
            raise ValueError("Use a synchronized session from this project and installation")
        patch = {"agent_label": checked_text(label,160,"agent label"), "status": status_value,
                 "summary": checked_text(summary,16000,"session summary"),
                 "next_steps": checked_text(next_steps,16000,"next steps"),
                 "blockers": checked_text(blockers,8000,"blockers")}
        if local.get("remote_sha"):
            patch["source_sha"] = local["remote_sha"]
        if not old:
            patch.update(project_id=pid, installation_id=iid)
        op = enqueue(data, project, "adm_sessions", ident, patch)
        persist(db, owner, data)
        return {"session_id": ident, "operation": op}


def usage(project):
    with serialized():
        with store.database() as db:
            owner = active(db)
            require_enabled(db, owner, project)
        return request("/rest/v1/rpc/adm_metadata_usage", {}, token(owner))


def maintenance(project, receipt_days, archive_days, apply, approved):
    if type(apply) is not bool or (apply and approved is not True):
        raise ValueError("Explicitly approve applying retention locally")
    with serialized():
        with store.database() as db:
            owner = active(db)
            require_enabled(db, owner, project)
        return request("/rest/v1/rpc/adm_metadata_maintenance",
                       {"p_receipt_days":receipt_days,"p_archive_days":archive_days,"p_limit":100,"p_apply":apply},token(owner))


def lease(project, action, resource, session_id, lease_id, fence, ttl, approved):
    if action not in {"inspect","acquire","renew","release"} or (action != "inspect" and approved is not True):
        raise ValueError("Approve a supported cooperative lease operation")
    if not isinstance(resource,str) or not re.fullmatch(r"[a-z][a-z0-9_.:/-]{0,159}",resource):
        raise ValueError("Use a canonical project-scoped resource name")
    with serialized():
        with store.database() as db:
            owner = active(db)
            local, data = require_enabled(db, owner, project)
            pid, _ = project_identity(local)
            if action != "inspect":
                row = known_record(data,"adm_sessions",owner_id(session_id))
                if not row or row.get("project_id") != pid or row.get("installation_id") != installation(db):
                    raise ValueError("Use a synchronized session belonging to this installation and project")
        return request("/rest/v1/rpc/adm_resource_lease",
                       {"p_action":action,"p_project":pid,"p_resource":resource,"p_session":session_id,
                        "p_lease":lease_id,"p_fence":fence,"p_ttl":ttl},token(owner))


def pull(owner, access):
    with store.database() as db:
        data = state(db, owner)
    result = request("/rest/v1/rpc/adm_sync_pull", {"p_after": data["cursor"], "p_limit": 50}, access)
    items = result.get("items")
    cursor = result.get("next_cursor")
    if not isinstance(items, list) or len(items) > 50 or type(cursor) is not int or cursor < data["cursor"] or (items and cursor <= data["cursor"]):
        raise ValueError("Cloud returned an invalid synchronization cursor")
    # Persist rows and cursor in one SQLite transaction. Never apply to local configs.
    with store.database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = state(db, owner)
        if current["cursor"] != data["cursor"]:
            raise ValueError("Cloud cursor changed concurrently")
        for item in items:
            table, row = item["table"], item["row"]
            if table not in TABLES or row["owner_id"] != owner:
                raise ValueError("Cloud response outside authorized account")
            key = ref(table, owner_id(row["id"]))
            if key not in current["mirror"] and len(current["mirror"]) >= MAX_MIRROR:
                raise ValueError("Local cloud mirror limit reached; review retention")
            current["mirror"][key] = row
        current["cursor"] = cursor
        persist(db, owner, current)
    return bool(result.get("has_more"))


def sync(project, approved):
    if approved is not True:
        raise ValueError("Approve sending pending sanitized project metadata")
    with serialized():
        with store.database() as db:
            owner = active(db)
            _, data = require_enabled(db, owner, project)
        access = token(owner)
        more = False
        # Pull at most two pages before and after each bounded send batch.
        for _ in range(2):
            more = pull(owner, access)
            if not more:
                break
        if more:
            return {"applied": 0, "has_more": True, "message": "Pull backlog remains; synchronize again before sending"}
        applied = 0
        conflicts = 0
        for _ in range(10):
            with store.database() as db:
                data = state(db, owner)
                pending = next((x for x in data["outbox"] if x["project"] == project), None)
            if not pending or pending["state"] == "conflict":
                break
            result = request("/rest/v1/rpc/adm_sync_push",
                             {"p_table": pending["table"], "p_id": pending["id"], "p_expected": pending["expected"],
                              "p_operation": pending["operation"], "p_patch": pending["patch"]}, access)
            with store.database() as db:
                db.execute("BEGIN IMMEDIATE")
                data = state(db, owner)
                entry = next(x for x in data["outbox"] if x["operation"] == pending["operation"])
                if result.get("status") == "applied" and result.get("id") == pending["id"]:
                    # Save the acknowledgement before discarding the operation. If the
                    # subsequent pull is interrupted, the confirmed revision is not lost.
                    key = ref(entry["table"], entry["id"])
                    known = data["mirror"].get(key, {})
                    rev = result.get("revision")
                    seq = result.get("sync_seq")
                    if type(rev) is not int or type(seq) is not int:
                        raise ValueError("Invalid cloud acknowledgement; operation retained")
                    if int(known.get("revision", 0)) <= rev:
                        data["mirror"][key] = {**known, **entry["patch"], "owner_id": owner,
                                                "id": entry["id"], "revision": rev, "sync_seq": seq}
                    data["outbox"].remove(entry)
                    applied += 1
                elif result.get("status") == "conflict":
                    entry["state"] = "conflict"
                    entry["current"] = result.get("current")
                    conflicts += 1
                else:
                    raise ValueError("Unexpected synchronization result; operation retained")
                persist(db, owner, data)
            if conflicts:
                break
        for _ in range(2):
            more = pull(owner, access)
            if not more:
                break
        with store.database() as db:
            data = state(db, owner)
            data["last_sync"] = time.time()
            persist(db, owner, data)
            remaining = sum(x["project"] == project for x in data["outbox"])
        return {"applied": applied, "conflicts": conflicts, "remaining": remaining, "has_more": more}


def discard_conflict(project, operation, approved):
    if approved is not True:
        raise ValueError("Approve discarding the conflicting queued edit; local source remains unchanged")
    with serialized(), store.database() as db:
        owner = active(db)
        _, data = require_enabled(db, owner, project)
        entry = next((x for x in data["outbox"] if x["project"] == project and x["operation"] == operation and x["state"] == "conflict"), None)
        if not entry:
            raise ValueError("Unknown conflicting operation")
        data["outbox"].remove(entry)
        persist(db, owner, data)
        return True


def status(project=None):
    with store.database() as db:
        owner = store.setting(db, "cloud_owner", None)
        if not owner:
            return {"signed_in": False, "enabled": False, "pending": 0}
        data = state(db, owner)
        if project is None:
            return {"signed_in": True, "owner": owner, "enabled_projects": list(data["enabled"]), "last_sync": data["last_sync"]}
        local = store.project_row(db, project)
        if project not in data["enabled"]:
            return {"signed_in": True, "enabled": False, "pending": 0}
        pid, _ = project_identity(local)
        rows = []
        for k, row in data["mirror"].items():
            table = k.split(":", 1)[0]
            if (table == "adm_projects" and row["id"] == pid) or row.get("project_id") == pid:
                if table != "adm_installations":
                    rows.append({"table": table, "row": row})
        entries = [x for x in data["outbox"] if x["project"] == project]
        return {"signed_in": True, "enabled": True, "pending": len(entries),
                "conflicts": [x for x in entries if x["state"] == "conflict"], "last_sync": data["last_sync"],
                "mirror_count": len(rows), "records": rows[-100:]}
