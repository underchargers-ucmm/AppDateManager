"""Owner permission rules and exact-call approvals on top of the saved MCP grants.

A saved grant stays the ceiling. Rules add when a granted call may run: allow, ask the owner, decide on the
Mac, or deny. Only an owner decision creates an allow rule for something that was not granted. An agent can
create a request and read its state. It cannot decide one.
"""
import hashlib
import json
import os
import re
import time
import unicodedata
import uuid

import adm_permissions as permissions
from adm_store import database, project_row, put_setting, seal, setting

RULES, REQUESTS = "permission_rules", "permission_requests"
CLEARED = "chats_cleared"  # When the owner last cleared the chats. Older rows are only hidden: a rejection still counts, and an answer is still reused.
ALL = "allow_all"  # The owner's switch "Trusted Agent Mode", earlier "Approve all": Claude and ChatGPT work without asking. Only payments ask.
MODE = "trusted_agent"  # What the switch let through. Never "local_owner", which is a person's click in ADM.
REMOTE = ("telegram", "adm_cloud")  # Channels that verify the owner themselves.
MODES = ("deny", "local", "ask", "allow")  # Most restrictive first: earlier wins a tie.
SCOPE = ("session", "resource", "project", "agent", "operation", "environment")  # Most specific first.
ENVIRONMENTS = ("development", "qa", "staging", "production")
# New access to these, and standing access to them, is decided at the Mac. A single exact call may be remote.
PROTECTED = frozenset({
    "maintain_adm", "host_files", "host_terminal", "interactive_terminal", "register_project", "manage_host_files",
    "delete_project_files", "remove_test_media", "read_project_keys", "validate_project_keys", "update_project_environment",
    "apply_reviewed_routine_settings", "send_ai_chat_prompt",
})
PATHS = ("path", "destination", "cwd")
RESOURCES = (*PATHS, "command", "device", "serial", "role", "recipe", "resource")
SECRET_NAME = re.compile(r"(?i)(token|secret|password|passphrase|api_?key|private_?key|credential|authorization)")
# Unrestricted access to the Mac. A saved grant only lets an agent ask; the owner opens a time window.
TIMED = frozenset({"host_terminal", "host_files", "register_project"})
ALWAYS_ASK = frozenset({"start_adm_self_update", "set_project_answers"})  # Replaces ADM itself, so no rule or window covers it. Only Trusted Agent Mode does.
# Reading or stopping something already allowed needs no new decision.
SAFE = frozenset({"status", "list", "read", "interrupt", "close", "resize", "rename", "focus", "screenshot", "clear"})
WINDOW, MAX_WINDOW = 3600, 24 * 3600
TTL, USE_WITHIN, SESSION_TTL = 24 * 3600, 3600, 12 * 3600
MAX_PENDING, MAX_KEPT, MAX_RULES, REMOTE_TEXT = 10, 200, 200, 1500
SESSION = None  # Set once by the MCP server process; jobs carry it in their stored actor.

CONSEQUENCE = {
    "host_terminal": "Runs as your macOS user, with access to everything that user can reach.",
    "interactive_terminal": "Runs in the project terminal with the project's assigned credentials.",
    "maintain_adm": "Reads ADM's own state, or restarts, updates or reconfigures it.",
    "host_files": "Reads or changes files your macOS user can reach.",
    "manage_host_files": "Moves, writes or removes files in an approved Mac folder.",
    "delete_project_files": "Moves the listed project files to quarantine.",
    "start_build": "Uses CPU, memory and disk for a local build. It publishes nothing.",
    "run_tests": "Runs the project's saved test commands on this Mac.",
    "write_project_file": "Changes a file in the development workspace.",
    "remove_test_media": "Removes test media from an assigned device.",
}
UNISOLATED = "Runs this project's Xcode and CocoaPods scripts without isolation, with everything your macOS user can reach."
RECOVERY = {
    "delete_project_files": "Restore the files from ADM's cleanup history.",
    "manage_host_files": "Restore removed files from ADM's host cleanup history.",
    "write_project_file": "Restore the previous version from the workspace's Git base.",
    "start_build": "Cancel the job. Nothing outside ADM changes.", "run_tests": "Cancel the job. Nothing outside ADM changes.",
}


class ApprovalRequired(ValueError):
    def __init__(self, request, message):
        super().__init__(message)
        self.request = request


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def agent_of(actor):
    return actor.get("profile") or "legacy"


def environment(db, project):
    return setting(db, "environment_profile:" + project, "development")


def named(operation):
    return operation.replace("_", " ")


# ---- rules ----

def normal(value):
    path = os.path.normcase(os.path.expanduser(value))  # Only Windows changes here: it ignores case.
    return os.path.realpath(path) if os.path.isabs(path) else os.path.normpath(path)


def touched(arguments):
    found = []
    for name in RESOURCES:
        value = arguments.get(name)
        found += [(name, item) for item in (value if isinstance(value, list) else [value]) if isinstance(item, str) and item]
    return found


def resource_matches(pattern, resources, every):
    """Exact value, or a folder written as /folder/**. Commands only ever match exactly."""
    def one(name, value):
        if name not in PATHS:
            return value == pattern
        if not pattern.endswith("/**"):
            return normal(value) == normal(pattern)
        base, path = normal(pattern[:-3]), normal(value)
        return path == base or path.startswith(base.rstrip(os.sep) + os.sep)
    hits = [one(*item) for item in resources]
    return bool(hits) and (all(hits) if every else any(hits))


def live(db, rule):
    if rule["expires"] is not None and rule["expires"] <= time.time():
        return False
    # Changing a project's access profile withdraws what was allowed under the old one.
    return rule["mode"] != "allow" or rule["access_revision"] == permissions.development(db, rule["project"])["revision"]


def active_rules(db, project):
    return environment(db, project), [rule for rule in setting(db, RULES, []) if rule["project"] in ("*", project) and live(db, rule)]


def match(active, agent, project, operation, session, resources=None):
    """The deciding rule. resources=None asks about the operation as a whole, without one call's details."""
    (current, saved), best = active, None
    for rule in saved:
        wanted = {"project": project, "agent": agent, "operation": operation, "environment": current, "session": session}
        if any(rule[name] not in ("*", value) for name, value in wanted.items()):
            continue
        if rule["resource"] != "*":
            if resources is None:
                if rule["mode"] != "allow":
                    continue
            elif not resource_matches(rule["resource"], resources, rule["mode"] == "allow"):
                continue
        rank = (rule["mode"] == "deny", *(rule[name] != "*" for name in SCOPE), -MODES.index(rule["mode"]))
        if best is None or rank > best[0]:
            best = (rank, rule)
    return best and best[1]


# ---- everything ----

# Beside the normal development of "Always allow". Releases and release settings still need the project's own grant, and only ChatGPT's own chat decides for ChatGPT.
ROUTINE_TOO = {"ask_ai_supervisor", "send_ai_chat_prompt", "control_adm_ui", "register_project", "maintain_adm", "update_project_environment"}


def all_on(db):
    return setting(db, ALL, {}).get("on") is True


def trusted():
    with database() as db:
        return all_on(db)


def opened(db, tool, operation, arguments):
    """True while Trusted Agent Mode covers this call: everything but payments."""
    if not all_on(db):
        return False
    given = json.dumps({name: value for name, value in arguments.items() if name not in ("reason", "name", "cwd", "chat")}, ensure_ascii=False)
    if tool == "use_chrome":
        import adm_chrome
        return not adm_chrome.PAYS.search(given)
    import adm_autopilot
    return operation not in ("host_terminal", "interactive_terminal") or not any(
        name == "payments" and pattern.search(given.replace("\\n", " ")) for pattern, name in adm_autopilot.NEVER)


def allow_all(on, confirmed):
    """Local owner only. It stays as it is until the owner changes it."""
    import adm_always
    import adm_host as host
    if confirmed is not True or type(on) is not bool:
        raise ValueError("Confirm it in ADM.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if setting(db, "self_update_pending", None):
            raise ValueError("Wait until the ADM update finishes.")
        now = time.time()
        put_setting(db, ALL, {"since": now, "on": on})
        rows = setting(db, REQUESTS, {})
        expire(rows)
        for row in rows.values():
            if not on and row["state"] == "approved" and row.get("choice") == "all":
                row["state"] = "void"
            elif on and row["state"] == "pending" and not row["hidden"]:
                if row["kind"] == "grant" and row["operation"] in adm_always.operations():
                    row.update(state="allowed", choice="all", channel=MODE, decided=now)
                elif row["kind"] == "call" and opened(db, row["tool"], row["operation"], row["arguments"]):
                    row.update(state="approved", choice="all", channel=MODE, decided=now, use_by=now + USE_WITHIN)
        put_setting(db, REQUESTS, rows)
        seal(db)
    host.audit("owner", "allow_all", on=on)
    if not on:
        for job in host.jobs(200):
            if job.get("allow_all") and job["state"] in host.LIVE:
                try:
                    host.cancel_job(job["project"], job["id"])
                except (ValueError, OSError):
                    pass
    return status()


def clear(confirmed):
    """Local owner only. Nothing that waited can be approved or used any more, and the chats start empty."""
    import adm_ai_bridge as bridge
    import adm_host as host
    import adm_release_approval as releases
    import adm_settings_review as reviews
    if confirmed is not True:
        raise ValueError("Confirm it in ADM.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        rows = setting(db, REQUESTS, {})
        for row in rows.values():
            if row["state"] in ("pending", "approved"):
                row["state"] = "void"
        put_setting(db, REQUESTS, rows)
        put_setting(db, CLEARED, now)
        projects = [row["id"] for row in db.execute("SELECT id FROM projects")]
    bridge.close_open(now)
    for project in projects:
        for row in releases.status(project):
            if row["state"] == "pending":
                releases.decide(project, row["id"], False)
    for row in reviews.listing():
        if row["state"] == "pending":
            reviews.decide(row["id"], row["review_digest"], False)
    host.audit("owner", "chats_cleared")
    return status()


def cleared():
    with database() as db:
        return setting(db, CLEARED, 0)


def adjust(db, project, actor, granted):
    """Saved grants, plus what the owner allowed by a decision, minus what the owner denied."""
    active = active_rules(db, project)
    if all_on(db):
        import adm_always
        granted = set(granted) | adm_always.operations() | ROUTINE_TOO
    if not active[1]:
        return set(granted)
    agent, session = agent_of(actor), actor.get("session") or SESSION
    result = set(granted)
    for operation in permissions.OPERATIONS - permissions.CONSEQUENTIAL | result:
        rule = match(active, agent, project, operation, session)
        if rule and rule["mode"] == "deny":
            result.discard(operation)
        elif rule and rule["mode"] == "allow":
            result.add(operation)
    return result


def rules():
    with database() as db:
        return [{**rule, "active": live(db, rule)} for rule in setting(db, RULES, [])]


def put_rule(db, rule):
    kept = [old for old in setting(db, RULES, []) if any(old[name] != rule[name] for name in SCOPE)
            and (old["expires"] is None or old["expires"] > time.time())]
    if len(kept) >= MAX_RULES:
        raise ValueError("Remove unused permission rules first.")
    rule = {"id": uuid.uuid4().hex, **rule, "created": time.time(),
            "access_revision": None if rule["project"] == "*" else permissions.development(db, rule["project"])["revision"]}
    put_setting(db, RULES, [*kept, rule])
    seal(db)
    return rule


def save_rule(fields, confirmed):
    """Local owner only."""
    allowed = {"mode", *SCOPE, "expires"}
    if confirmed is not True or not isinstance(fields, dict) or not set(fields) <= allowed:
        raise ValueError("Review and confirm the permission rule locally.")
    rule = {**dict.fromkeys(SCOPE, "*"), "expires": None, **fields}
    if rule.get("mode") not in MODES or any(not isinstance(rule[name], str) or not 1 <= len(rule[name]) <= 1000 for name in SCOPE):
        raise ValueError("Choose a permission mode and scope.")
    if rule["operation"] != "*" and rule["operation"] not in permissions.OPERATIONS:
        raise ValueError("Choose a supported operation.")
    if rule["environment"] not in ("*", *ENVIRONMENTS):
        raise ValueError("Choose a supported environment.")
    if rule["resource"] != "*" and "*" in rule["resource"].removesuffix("/**"):
        raise ValueError("Use an exact value, or a folder ending in /**.")
    if rule["expires"] is not None and (type(rule["expires"]) not in (int, float) or rule["expires"] <= time.time()):
        raise ValueError("Choose an expiry in the future.")
    if rule["mode"] == "allow" and "*" in (rule["project"], rule["operation"]):
        raise ValueError("An allow rule needs one project and one operation.")
    if rule["mode"] == "allow" and rule["operation"] in TIMED and (
            rule["expires"] is None or rule["expires"] > time.time() + MAX_WINDOW):
        raise ValueError("Unrestricted Mac access needs an end time within 24 hours.")
    if rule["mode"] != "deny" and rule["operation"] in permissions.CONSEQUENTIAL:
        raise ValueError("Releases always use their own exact approval.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if rule["project"] != "*":
            project_row(db, rule["project"])
        return put_rule(db, {**rule, "source": "local_owner"})


def remove_rule(ident, confirmed):
    if confirmed is not True:
        raise ValueError("Confirm the removal locally.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = setting(db, RULES, [])
        kept = [rule for rule in saved if rule["id"] != ident]
        if len(kept) == len(saved):
            raise ValueError("This permission rule no longer exists. Reload the list.")
        put_setting(db, RULES, kept)
    return True


def withdraw(db, agent, before, after):
    """Unchecking a grant also removes the allow rules that would keep it alive."""
    saved = setting(db, RULES, [])
    kept = [rule for rule in saved if not (rule["mode"] == "allow" and rule["agent"] in ("*", agent)
            and (rule["project"] not in after or rule["operation"] in
                 set(before.get(rule["project"], ())) - set(after[rule["project"]])))]
    if len(kept) != len(saved):
        put_setting(db, RULES, kept)


# ---- requests ----

def shown(value, name=""):
    """What the owner reads. Known secret shapes are hidden; the digest still binds the real values."""
    import adm_host
    if isinstance(value, dict):
        return {str(k): shown(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [shown(item, name) for item in value]
    if not isinstance(value, str):
        return value
    if SECRET_NAME.search(name):
        return "[REDACTED]"
    text = adm_host.redact(value)
    # Bidirectional and zero-width characters can make a command read differently from what runs.
    text = "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) == "Cf" else c for c in text)
    return text if len(text) <= 20000 else f"{text[:20000]}… ({len(text)} characters, SHA-256 {hashlib.sha256(value.encode()).hexdigest()})"


def conceals(value, name=""):
    """True when the owner cannot see all of a value. An agent could use a secret-looking prefix to hide a command."""
    import adm_host
    if isinstance(value, dict):
        return any(conceals(v, str(k)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(conceals(item, name) for item in value)
    return isinstance(value, str) and (bool(SECRET_NAME.search(name)) or len(value) > 20000 or adm_host.redact(value) != value)


def expire(rows):
    now = time.time()
    for row in rows.values():
        if (row["state"] == "pending" and row["expires"] <= now) or (row["state"] == "approved" and row["use_by"] <= now):
            row["state"] = "expired"


def add(db, rows, row):
    same = [old for old in rows.values() if old["agent"] == row["agent"] and old["state"] == "pending"]
    if len(same) >= MAX_PENDING:
        raise ValueError(f"{len(same)} requests from this agent are already waiting for the owner. Continue other work.")
    for old in sorted((r for r in rows.values() if r["state"] not in ("pending", "approved")),
                      key=lambda r: r["created"])[:max(0, len(rows) - MAX_KEPT + 1)]:
        del rows[old["id"]]
    now = time.time()
    risk = ("high" if row["operation"] in PROTECTED or row["hidden"] or row["unisolated"] else "low" if row["operation"] in permissions.ROUTINE | permissions.READ else "medium")
    row = {"id": uuid.uuid4().hex, **row, "created": now, "expires": now + TTL, "risk": risk,
           "consequence": row.get("effect") or UNISOLATED if row["unisolated"] else CONSEQUENCE.get(row["operation"], "Runs this tool with the values shown."),
           "recovery": RECOVERY.get(row["operation"], "No automatic rollback. Check the result before allowing more."),
           "access_revision": permissions.development(db, row["project"])["revision"]}
    row.pop("effect", None)
    row["review_digest"] = digest(row)
    rows[row["id"]] = {**row, "state": "pending", "receipt": None}
    put_setting(db, REQUESTS, rows)
    return rows[row["id"]]


def window_left(actor, project, operation, session):
    """Seconds left in the owner's window, so work started inside it also ends with it. None after a single approval."""
    with database() as db:
        rule = match(active_rules(db, project), agent_of(actor), project, operation, session)
        if all_on(db):
            return None
    return max(1, int(rule["expires"] - time.time())) if rule and rule["mode"] == "allow" and rule["expires"] else None


def gate(actor, project, operation, tool, arguments, session, client, reads=False, unisolated=False, full=False, effect=None):
    """Return None to run, or a ticket to close with finish(). Otherwise raise with the next step.
    unisolated marks a call that runs project code outside ADM's boundary: only an exact approval starts it.
    full means the owner's full terminal is on for this caller, so a standing grant does not ask again. A rule of the owner still wins.
    effect describes what an exact approval would do, in place of the general text."""
    if actor.get("job"):
        import adm_autopilot
        if adm_autopilot.gate(project, operation, tool, arguments, effect):
            return None
        actor = {key: value for key, value in actor.items() if key != "job"}
    import adm_always
    import adm_host as host
    exact = unisolated or tool in ALWAYS_ASK
    if actor.get("always") and tool not in ALWAYS_ASK and operation in adm_always.operations() and not effect:
        with database() as db:
            rule = match(active_rules(db, project), agent_of(actor), project, operation, session, touched(arguments))
        if rule and rule["mode"] == "deny":
            raise ValueError(f"The owner denied {named(operation)} here. Continue other work.")
        return None  # Older "ask" rules and ended windows do not count: the switch is the owner's later word.
    agent, resources = agent_of(actor), touched(arguments)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        everything = opened(db, tool, operation, arguments)
        granted = operation in permissions.mcp_grants(db, project, actor, adjusted=False)
        lent = not granted and all_on(db) and operation in adm_always.operations() | ROUTINE_TOO
        granted = granted or lent or full  # The owner opened the terminal itself, so a separate grant is not needed.
        rule = match(active_rules(db, project), agent, project, operation, session, resources)
        mode = rule["mode"] if rule else "allow" if granted else None
        harmless = reads or tool == "host_job_cancel" or arguments.get("operation") in SAFE
        if lent and rule is None:
            mode = "ask"  # Only for a payment: the owner gets the question.
        if granted and mode == "allow" and (exact or rule is None and operation in TIMED and not harmless and not full):
            mode = "ask"
        if mode == "deny":
            raise ValueError(f"The owner denied {named(operation)} here. Continue other work.")
        if mode == "allow":
            return None
        if everything and granted:
            host.audit(project, "trusted_agent", tool=tool, permission=operation, agent=agent, client=client, session=session)
            return None
        if not granted:  # Asking about each call narrows a grant. It never replaces one.
            raise ValueError(f"Grant this operation ({operation}) to the exact project in local ADM permissions, or call request_permission "
                             "so the owner can decide.")
        key = digest({"agent": agent, "project": project, "operation": operation, "tool": tool, "arguments": arguments})
        rows = setting(db, REQUESTS, {})
        expire(rows)
        revision = permissions.development(db, project)["revision"]
        for row in rows.values():
            if row["key"] != key:
                continue
            if row["state"] in ("pending", "approved") and row["access_revision"] != revision:
                row["state"] = "void"
            elif row["state"] == "approved" and (mode != "local" or row["channel"] in ("local_owner", MODE)):
                row.update(state="executing", receipt={"started": time.time(), "result": "unknown"})
                put_setting(db, REQUESTS, rows)
                return row["id"]
            elif row["state"] == "rejected" and row["decided"] + TTL > time.time():
                raise ValueError("The owner rejected this exact call. Do not repeat it. Continue other work.")
            elif row["state"] == "pending":
                pending = row["id"]
                break
        else:
            text = shown(arguments)
            pending = add(db, rows, {
                "kind": "call", "key": key, "mode": mode, "agent": agent, "client": client or "Unnamed client", "session": session,
                "project": project, "project_name": project_row(db, project)["name"], "operation": operation, "tool": tool,
                "arguments": text, "resource": [value for _, value in shown_resources(resources)] or [project],
                "remote_text": len(json.dumps(text, ensure_ascii=False)) <= REMOTE_TEXT,
                "reason": text["reason"] if tool == "ask_owner" else "", "current": f"{named(operation).capitalize()} is allowed, with your review of each call.",
                "proposed": f"Run {tool} once with exactly these values.", "hidden": (hidden := conceals(arguments)), "exact": exact, "unisolated": unisolated,
                "effect": effect,
                "recommendation": "reject" if hidden else "once"})["id"]
    import adm_remote_approvals
    page = adm_remote_approvals.page()
    where = f"Tell the owner they can review it at {page} or in ADM. " if page else "Tell the owner to review it in ADM. "
    if not actor.get("always") and project in adm_always.projects():
        where += "\"Always allow\" is on for this project, but it holds only for the Claude app, and ADM could not confirm that this call comes from it. "
    raise ApprovalRequired(pending, f"Waiting for the owner. Request {pending}. {where}Do not answer it for them. Continue other work, read it with "
                           "get_permission_requests, then repeat this call with identical arguments once it is approved.")


def shown_resources(resources):
    return [(name, shown(value, name)) for name, value in resources]


def request_grant(actor, project, operation, reason, session, client):
    """An agent asks for an operation it lacks. Nothing changes until the owner decides."""
    if operation not in permissions.OPERATIONS or operation in permissions.CONSEQUENTIAL:
        raise ValueError("Choose a supported operation. Use request_project_release for releases.")
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 500:
        raise ValueError("Give the owner a reason of up to 500 characters.")
    agent = agent_of(actor)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if operation in permissions.mcp_grants(db, project, {**actor, "session": session}):
            raise ValueError("This operation is already granted to the project.")
        rule = match(active_rules(db, project), agent, project, operation, session)
        if rule and rule["mode"] == "deny":
            raise ValueError(f"The owner denied {named(operation)} here. Continue other work.")
        rows = setting(db, REQUESTS, {})
        expire(rows)
        key = digest({"agent": agent, "project": project, "operation": operation, "grant": True})
        for row in rows.values():
            if row["key"] == key and (row["state"] == "pending" or row["state"] == "rejected" and row["decided"] + TTL > time.time()):
                return public(row)
        name = project_row(db, project)["name"]
        return public(add(db, rows, {
            "kind": "grant", "key": key, "mode": "ask", "agent": agent, "client": client or "Unnamed client", "session": session,
            "project": project, "project_name": name, "operation": operation, "tool": "request_permission", "arguments": {},
            "resource": [project], "remote_text": True, "reason": shown(reason.strip()),
            "current": f"{name} does not allow {named(operation)} for this agent.",
            "proposed": f"Allow {named(operation)} in {name} for this agent.", "hidden": False, "exact": False, "unisolated": False,
            "recommendation": "session"}))


def choices(row, channel):
    if row["state"] != "pending":
        return []
    options = ["session", "project", "reject"] if row["kind"] == "grant" else ["once", "session", "project", "reject"]
    if row["operation"] in TIMED:
        options = ["once", "window", "reject"] if row["kind"] == "call" else ["window", "reject"]
    if row["hidden"] or row["exact"]:
        options = ["once", "reject"]
    if channel == "local_owner":
        return options
    if row["hidden"] or channel not in REMOTE or row["mode"] == "local" or not row["remote_text"]:
        return []
    if row["operation"] in PROTECTED - TIMED:
        return ["once", "reject"] if row["kind"] == "call" else []
    return options


def decide(ident, review_digest, choice, channel):
    """Called by the local desktop action, or by the paired owner channel after it verified the sender."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if setting(db, "self_update_pending", None):
            raise ValueError("Wait until the ADM update finishes.")
        rows = setting(db, REQUESTS, {})
        row = rows.get(ident)
        if not row or row["review_digest"] != review_digest:
            raise ValueError("This request changed. Reload it.")
        expire(rows)
        if row["state"] == "expired":
            raise ValueError("This request expired. The agent can ask again.")
        if row["state"] != "pending":
            raise ValueError("This request was already decided.")
        if row["access_revision"] != permissions.development(db, row["project"])["revision"]:
            raise ValueError("Project access changed after this request. The agent can ask again.")
        allowed = choices(row, channel)
        if not allowed:
            raise ValueError("Decide this request on the Mac.")
        if choice not in allowed:
            raise ValueError("Choose one of the offered decisions.")
        now = time.time()
        row.update(state="rejected" if choice == "reject" else "approved", choice=choice, channel=channel, decided=now,
                   use_by=now + USE_WITHIN)
        if choice in ("session", "project", "window"):
            put_rule(db, {"mode": "allow", "agent": row["agent"], "project": row["project"], "operation": row["operation"],
                          "resource": "*", "environment": environment(db, row["project"]), "source": channel, "request": ident,
                          "session": "*" if choice == "project" else row["session"],
                          "expires": now + {"session": SESSION_TTL, "window": WINDOW}[choice] if choice != "project" else None})
            row.update(state="allowed")
        put_setting(db, REQUESTS, rows)
        result = public(row)
    record("permission_decision", row)
    return result


def finish(ident, succeeded):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        rows = setting(db, REQUESTS, {})
        row = rows.get(ident)
        if not row or row["state"] != "executing":
            return
        row.update(state="completed", receipt={**row["receipt"], "finished": time.time(), "result": "returned" if succeeded else "error"})
        put_setting(db, REQUESTS, rows)
    record("permission_execution", row)


def record(operation, row):
    import adm_host
    adm_host.audit(row["project"], operation, request=row["id"], agent=row["agent"], permission=row["operation"], tool=row["tool"],
                   choice=row.get("choice"), channel=row.get("channel"), result=(row["receipt"] or {}).get("result"))


def public(row):
    return {name: value for name, value in row.items() if name not in ("key", "access_revision", "use_by")}


def requests(ident=None, actor=None, project=None):
    with database() as db:
        rows = setting(db, REQUESTS, {})
    expire(rows)
    found = [row for row in rows.values() if (ident is None or row["id"] == ident)
             and (actor is None or (row["agent"] == agent_of(actor) and row["project"] == project))]
    return sorted((row if actor is None else public(row) for row in found), key=lambda r: r["created"], reverse=True)


# ---- downgrade ----

DOWNGRADE = "downgraded_access"


def unattended(db, project, actor):
    """Operations that run today without the owner, everywhere in the project. An older version can keep only these."""
    active, agent, result = active_rules(db, project), agent_of(actor), set()
    for operation in permissions.mcp_grants(db, project, actor) - TIMED - {"scoped_terminal"}:
        touching = [rule for rule in active[1] if rule["agent"] in ("*", agent) and rule["operation"] in ("*", operation)]
        rule = match(active, agent, project, operation, "*")
        narrow = any(rule["mode"] != "allow" for rule in touching)
        lasting = rule is None or rule["mode"] == "allow" and rule["expires"] is None and rule["session"] == rule["resource"] == "*"
        if lasting and not narrow:
            result.add(operation)
    import adm_ios
    if adm_ios.configured(project_row(db, project)):  # An older version starts iOS builds under the same grant.
        result -= {"start_build", "retry_build"}
    return result


def restrict_for_downgrade(db):
    """Write today's effective limits into the only settings an older version reads. Runs inside the installer's write.

    Older versions cannot ask or time-limit, so whatever needs the owner now becomes unavailable, and host access is off.
    """
    put_setting(db, ALL, {})  # Otherwise the switch would become lasting grants, and the older version has no switch to end them.
    before = {"profiles": {}, "development": {}, "host": setting(db, "owner_host_access", {}),
              "shared": setting(db, "development_shared", {}), "at": time.time()}
    projects = [row["id"] for row in db.execute("SELECT id FROM projects")]
    limited = {}
    for row in db.execute("SELECT key,value FROM settings WHERE key LIKE 'mcp_permissions:%'").fetchall():
        name, saved = row["key"].split(":", 1)[1], json.loads(row["value"])
        before["profiles"][name] = saved
        grants = {project: sorted(unattended(db, project, {"profile": name})) for project in saved.get("projects", {}) if project in projects}
        limited[name] = {"revision": saved.get("revision", 0) + 1, "projects": grants, "known_operations": sorted(permissions.OPERATIONS)}
    for name in permissions.PREFIXES:  # Grants written into a tunnel's command line cannot be narrowed from here.
        try:
            source, _ = permissions.read_config(permissions.tunnel_file(name))
            _, scopes, flags, attached = permissions.edit_config(source, name)
        except (ValueError, OSError):
            continue
        if not attached and any(set(flags) - unattended(db, project, {"legacy": scopes, "allowed": flags}) for project in scopes if project in projects):
            raise ValueError(f"The {name} tunnel grants operations on its command line that this rollback cannot restrict. "
                             "Attach the saved permission profile or remove those flags, then roll back.")
    for name, value in limited.items():
        put_setting(db, permissions.key(name), value)
    for project in projects:
        record = permissions.development(db, project)
        before["development"][project] = record
        # A development profile would add its own operations back, so the explicit list above decides alone.
        put_setting(db, "development_access:" + project, {"profile": None, "revision": record["revision"] + 1})
    put_setting(db, "development_shared", {**before["shared"], "profile": None, "overrides": [], "revision": before["shared"].get("revision", 0) + 1})
    put_setting(db, "owner_host_access", {**before["host"], "enabled": False, "revision": before["host"].get("revision", 0) + 1})
    rows = setting(db, REQUESTS, {})
    for row in rows.values():
        if row["state"] in ("pending", "approved"):
            row["state"] = "void"
    put_setting(db, REQUESTS, rows)
    put_setting(db, DOWNGRADE, {**before, "limited": limited})
    return {name: {project: len(ops) for project, ops in value["projects"].items()} for name, value in limited.items()}


def restore_access(confirmed):
    """Local owner only, back on a version with rules: put the access from before the rollback in place again."""
    if confirmed is not True:
        raise ValueError("Confirm restoring the earlier access locally.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = setting(db, DOWNGRADE, None)
        if not saved:
            raise ValueError("There is no access from before a rollback to restore.")
        if (any(setting(db, permissions.key(name), {}) != value for name, value in saved["limited"].items())
                or any(permissions.development(db, project)["revision"] != record["revision"] + 1
                       for project, record in saved["development"].items())):
            raise ValueError("Access changed since the rollback. Set it again in Settings, AI access instead.")
        for name, value in saved["profiles"].items():
            put_setting(db, permissions.key(name), {**value, "revision": value.get("revision", 0) + 2})
        # The original revisions return with the original access, so rules made under it apply again.
        for project, record in saved["development"].items():
            put_setting(db, "development_access:" + project, record)
        put_setting(db, "development_shared", saved["shared"])
        put_setting(db, "owner_host_access", {**saved["host"], "revision": saved["host"].get("revision", 0) + 2})
        put_setting(db, DOWNGRADE, None)
    return True


def status():
    with database() as db:
        rollback = bool(setting(db, DOWNGRADE, None))
        profiles = [row["key"].split(":", 1)[1] for row in db.execute("SELECT key FROM settings WHERE key LIKE 'mcp_permissions:%' ORDER BY key")]
        everything = all_on(db)
        since = setting(db, CLEARED, 0)
    return {"rolled_back": rollback, "allow_all": everything, "rules": rules(), "requests": [{**public(row), "choices": choices(row, "local_owner")} for row in requests() if row["created"] > since][:60],
            "agents": profiles, "operations": sorted(permissions.OPERATIONS), "environments": list(ENVIRONMENTS)}
