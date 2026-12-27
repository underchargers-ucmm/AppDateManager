"""Remote preparation, reviewed approval, atomic application of typed ADM settings.

The requester never invokes a local setter directly. Reuse the real setters in a
rolled-back savepoint to show the actual resulting settings, then replay exactly
that result in the same transaction that records the owner's decision.
"""
import hashlib
import json
import time
import uuid

import adm_ai_bridge as ai
import adm_host as host
import adm_permissions as permissions
from adm_store import database, project_row, put_setting, setting

KEY = "admin_settings_reviews"
KINDS = ("permissions", "project_access", "ai_workspace", "worker", "host_preferences", "agent_terminal")
TTL = 24 * 60 * 60
MAX_REQUESTS = 100
DELEGATED_OPERATION = "apply_reviewed_routine_settings"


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
    elif kind == "agent_terminal":
        import adm_scoped
        saved = adm_scoped.config(db, ids[0])
        result["terminal"] = {**{key: saved[key] for key in adm_scoped.DEFAULT},
                              "repositories": {place: adm_scoped.repository(place) or "No repository" for place in saved["folders"] + saved["read_only"]}}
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
    elif kind == "agent_terminal":
        import adm_scoped
        if scope == "*":
            raise ValueError("Agent terminal boundaries are set per project.")
        current = {key: before["terminal"][key] for key in adm_scoped.DEFAULT if key != "revision"}
        adm_scoped.configure(scope, {**current, **patch}, before["terminal"]["revision"], True, _db=db, _proposed=True)
    else:
        raise ValueError("Unknown settings category.")


def inspect(project, scope, kind, actor):
    with database() as db:
        ids, profile = targets(db, project, scope, actor)
        if kind in ("worker", "host_preferences") and scope != "*":
            raise ValueError("Global preferences require All projects.")
        if kind == "agent_terminal" and scope == "*":
            raise ValueError("Agent terminal boundaries are set per project.")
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
        import adm_policy
        trusted = adm_policy.all_on(db) and delegable(row)
    # Trusted Agent Mode applies routine settings. What gives an agent more access, or opens a website or a chat to it, waits for the owner.
    return decide(ident, row["review_digest"], True, channel=adm_policy.MODE) if trusted else public(row)


def public(row):
    ends = time.strftime("%b %d, %H:%M", time.localtime(row["expires"]))
    wait = {"pending": (f"Nothing is applied yet. The owner approves it in ADM on the Mac, Settings, AI access, until {ends}. Do not send it again: ADM keeps this one."
                        if not chat_eligible(row) else f"Nothing is applied yet. Call confirm_adm_settings_change, or the owner approves it in ADM until {ends}."),
            "expired": "Nobody answered in time and nothing was applied. Read the settings again and ask again if it is still needed.",
            "rejected": "The owner said no. Do not ask for the same change again."}.get(row["state"])
    return {**{k: v for k, v in row.items() if k != "actor"}, "chat_eligible": chat_eligible(row), **({"next": wait} if wait else {})}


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


def chat_eligible(row):
    """An MCP client can synthesize elicitation responses. Never delegate new
    privileges, security policy, browser destinations/consent or release approvals.
    Compare the actual preview as well as the requested patch.
    """
    kind, patch = row["kind"], row["patch"]
    before, after = row["before"], row["after"]
    if kind == "worker":
        return True
    if kind == "host_preferences":
        return patch == {"terminal_mode": "visible"}
    if kind == "ai_workspace":
        if set(patch) != {"daily_limit"}:
            return False
        for p, prev in before["config"].items():
            updated = after["config"][p]
            if any(prev[k] != updated[k] for k in prev if k not in ("daily_limit", "revision")):
                return False
        old, new = before["shared"]["defaults"], after["shared"]["defaults"]
        if {k:v for k,v in old.items() if k != "daily_limit"} != {k:v for k,v in new.items() if k != "daily_limit"}:
            return False
        return all(set(before["shared"]["overrides"][p]) - {"daily_limit"} ==
                   set(after["shared"]["overrides"][p]) - {"daily_limit"} for p in before["projects"])
    if kind == "permissions":
        if not set(patch) <= permissions.ROUTINE or any(patch.values()):
            return False
        for field in ("grants", "effective"):
            for p, prev in before[field].items():
                if (after[field][p] is None or not set(after[field][p]) <= set(prev or [])
                        or not set(prev or []) - set(after[field][p]) <= set(patch)):
                    return False
        # Don't silently set a new true default or override, including membership.
        def true_fields(fields):
            return {k for k,v in fields.items() if v is True}
        if not true_fields(after["shared"]["defaults"]) <= true_fields(before["shared"]["defaults"]):
            return False
        return all(true_fields(after["shared"]["overrides"][p]) <=
                   true_fields(before["shared"]["overrides"][p]) for p in before["projects"])
    return False


def delegable(row):
    return chat_eligible(row) or row["kind"] == "host_preferences"  # An agent chooses this for each command already.


def chat_prompt(row):
    """Exact, bounded diff of the persisted preview (not caller-supplied prose)."""
    names = row["before"]["projects"]
    lines = [
        "ADM settings review",
        f"Scope: {'All projects' if row['scope'] == '*' else json.dumps(names[row['scope']], ensure_ascii=False)}",
        "Projects: " + ", ".join(json.dumps(name, ensure_ascii=False) for name in names.values()),
        f"Category: {row['kind']} | Request: {row['id']}",
        f"Review: {row['review_digest']}",
        "MCP profile: " + row["profile"],
    ]
    def changes(a, b, path=()):
        if a == b:
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(set(a) | set(b)):
                changes(a.get(key), b.get(key), path + (key,))
        elif path and path[-1] != "revision":
            label = " / ".join(json.dumps(names[key], ensure_ascii=False) if key in names else key for key in path)
            lines.append(f"{label}: {json.dumps(a, ensure_ascii=False)} → {json.dumps(b, ensure_ascii=False)}")
    changes(row["before"], row["after"])
    lines.append("Approve applies only this exact change. Reject or cancel changes no settings. Existing action-level approvals still apply.")
    prompt = "\n".join(lines)
    if len(prompt) > 12000:
        raise ValueError("Review this larger request locally; the complete diff will not fit in chat.")
    return prompt


def decide_chat(project, actor, ident, review_digest, approved):
    """Only the native elicitation handler calls this, never an MCP argument."""
    return decide(ident, review_digest, approved, _chat=(project, actor))


def decide_delegated(project, actor, ident, review_digest, decision):
    """Explicitly delegated execution; this is not a verified human approval.
    The local owner must grant the distinct operation for each affected project.
    No fallback to local-owner authority or arbitrary setting writes.
    """
    if decision not in ("apply", "reject"):
        raise ValueError("Choose apply or reject.")
    return decide(ident, review_digest, decision == "apply", _chat=(project, actor), _delegated=True)


def decide(ident, review_digest, approved, *, _chat=None, _delegated=False, channel="local_owner"):
    """Local owner review, the paired owner channel, restricted native elicitation, or explicit delegation."""
    if type(approved) is not bool:
        raise ValueError("Approve or reject the reviewed request locally.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if setting(db, "self_update_pending", None):
            raise ValueError("Wait until the ADM update finishes.")
        rows = setting(db, KEY, {})
        row = rows.get(ident)
        if not row or row["review_digest"] != review_digest:
            raise ValueError("Reload the exact pending request.")
        if channel != "local_owner" and not (delegable(row) if channel == "trusted_agent" else chat_eligible(row)):
            raise ValueError("This request requires local owner review.")
        if _chat is not None:
            project, actor = _chat
            if row["project"] != project or row["actor"] != actor or not chat_eligible(row):
                raise ValueError("This request requires local owner review.")
            ids, _ = targets(db, project, row["scope"], actor)
            if _delegated:
                for target in set(ids) | {project}:
                    if not {"maintain_adm", DELEGATED_OPERATION} <= permissions.mcp_grants(db, target, actor):
                        raise ValueError("Locally grant Apply reviewed routine settings for every affected project.")
                # An exact retry can retrieve an existing result, but never reapply
                # or report a reversal of a previous decision as successful.
                if row["state"] in ("applied", "rejected"):
                    if (row["state"] == "applied") != approved:
                        raise ValueError("This request already has a different recorded decision.")
                    return public(row)
        if row["state"] != "pending":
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
        row.update(state="applied" if approved else "rejected", decided=time.time(),
                   decision_channel="delegated_mcp" if _delegated else "mcp_elicitation" if _chat is not None else channel)
        put_setting(db, KEY, rows)
    host.audit(row["project"], "settings_change", request=ident, kind=row["kind"], state=row["state"], channel=row["decision_channel"])
    return public(row)


def readback(row, actor):
    """Read the saved settings again, so the answer says what is there now and not what was asked for."""
    if row["state"] != "applied":
        return row
    current = inspect(row["project"], row["scope"], row["kind"], actor)["current"]
    return {**row, "verified": current == row["after"], "current": current}
