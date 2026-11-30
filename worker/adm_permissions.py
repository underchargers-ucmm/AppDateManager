"""Local permission profiles for the ADM MCP server and Homebrew tunnel."""
import fcntl
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import time

from adm_store import ROOT, database, project_row, put_setting, setting

PROTOCOL = 5
ROUTINE = frozenset({
    "fetch_repository", "run_tests", "start_build", "cancel_build", "retry_build", "run_preflight",
    "verify_project_signing", "run_device_lab", "provision_emulators", "control_adm_ui", "export_artifacts", "refresh_android_sdk",
    "prepare_project_workspace", "read_regression_guard", "read_cloud_context", "read_browser_lab",
})
APPROVAL = frozenset({
    "publish_ota", "rollback_release", "update_project_release_config", "rollout_release", "distribute_artifact",
    "reconcile_release", "capture_ota_baseline", "remove_test_media", "install_project_node", "install_android_sdk",
    "update_project_environment", "read_project_files", "write_project_file", "start_project_terminal", "write_regression_guard", "queue_cloud_metadata", "sync_cloud_metadata", "coordinate_cloud_lease", "install_browser_runtime", "run_browser_lab", "view_device_live_frames", "verify_retained_oauth_session", "manage_device_video",
})
OPERATIONS = ROUTINE | APPROVAL
PREFIXES = {"homebrew-arm": pathlib.Path("/opt/homebrew"), "homebrew-intel": pathlib.Path("/usr/local")}
PROFILE = re.compile(r"[a-z][a-z0-9-]{0,47}")
CLI_FLAG = re.compile(r"(?<!\S)--(allow|project) ([A-Za-z0-9_-]+)(?=[\s'\x22]|$)")
SERVICE = "openai/tools/tunnel-client"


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
            policy = {project: sorted(ROUTINE | (set(existing.get(project, [])) & APPROVAL)) for project in selected}
        if not isinstance(policy, dict) or len(policy) > 200:
            raise ValueError("Choose the projects and operations to authorize")
        for project, operations in policy.items():
            project_row(db, project)
            if not isinstance(operations, list) or any(not isinstance(op, str) or op not in OPERATIONS for op in operations):
                raise ValueError("Choose supported operation grants")
        current = {"revision": expected + 1, "projects": {p: sorted(set(v)) for p, v in policy.items()},
                   "known_operations": sorted(OPERATIONS)}
        put_setting(db, key(name), current)
        return current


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
    if sys.platform != "darwin":
        return False
    try:
        result = subprocess.run(["/bin/launchctl", "print", f"gui/{os.getuid()}/homebrew.mxcl.tunnel-client"],
                                capture_output=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and bool(re.search(rb"(?m)^\s*state = running\s*$", result.stdout))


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
    effective = policy.get("projects", {p: attach["legacy_operations"] for p in attach["legacy_projects"]})
    known = policy.get("known_operations", attach["legacy_operations"])
    return {**attach, **policy, "revision": policy.get("revision", 0),
            "routine": sorted(ROUTINE), "approval": sorted(APPROVAL),
            "new_operations": sorted(OPERATIONS - set(known)),
            "new_routine": sorted(ROUTINE - set(known)),
            "new_approval": sorted(APPROVAL - set(known)),
            "project_diagnostics": {p: operation_diagnostics(ops, known) for p, ops in effective.items()},
            "service_running": service_running(), "last_mcp_response": recent,
            "verified_since_restart": bool(recent and recent["at"] >= updated and recent["protocol"] == PROTOCOL and updated)}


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
