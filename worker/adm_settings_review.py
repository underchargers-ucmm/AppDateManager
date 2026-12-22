"""Remote preparation, local approval, atomic application of typed ADM settings.

The requester never invokes a local setter directly. Reuse the real setters in a
rolled-back savepoint to show the actual resulting settings, then replay exactly
that result in the same transaction that records the owner's decision.
"""
import hashlib
import json
import time
import uuid

import adm_ai_bridge as ai
import adm_permissions as permissions
from adm_store import database, project_row, put_setting, setting

KEY = "admin_settings_reviews"
KINDS = ("permissions", "project_access", "ai_workspace", "worker", "host_preferences")
TTL = 24 * 60 * 60
MAX_REQUESTS = 100


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def targets(db, project, scope, actor):
    if "maintain_adm" not in permissions.mcp_grants(db, project, actor):
        raise ValueError("ADM maintenance authorization is required.")
    if not setting(db, "owner_host_access", {}).get("enabled"):
        raise ValueError("Owner Host Access is disabled.")
    profile = actor.get("profile")
    if not profile:
        raise ValueError("Use the saved MCP permission profile, not a legacy connection.")
    policy = setting(db, permissions.key(profile), {})
    ids = sorted(row["id"] for row in db.execute("SELECT id FROM projects")) if scope == "*" else [scope]
    if not ids or any(p not in policy.get("projects", {}) for p in ids):
        raise ValueError("The request must stay within the projects already enrolled on this connection.")
    for ident in ids:
        project_row(db, ident)
    return ids, profile


def snapshot(db, ids, profile, kind):
    # Include shared revision/defaults and the selected project's overrides, not
    # private settings, credentials or another connection's permission profile.
    policy = setting(db, permissions.key(profile), {})
    names = {p: project_row(db, p)["name"] for p in ids}
    result = {"projects": names}
    if kind == "permissions":
        shared = policy.get("shared", {})
        result.update(revision=policy.get("revision", 0),
                      grants={p: policy["projects"].get(p) for p in ids},
                      effective={p: sorted(permissions.effective(db, p, policy["projects"].get(p, []))) for p in ids},
                      shared={"defaults": shared.get("defaults", {}),
                              "overrides": {p: shared.get("overrides", {}).get(p, {}) for p in ids}})
    elif kind == "project_access":
        shared = setting(db, "development_shared", {})
        result.update(access={p: permissions.development(db, p) for p in ids},
                      effective={p: sorted(permissions.effective(db, p, policy["projects"].get(p, []))) for p in ids},
                      shared={"profile": shared.get("profile"), "revision": shared.get("revision", 0),
                              "overrides": sorted(set(shared.get("overrides", [])) & set(ids))})
    elif kind == "ai_workspace":
        shared = setting(db, "ai_bridge_shared", {})
        result.update(config={p: {**ai.DEFAULT, **setting(db, "ai_bridge:" + p, {})} for p in ids},
                      shared={"defaults": shared.get("defaults", {}), "revision": shared.get("revision", 0),
                              "overrides": {p: shared.get("overrides", {}).get(p, []) for p in ids}})
    elif kind == "worker":
        result["worker"] = {key: bool(setting(db, key, False)) for key in ("paused", "prevent_sleep")}
    elif kind == "host_preferences":
        result["terminal_mode"] = setting(db, "owner_host_access", {}).get("terminal_mode", "visible")
    else:
        raise ValueError("Choose a supported settings category.")
    return result


def apply(db, ids, profile, scope, kind, patch, before):
    if not isinstance(patch, dict) or not patch or len(json.dumps(patch)) > 12000:
        raise ValueError("Provide a bounded typed settings patch.")
    if kind == "permissions":
        if any(op not in permissions.OPERATIONS or type(value) is not bool for op, value in patch.items()):
            raise ValueError("Use supported operation names and booleans (no scope membership change).")
        if scope == "*":
            permissions.save_scoped(profile, before["revision"], scope, {}, patch, ids, True, _db=db)
        else:
            grants = set(before["grants"][scope])
            for op, enabled in patch.items():
                grants.add(op) if enabled else grants.discard(op)
            permissions.save_scoped(profile, before["revision"], scope, {scope: sorted(grants)}, {}, ids, True, _db=db)
    elif kind == "project_access":
        if set(patch) != {"profile"} or patch["profile"] not in (None, *permissions.PROFILES):
            raise ValueError("Choose one supported development access profile.")
        revisions = {p: before["access"][p]["revision"] for p in ids}
        if scope == "*":
            permissions.set_development_all(revisions, patch["profile"], True, before["shared"]["revision"], _db=db)
        else:
            permissions.set_development(scope, patch["profile"], revisions[scope], True, as_override=True, _db=db)
    elif kind == "ai_workspace":
        fields = ai.SHARED_CONFIG if scope == "*" else ai.SHARED_CONFIG | {"chat_url", "chat_send_enabled"}
        if not set(patch) <= fields:
            raise ValueError("Use supported reviewer settings; chat routes and sending consent are project-specific.")
        revisions = {p: before["config"][p]["revision"] for p in ids}
        if scope == "*":
            ai.configure_all(revisions, patch, True, before["shared"]["revision"], _db=db)
        else:
            ai.configure(scope, **{**before["config"][scope], **patch}, confirmed=True, as_override=True, _db=db)
    elif kind == "worker":
        if scope != "*" or any(key not in ("paused", "prevent_sleep") or type(value) is not bool for key, value in patch.items()):
            raise ValueError("Worker preferences apply to all projects; choose paused or prevent_sleep.")
        for key, value in patch.items():
            put_setting(db, key, value)
    elif kind == "host_preferences":
        if scope != "*" or set(patch) != {"terminal_mode"} or patch["terminal_mode"] not in ("visible", "background"):
            raise ValueError("Host preferences apply to all projects; choose visible or background terminal mode.")
        import adm_host
        adm_host.set_terminal_mode(patch["terminal_mode"], _db=db)
    else:
        raise ValueError("Unknown settings category.")


def inspect(project, scope, kind, actor):
    with database() as db:
        ids, profile = targets(db, project, scope, actor)
        if kind in ("worker", "host_preferences") and scope != "*":
            raise ValueError("Global preferences require All projects.")
        current = snapshot(db, ids, profile, kind)
        return {"scope": scope, "kind": kind, "profile": profile, "current": current, "revision": digest(current)}


def propose(project, scope, kind, patch, revision, actor):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        ids, profile = targets(db, project, scope, actor)
        before = snapshot(db, ids, profile, kind)
        if digest(before) != revision:
            raise ValueError("Settings changed. Read the current settings again.")
        db.execute("SAVEPOINT preview")
        try:
            apply(db, ids, profile, scope, kind, patch, before)
            after = snapshot(db, ids, profile, kind)
            if kind == "permissions" and any(after["grants"][p] is None for p in ids):
                raise ValueError("Project membership changes require the existing local permissions form.")
        finally:
            db.execute("ROLLBACK TO preview")
            db.execute("RELEASE preview")
        requests = setting(db, KEY, {})
        now = time.time()
        for row in requests.values():
            if row["state"] == "pending" and row["expires"] <= now:
                row["state"] = "expired"
            if (row["state"] == "pending" and row["project"] == project and row["scope"] == scope
                    and row["kind"] == kind and row["patch"] == patch and row["revision"] == revision
                    and row["actor"] == actor):
                return public(row)
        # Never discard a pending approval to make room for another.
        if len(requests) >= MAX_REQUESTS:
            done = sorted((row for row in requests.values() if row["state"] != "pending"), key=lambda r: r["created"])
            for row in done[:max(0, len(requests) - MAX_REQUESTS + 1)]:
                del requests[row["id"]]
        if len(requests) >= MAX_REQUESTS:
            raise ValueError("Review existing pending settings requests first.")
        ident = uuid.uuid4().hex
        row = {"id": ident, "project": project, "scope": scope, "kind": kind, "profile": profile,
               "patch": patch, "revision": revision, "before": before, "after": after, "actor": actor,
               "created": now, "expires": now + TTL, "state": "pending"}
        row["review_digest"] = digest(row)
        requests[ident] = row
        put_setting(db, KEY, requests)
        return public(row)


def public(row):
    return {k: v for k, v in row.items() if k != "actor"}


def listing(project=None, actor=None, ident=None):
    with database() as db:
        if actor is not None and "maintain_adm" not in permissions.mcp_grants(db, project, actor):
            raise ValueError("ADM maintenance authorization is required.")
        rows = setting(db, KEY, {})
        output = []
        for row in rows.values():
            if ident and row["id"] != ident:
                continue
            if actor is not None and (row["project"] != project or row["actor"] != actor):
                continue
            if row["state"] == "pending" and row["expires"] <= time.time():
                row = {**row, "state": "expired"}
            output.append(public(row))
        return sorted(output, key=lambda r: r["created"], reverse=True)


def decide(ident, review_digest, approved):
    """Called only by the local ADM owner UI. No MCP tool applies a request."""
    if type(approved) is not bool:
        raise ValueError("Approve or reject the reviewed request locally.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if setting(db, "self_update_pending", None):
            raise ValueError("Wait until the ADM update finishes.")
        rows = setting(db, KEY, {})
        row = rows.get(ident)
        if not row or row["review_digest"] != review_digest or row["state"] != "pending":
            raise ValueError("Reload the exact pending request.")
        if row["expires"] <= time.time():
            raise ValueError("This request expired. Ask for a fresh review.")
        if approved:
            ids, profile = targets(db, row["project"], row["scope"], row["actor"])
            before = snapshot(db, ids, profile, row["kind"])
            if digest(before) != row["revision"]:
                raise ValueError("Settings changed since this review. Ask for a fresh request.")
            apply(db, ids, profile, row["scope"], row["kind"], row["patch"], before)
            if snapshot(db, ids, profile, row["kind"]) != row["after"]:
                raise ValueError("The reviewed result changed. Nothing was applied.")
        row.update(state="applied" if approved else "rejected", decided=time.time())
        put_setting(db, KEY, rows)
        return public(row)
