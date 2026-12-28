"""Local permission profiles for the ADM MCP server and Homebrew tunnel."""
import contextlib
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import time

import adm_platform  # First: on Windows it makes what follows.
import fcntl
from adm_store import ROOT, database, project_row, put_setting, setting

PROTOCOL = 6
ROUTINE = frozenset({
    "fetch_repository", "run_tests", "start_build", "cancel_build", "retry_build", "run_preflight",
    "verify_project_signing", "run_device_lab", "provision_emulators", "control_adm_ui", "export_artifacts", "refresh_android_sdk",
    "scan_project_cleanup", "prepare_project_workspace", "read_regression_guard", "read_cloud_context", "read_browser_lab",
})
APPROVAL = frozenset({
    "delete_project_files", "restore_project_files",
    "scan_host_files", "read_host_file", "manage_host_files",
    "run_standalone_qa", "control_device", "control_browser", "publish_ota", "rollback_release", "update_project_release_config", "rollout_release", "distribute_artifact",
    "reconcile_release", "capture_ota_baseline", "remove_test_media", "install_project_node", "install_android_sdk",
    "update_project_environment", "read_project_files", "write_project_file", "start_project_terminal", "write_regression_guard", "queue_cloud_metadata", "sync_cloud_metadata", "coordinate_cloud_lease", "install_browser_runtime", "run_browser_lab", "view_device_live_frames", "verify_retained_oauth_session", "manage_device_video",
    "read_ai_supervisor", "ask_ai_supervisor", "open_ai_browser", "send_ai_chat_prompt", "submit_ai_decision",
    "apply_reviewed_routine_settings",
})
OPERATIONS = ROUTINE | APPROVAL
PREFIXES = {"homebrew-arm": pathlib.Path("/opt/homebrew"), "homebrew-intel": pathlib.Path("/usr/local")}
PROFILE = re.compile(r"[a-z][a-z0-9-]{0,47}")
CLI_FLAG = re.compile(r"(?<!\S)--(allow|project) ([A-Za-z0-9_-]+)(?=[\s'\x22]|$)")
SERVICE = "openai/tools/tunnel-client"
SERVICE_LABELS = ("sh.brew.tunnel-client", "homebrew.mxcl.tunnel-client")  # Homebrew renamed its launchd services.


def key(name):
    if not isinstance(name, str) or not PROFILE.fullmatch(name):
        raise ValueError("Choose a valid permission profile")
    return "mcp_permissions:" + name


def grants(name):
    with database() as db:
        return setting(db, key(name), {})


def operation_diagnostics(operations, known=None):
    """Describe grants without modifying local authorization."""
    granted = set(operations) & OPERATIONS
    new = OPERATIONS - set(known if known is not None else OPERATIONS)
    return {
        "granted": sorted(granted),
        "missing_routine": sorted(ROUTINE - granted),
        "missing_approval": sorted(APPROVAL - granted),
        "new_routine": sorted(new & ROUTINE),
        "new_approval": sorted(new & APPROVAL),
        "unsupported": sorted(set(operations) - OPERATIONS),
        "missing_development": sorted((FULL - (ROUTINE | APPROVAL)) - granted),
        "new_development": sorted(new - (ROUTINE | APPROVAL)),
    }


def save(name, policy, expected, routine=False, selected=None):
    if type(expected) is not int:
        raise ValueError("Reload the permission profile before saving")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = setting(db, key(name), {})
        if expected != previous.get("revision", 0):
            raise ValueError("The permission profile changed. Reload it before saving.")
        if routine:
            if not isinstance(selected, list) or not 1 <= len(selected) <= 200 or any(not isinstance(project, str) for project in selected):
                raise ValueError("Select at least one project")
            existing = previous.get("projects", {})
            if not previous and name in PREFIXES:
                try:
                    source, _ = read_config(tunnel_file(name))
                    _, scopes, operations, _ = edit_config(source, name)
                    existing = {project: operations for project in scopes}
                except (ValueError, OSError):
                    pass
            policy = {project: sorted(ROUTINE | (set(existing.get(project, [])) & OPERATIONS)) for project in selected}
        if not isinstance(policy, dict) or len(policy) > 200:
            raise ValueError("Choose the projects and operations to authorize")
        for project, operations in policy.items():
            project_row(db, project)
            if not isinstance(operations, list) or any(not isinstance(op, str) or op not in OPERATIONS for op in operations):
                raise ValueError("Choose supported operation grants")
        current = {"revision": expected + 1, "projects": {p: sorted(set(v)) for p, v in policy.items()},
                   "known_operations": sorted(OPERATIONS)}
        if previous.get("shared"):
            current["shared"] = previous["shared"]
            for project in set(previous.get("projects", {})) | set(current["projects"]):
                if previous.get("projects", {}).get(project) != current["projects"].get(project):
                    mark_grant_overrides(current["shared"], project, previous.get("projects", {}).get(project), current["projects"].get(project))
        put_setting(db, key(name), current)
        withdraw_rules(db, name, previous, current)
        return current


MEMBER = "@member"


def grant_value(grants, operation):
    return grants is not None if operation == MEMBER else operation in (grants or [])


def mark_grant_overrides(shared, project, before, after):
    defaults = shared.get("defaults", {})
    overrides = dict(shared.get("overrides", {}).get(project, {}))
    fields = OPERATIONS | {MEMBER}
    for op in fields:
        # Revoking membership is not an edit to the exact operation exceptions.
        if after is None and op != MEMBER:
            continue
        old, new = grant_value(before, op), grant_value(after, op)
        if old != new or (before is None and after is not None and op in defaults):
            if op in defaults and new == defaults[op]:
                overrides.pop(op, None)
            else:
                overrides[op] = new
    shared.setdefault("overrides", {})[project] = overrides


def apply_grant_defaults(grants, defaults, overrides):
    member = overrides.get(MEMBER, defaults.get(MEMBER, grants is not None))
    if not member:
        return None
    result = set(grants or []) & OPERATIONS
    for op, enabled in {**defaults, **overrides}.items():
        if op in OPERATIONS:
            if enabled:
                result.add(op)
            else:
                result.discard(op)
    return sorted(result)


def save_scoped(name, expected, scope, projects, changes, project_ids, confirmed, inherit=False, *, _db=None):
    """Materialize shared defaults into the existing per-project grant map, keeping exceptions."""
    if confirmed is not True or type(expected) is not int or not isinstance(changes, dict):
        raise ValueError("Review the exact permission changes locally.")
    if any(op not in OPERATIONS | {MEMBER} or type(value) is not bool for op, value in changes.items()):
        raise ValueError("Choose supported shared grants.")
    with (database() if _db is None else contextlib.nullcontext(_db)) as db:
        if _db is None:
            db.execute("BEGIN IMMEDIATE")
        previous = setting(db, key(name), {})
        if expected != previous.get("revision", 0):
            raise ValueError("The permission profile changed. Reload it before saving.")
        policy = dict(previous.get("projects", {}))
        if not previous and name in PREFIXES:
            try:
                source, _ = read_config(tunnel_file(name))
                _, scopes, operations, _ = edit_config(source, name)
                policy = {p: operations for p in scopes}
            except (ValueError, OSError):
                pass
        configured = {row["id"] for row in db.execute("SELECT id FROM projects")}
        shared = previous.get("shared", {"defaults": {}, "overrides": {}})
        defaults = {op: value for op, value in shared.get("defaults", {}).items()
                    if op in OPERATIONS | {MEMBER}}
        shared["defaults"] = defaults
        overrides = shared.setdefault("overrides", {})
        if scope == "*":
            if not isinstance(project_ids, list) or set(project_ids) != configured or not configured:
                raise ValueError("Project list changed. Reload and review.")
            defaults.update(changes)
            for project in sorted(configured):
                result = apply_grant_defaults(policy.get(project), defaults, overrides.get(project, {}))
                if result is None:
                    policy.pop(project, None)
                else:
                    policy[project] = result
        else:
            project_row(db, scope)
            before = policy.get(scope)
            if inherit:
                if not defaults:
                    raise ValueError("Save shared permissions first.")
                result = apply_grant_defaults(before, defaults, {})
                overrides.pop(scope, None)
            else:
                if not isinstance(projects, dict):
                    raise ValueError("Choose grants for this project.")
                result = projects.get(scope)
                if result is not None:
                    if not isinstance(result, list) or any(not isinstance(op, str) or op not in OPERATIONS for op in result):
                        raise ValueError("Choose supported operation grants.")
                    result = sorted(set(result))
                mark_grant_overrides(shared, scope, before, result)
            if result is None:
                policy.pop(scope, None)
            else:
                policy[scope] = result
        # Obsolete projects/operations cannot be authorized accidentally.
        policy = {p: sorted(set(ops) & OPERATIONS) for p, ops in policy.items() if p in configured}
        current = {"revision": expected + 1, "projects": policy, "known_operations": sorted(OPERATIONS),
                   "shared": {"defaults": defaults, "overrides": {p: v for p, v in overrides.items() if p in configured and v}}}
        put_setting(db, key(name), current)
        withdraw_rules(db, name, previous, current)
        return current


def compatible_bridge(record, installed):
    return bool(record and record.get("protocol") == PROTOCOL and record.get("version") == installed)


def seen(name, version):
    if not name:
        return
    with database() as db:
        put_setting(db, "mcp_seen:" + name, {"at": time.time(), "version": version, "protocol": PROTOCOL})


def tunnel_file(name):
    if name not in PREFIXES:
        raise ValueError("Select a supported local Homebrew tunnel profile")
    return PREFIXES[name] / "etc/tunnel-client.yaml"


def edit_config(source, name):
    """Insert one supported CLI argument in-place and preserve all other bytes."""
    found = []
    for line in source.splitlines(keepends=True):
        if line.lstrip().startswith("#") or "/mcp_server.py" not in line:
            continue
        # Existing tunnel installs pass the stdio command and flags on one YAML line.
        # Require known flags after the exact script token and reject ambiguous matches.
        script = re.search(r"/mcp_server\.py(?=[\s'\x22])", line)
        if not script:
            continue
        suffix = line[script.end():]
        flags = list(CLI_FLAG.finditer(suffix))
        if not flags:
            continue
        profile = re.search(r"(?<!\S)--permission-profile ([a-z][a-z0-9-]*)(?=[\s'\x22]|$)", suffix)
        if "--permission-profile" in suffix and (not profile or profile[1] != name):
            raise ValueError("The tunnel already contains a different or unsupported permission profile")
        if profile:
            updated = line
        else:
            position = script.end() + flags[0].start()
            updated = line[:position] + "--permission-profile " + name + " " + line[position:]
        found.append((line, updated, flags, bool(profile)))
    if len(found) != 1:
        raise ValueError("Expected one existing ADM stdio command with inline project grants in the tunnel config")
    line, replacement, flags, attached = found[0]
    legacy_ops = sorted({match[2] for match in flags if match[1] == "allow"} & OPERATIONS)
    legacy_projects = sorted({match[2] for match in flags if match[1] == "project"})
    if not legacy_projects:
        raise ValueError("The existing tunnel does not declare an ADM project scope")
    return source.replace(line, replacement, 1), legacy_projects, legacy_ops, attached


def read_config(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > 1024 * 1024):
            raise ValueError("Use the existing private tunnel config owned by this macOS user")
        return source.read().decode("utf-8"), info


def replace_config(path, original, content, info):
    fd, staged = tempfile.mkstemp(prefix=".adm-tunnel-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), stat.S_IMODE(info.st_mode))
            if os.fstat(out.fileno()).st_gid != info.st_gid:
                os.fchown(out.fileno(), -1, info.st_gid)
            out.write(content.encode("utf-8"))
            out.flush()
            os.fsync(out.fileno())
        current, metadata = read_config(path)
        if current != original or (metadata.st_dev, metadata.st_ino) != (info.st_dev, info.st_ino):
            raise ValueError("The tunnel config changed while saving. Reload it and retry.")
        os.replace(staged, path)
    finally:
        pathlib.Path(staged).unlink(missing_ok=True)


def restart(name):
    try:
        result = subprocess.run([str(PREFIXES[name] / "bin/brew"), "services", "restart", SERVICE],
                                capture_output=True, timeout=45, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def service_running():
    import adm_host
    return any(adm_host.launchd(label) == "running" for label in SERVICE_LABELS)


def status(name):
    policy = grants(name)
    attach = {"available": False, "attached": False, "legacy_projects": [], "legacy_operations": []}
    if name in PREFIXES:
        try:
            source, _ = read_config(tunnel_file(name))
            _, projects, operations, attached = edit_config(source, name)
            attach = {"available": True, "attached": attached, "legacy_projects": projects, "legacy_operations": operations}
        except (ValueError, OSError):
            pass
    with database() as db:
        recent = setting(db, "mcp_seen:" + name, None)
        updated = setting(db, "mcp_restarted:" + name, 0)
    from adm_worker import bundle_version
    configured = policy.get("projects", {p: attach["legacy_operations"] for p in attach["legacy_projects"]})
    known = policy.get("known_operations", attach["legacy_operations"])
    with database() as db:
        known_projects = existing(db)  # A tunnel's command line can still name a project that was removed from ADM.
        configured = {project: ops for project, ops in configured.items() if project in known_projects}
        actual = {project: effective(db, project, ops) for project, ops in configured.items()}
    import adm_host
    work_agent = adm_host.launchd("com.adm.tunnel-work")
    return {**attach, **policy, "revision": policy.get("revision", 0),
            "routine": sorted(ROUTINE), "approval": sorted(APPROVAL),
            "available_operations": sorted(OPERATIONS),
            "new_operations": sorted(OPERATIONS - set(known)),
            "new_routine": sorted(ROUTINE - set(known)),
            "new_approval": sorted(APPROVAL - set(known)),
            "project_diagnostics": {p: operation_diagnostics(ops, known) for p, ops in actual.items()},
            "development_profiles": {p: development_status(p) for p in configured},
            "service_running": service_running() or work_agent == "running",
            "work_tunnel": work_agent, "last_mcp_response": recent,
            "verified_since_restart": bool(recent and recent["at"] >= updated and compatible_bridge(recent, bundle_version()) and updated)}


def attach(name):
    if sys.platform != "darwin":
        raise ValueError("Homebrew tunnel management is available on macOS")
    path = tunnel_file(name)
    if not grants(name):
        raise ValueError("Save the permission profile before connecting it to the tunnel")
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (ROOT / "mcp-tunnel.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        original, info = read_config(path)
        modified, _, _, _ = edit_config(original, name)
        if modified != original:
            replace_config(path, original, modified, info)
        started = time.time()
        if not restart(name):
            if modified != original:
                current, metadata = read_config(path)
                if current != modified:
                    raise ValueError("Restart failed and the tunnel config changed concurrently. Review it locally.")
                replace_config(path, modified, original, metadata)
                if not restart(name):
                    raise ValueError("The original tunnel config was restored. Homebrew could not restart the service.")
            raise ValueError("Homebrew could not restart the ADM tunnel with this profile")
        with database() as db:
            put_setting(db, "mcp_restarted:" + name, started)
    return status(name)


PROFILES = ("read_only", "standard_development", "full_development")
READ = frozenset({"scan_project_cleanup", "read_project_files", "read_project_keys", "read_regression_guard", "read_cloud_context", "read_browser_lab"})
STANDARD = READ | frozenset({
    "fetch_repository", "run_tests", "start_build", "cancel_build", "retry_build", "run_preflight",
    "prepare_project_workspace", "read_project_files", "write_project_file", "read_regression_guard",
    "read_project_keys", "read_cloud_context", "read_browser_lab", "classify_ota",
})
FULL = STANDARD | ROUTINE | frozenset({
    "interactive_terminal", "install_project_node", "install_android_sdk", "update_project_environment",
    "start_project_terminal", "install_browser_runtime", "run_browser_lab", "capture_ota_baseline",
    "recover_artifact", "read_project_keys", "validate_project_keys", "classify_ota", "run_assigned_device",
    # Owner host access: effective only after the owner enables it once locally (adm_host.require).
    "host_files", "host_terminal", "register_project", "maintain_adm",
    # Inert until the owner sets this project's terminal boundaries locally (adm_scoped).
    "scoped_terminal",
})
CONSEQUENTIAL = frozenset({"publish_ota", "rollback_release", "rollout_release", "distribute_artifact",
                          "reconcile_release", "update_project_release_config", "remove_test_media"})
OPERATIONS |= FULL


def development(db, project):
    return setting(db, "development_access:" + project, {"profile": None, "revision": 0})


def routine_access(db, project):
    return development(db, project)["profile"] in ("standard_development", "full_development")


def full_development(db, project):
    return (development(db, project)["profile"] == "full_development"
            and setting(db, "environment_profile:" + project, "development") in ("development", "qa", "staging"))


def profile_operations(profile, legacy=()):
    if profile is None:
        return set(legacy) & OPERATIONS
    if profile == "read_only":
        return set(READ)
    if profile == "standard_development":
        return set(STANDARD)
    return set(FULL) | (set(legacy) & (OPERATIONS - FULL))


def effective(db, project, legacy):
    return profile_operations(development(db, project)["profile"], legacy)


def development_status(project):
    with database() as db:
        project_row(db, project)
        record = development(db, project)
        available = effective(db, project, [])
        shared = setting(db, "development_shared", {})
    return {**record, "shared": {"configured": "profile" in shared, "profile": shared.get("profile"),
                                  "overridden": project in shared.get("overrides", []), "revision": shared.get("revision", 0)}, "profiles": list(PROFILES), "automatic": sorted(available),
            "requires_separate_grant": sorted(OPERATIONS - available),
            "consequential": sorted(CONSEQUENTIAL),
            "profile_operations": {name: sorted(profile_operations(name)) for name in PROFILES},
            "interactive_platform": sys.platform == "darwin" and os.access("/usr/bin/sandbox-exec", os.X_OK)}


def set_development(project, profile, expected, confirmed, as_override=False, *, _db=None):
    if (profile is not None and profile not in PROFILES) or confirmed is not True or type(expected) is not int:
        raise ValueError("Review and confirm the project access profile locally")
    with (database() if _db is None else contextlib.nullcontext(_db)) as db:
        if _db is None:
            db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        current = development(db, project)
        if current["revision"] != expected:
            raise ValueError("Project authorization changed. Reload it before saving.")
        shared = setting(db, "development_shared", {})
        if "profile" in shared or as_override:
            overrides = set(shared.get("overrides", []))
            if "profile" in shared and profile == shared["profile"]:
                overrides.discard(project)
            else:
                overrides.add(project)
            shared["overrides"] = sorted(overrides)
            put_setting(db, "development_shared", shared)
        put_setting(db, "development_access:" + project, {"profile": profile, "revision": expected + 1})
        db.execute("UPDATE development_approvals SET state='revoked' WHERE project=? AND state='pending'", (project,))
    return development_status(project) if _db is None else {"profile": profile, "revision": expected + 1}


def set_development_all(revisions, profile, confirmed, shared_revision=None, *, _db=None):
    if (confirmed is not True or (profile is not None and profile not in PROFILES)
            or not isinstance(revisions, dict)):
        raise ValueError("Review and confirm the shared access profile locally")
    with (database() if _db is None else contextlib.nullcontext(_db)) as db:
        if _db is None:
            db.execute("BEGIN IMMEDIATE")
        projects = {row["id"] for row in db.execute("SELECT id FROM projects")}
        if not projects or set(revisions) != projects:
            raise ValueError("Project list changed. Reload and review.")
        shared = setting(db, "development_shared", {})
        if shared_revision is not None and shared_revision != shared.get("revision", 0):
            raise ValueError("Shared access changed. Reload and review.")
        overrides = set(shared.get("overrides", []))
        for project in sorted(projects):
            current = development(db, project)
            expected = revisions[project]
            if type(expected) is not int or current["revision"] != expected:
                raise ValueError("Project authorization changed. Reload it before saving.")
            if project not in overrides and current["profile"] != profile:
                put_setting(db, "development_access:" + project, {"profile": profile, "revision": expected + 1})
                db.execute("UPDATE development_approvals SET state='revoked' WHERE project=? AND state='pending'", (project,))
        put_setting(db, "development_shared", {"profile": profile, "overrides": sorted(overrides),
                                               "revision": shared.get("revision", 0) + 1})
    return {project: development_status(project) for project in projects} if _db is None else {}


def terminal_identity(db, project, source, profile=None, legacy=()):
    project_row(db, project)
    record = development(db, project)
    if record["profile"] != "full_development":
        raise ValueError("Enable Full Development Access locally for this project")
    if source == "mcp":
        if profile:
            scoped = setting(db, key(profile), {}).get("projects", {})
            if project not in scoped or "interactive_terminal" not in effective(db, project, scoped[project]):
                raise ValueError("The local tunnel no longer scopes this project")
        elif project not in legacy_projects(db, legacy):
            raise ValueError("The local MCP command does not scope this project")
    return record["revision"]


def mcp_grants(db, project, actor, adjusted=True):
    project_row(db, project)
    if actor.get("job"):
        import adm_autopilot
        job = setting(db, adm_autopilot.KEY, {}).get(actor["job"], {})
        if job.get("state") != "running" or job["project"] != project:
            raise ValueError("This job is over, or it works on another project.")
        return adm_autopilot.operations()
    if actor.get("always"):  # Looked up again at every use, so the owner's switch also stops what is still in the queue.
        import adm_always
        if adm_always.on(db, project):
            try:
                own = mcp_grants(db, project, {key: value for key, value in actor.items() if key != "always"}, adjusted)
            except ValueError:
                own = set()
            return own | adm_always.operations()
    profile = actor.get("profile")
    if profile:
        scopes = setting(db, key(profile), {}).get("projects", {})
        allowed = scopes.get(project)
    else:
        allowed = actor.get("allowed", ()) if project in legacy_projects(db, actor.get("legacy", ())) else None
    if allowed is None:
        raise ValueError("This connection no longer has access to the project")
    granted = effective(db, project, allowed)
    if not adjusted:
        return granted
    import adm_policy
    return adm_policy.adjust(db, project, actor, granted)


def withdraw_rules(db, name, before, after):
    import adm_policy
    adm_policy.withdraw(db, name, before.get("projects", {}), after.get("projects", {}))


def existing(db):
    return {row["id"] for row in db.execute("SELECT id FROM projects")}


def legacy_projects(db, legacy):
    """Explicit --project scopes plus projects those scopes registered remotely (owner-revocable, see adm_host)."""
    registered = setting(db, "mcp_registered", {})
    return (set(legacy) | {project for project, record in registered.items() if record.get("caller") in legacy}) & existing(db)


def authorize_job(db, project, actor, operation):
    if operation not in mcp_grants(db, project, actor):
        raise ValueError("Project authorization for this operation is missing or revoked")
    return {"actor": actor, "operation": operation, "revision": development(db, project)["revision"]}


def check_job(db, project, authorization):
    current = authorize_job(db, project, authorization["actor"], authorization["operation"])
    if current["revision"] != authorization["revision"]:
        raise ValueError("Project authorization changed after the job was queued")


JOB_OPERATIONS = {
    "fetch": "fetch_repository", "build": "start_build", "tests": "run_tests", "preflight": "run_preflight",
    "prepare_workspace": "prepare_project_workspace", "terminal": "start_project_terminal",
    "install_project_node": "install_project_node", "refresh_android_sdk": "refresh_android_sdk",
    "install_android_sdk": "install_android_sdk", "export_artifacts": "export_artifacts",
    "provision_emulators": "provision_emulators", "device_lab": "run_device_lab", "ios_install": "run_assigned_device", "ios_runtime": "run_assigned_device",
    "browser_install": "install_browser_runtime", "browser_lab": "run_browser_lab",
    "web_lab_install":"install_browser_runtime","web_lab":"run_browser_lab",
    "baseline": "capture_ota_baseline", "publish": "publish_ota", "rollback": "rollback_release",
    "rollout": "rollout_release", "reconcile": "reconcile_release", "distribute": "distribute_artifact",
    "classify_ota": "classify_ota", "recover_apk": "recover_artifact",
}
