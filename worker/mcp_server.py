#!/usr/bin/env python3
"""ADM's local stdio MCP bridge. Writes require a granted tool and project ID."""
import argparse
import base64
import os
import pathlib
import plistlib

from mcp.server.fastmcp import FastMCP, Image

from adm_store import database, project_row
from adm_worker import call, configured_env, worker_active
import adm_android
import adm_remote

mcp = FastMCP("AppDateManager")
WRITES = {"fetch_repository", "run_tests", "start_build", "cancel_build", "publish_ota", "rollback_release", "run_device_lab", "update_project_release_config", "verify_project_signing", "control_adm_ui"}
ALLOWED = set()
PROJECTS = set()

def bundled_version():
    info = pathlib.Path(__file__).resolve().parents[2] / "Info.plist"
    if not info.is_file():
        return None
    with info.open("rb") as stream:
        return plistlib.load(stream).get("CFBundleShortVersionString")

START_VERSION = bundled_version()

def grant(tool, project):
    if bundled_version() != START_VERSION:
        raise ValueError("ADM was updated. Restart the configured MCP tunnel service before writing.")
    if tool not in ALLOWED or project not in PROJECTS:
        raise ValueError("Start this stdio server with the explicit tool grant and exact project ID")

def current(project):
    with database() as db:
        return project_row(db, project)

def public(project):
    return {key: project[key] for key in ("id", "name", "repo", "branch", "adapter", "auto", "remote_sha", "poll_error")}

@mcp.tool()
def list_projects() -> list[dict]:
    """List configured projects and their last observed commits."""
    with database() as db:
        return [public(project_row(db, row["id"])) for row in db.execute("SELECT id FROM projects ORDER BY rowid")]

@mcp.tool()
def get_project(project: str) -> dict:
    """Get branch, adapter and permitted release target metadata for a project."""
    row = current(project)
    return {**public(row), "package": row["android"]["package"], "channel": row["ota"]["channel"]}

@mcp.tool()
def fetch_repository(project: str) -> int:
    """Queue a fetch of the configured branch without checking out or building."""
    grant("fetch_repository", project)
    return call("queue", {"project": project, "kind": "fetch"})

@mcp.tool()
def detect_changes(project: str) -> dict:
    """Compare the last fetched branch head with the last successful build or update."""
    row = current(project)
    with database() as db:
        job = db.execute("""SELECT sha FROM jobs WHERE project=? AND sha IS NOT NULL AND state='success'
                         AND kind IN ('build','publish','auto') ORDER BY finished DESC LIMIT 1""", (project,)).fetchone()
    accepted = job["sha"] if job else None
    return {"last_fetched": row["remote_sha"], "last_accepted": accepted,
            "changed": row["remote_sha"] != accepted if row["remote_sha"] else None}

@mcp.tool()
def run_tests(project: str, sha: str | None = None) -> int:
    """Queue the configured validation pipeline against an exact or newly fetched commit."""
    grant("run_tests", project)
    return call("queue", {"project": project, "kind": "tests", "sha": sha})

@mcp.tool()
def start_build(project: str, sha: str | None = None, format: str = "apk") -> int:
    """Queue a local build using only the stored project configuration."""
    grant("start_build", project)
    return call("queue", {"project": project, "kind": "build", "sha": sha, "format": format})

@mcp.tool()
def cancel_build(job: int) -> bool:
    """Cancel authorised queued or running work before release submission."""
    status = get_build_status(job)
    grant("cancel_build", status["project"])
    return call("cancel", {"id": job})

@mcp.tool()
def get_build_status(job: int) -> dict:
    """Read durable state for an individual job."""
    with database() as db:
        row = db.execute("SELECT id,project,kind,sha,state,detail,attempt,queued,started,finished FROM jobs WHERE id=?", (job,)).fetchone()
    if row is None:
        raise ValueError("Job not found")
    return dict(row)

@mcp.tool()
def get_build_logs(job: int, after: int = 0) -> list[dict]:
    """Read the next page of redacted log entries after the supplied cursor."""
    return call("logs", {"id": job, "after": after})

@mcp.tool()
def list_artifacts(project: str) -> list[dict]:
    """List recorded local artifacts and their checksums."""
    with database() as db:
        return [dict(row) for row in db.execute("""SELECT id,job,kind,path,sha256 FROM artifacts
                WHERE project=? ORDER BY id DESC LIMIT 100""", (project,))]

@mcp.tool()
def get_release_history(project: str) -> list[dict]:
    """Read the latest local Expo release receipts, including unresolved publications."""
    with database() as db:
        return [dict(row) for row in db.execute("""SELECT id,job,channel,branch,runtime,sha,operation,state,remote_group,marker,created
                FROM releases WHERE project=? ORDER BY id DESC LIMIT 100""", (project,))]

@mcp.tool()
def publish_ota(project: str, sha: str, channel: str, approved: bool = False) -> int:
    """Queue Android OTA for an explicitly approved commit and channel."""
    grant("publish_ota", project)
    return call("queue", {"project": project, "kind": "publish", "sha": sha, "channel": channel, "approved": approved})

@mcp.tool()
def rollback_release(project: str, release: int, sha: str, channel: str, approved: bool = False) -> int:
    """Queue republishing a previously verified Android group for the approved target."""
    grant("rollback_release", project)
    return call("queue", {"project": project, "kind": "rollback", "sha": sha, "channel": channel,
                          "release": release, "approved": approved})

def scoped(project):
    if bundled_version() != START_VERSION:
        raise ValueError("ADM was updated. Restart the configured MCP tunnel service.")
    if project not in PROJECTS:
        raise ValueError("Start this stdio server with the exact project ID")


@mcp.tool()
def get_adm_capabilities() -> dict:
    """Report this MCP process version and explicit local operation grants."""
    return {"protocol_revision": 3, "bundle_version": START_VERSION,
            "installed_version": bundled_version(), "restart_required": bundled_version() != START_VERSION,
            "granted_operations": sorted(ALLOWED), "granted_projects": sorted(PROJECTS),
            "capabilities": ["release_config", "credential_status", "signing_preflight", "system_diagnostics", "device_lab", "adm_ui_control", "build_log_search"]}


@mcp.tool()
def get_project_release_config(project: str) -> dict:
    """Read scoped release settings, public certificate pins, and registered credential names only."""
    scoped(project)
    return adm_remote.get_release_config(project)


@mcp.tool()
def update_project_release_config(project: str, expected_revision: str, patch: dict, approved: bool = False) -> dict:
    """Patch only initial Android package/pins, monotonic version floor and typed production package/version variables. Requires exact revision and explicit approval. No command, repository, signing path, secret, backend or OTA authorization edits."""
    grant("update_project_release_config", project)
    return adm_remote.update_release_config(project, expected_revision, patch, approved)


@mcp.tool()
def get_credential_status(project: str) -> dict:
    """Report whether managed credentials are registered. Never return or read their values."""
    scoped(project)
    with database() as db:
        return adm_remote.credential_status(db, project)


@mcp.tool()
def verify_project_signing(project: str) -> dict:
    """Run bounded local keystore and private-key access preflight. Returns sanitized status only, not passwords, key material or subprocess output."""
    grant("verify_project_signing", project)
    return call("device_lab_signing", {"project": project})


@mcp.tool()
def get_system_diagnostics(project: str) -> dict:
    """Read scoped queue state and local tool availability; no raw environment, logs, device serials or secrets."""
    scoped(project)
    env = configured_env(current(project)["env"])
    names = ("git", "node", "npm", "java", "javac", "keytool", "adb", "apksigner", "apkanalyzer", "emulator", "maestro", "eas")
    return {**adm_remote.queue_status(project), "worker_running": worker_active(),
            "tools": {name: bool(adm_android.tool(env, name, required=False)) for name in names},
            "bundle_version": START_VERSION}


@mcp.tool()
def get_device_lab(project: str) -> dict:
    """Read Android verification and assigned test device status for a scoped project."""
    scoped(project)
    result = call("device_lab_inventory", {"project": project})
    pair = result.get("pair") or {}
    assigned = {row["serial"] for row in pair.values()}
    return {"pair": pair, "devices": [row for row in result["devices"] if row["serial"] in assigned],
            "verification": result["verification"], "enabled": result["enabled"],
            "network_recovery": result["network_recovery"], "artifacts": result["artifacts"], "runs": result["runs"]}

@mcp.tool()
def run_device_lab(project: str, steps: list[dict], artifact: int | None = None, approved: bool = False) -> int:
    """Queue 1–60 typed steps on dedicated, locally authorized Client/Tasker devices. No arbitrary ADB commands. Steps use role and action; boot/stop/wait/online need no APK. Others require a recorded verified APK. Supported actions: install, launch, screenshot, find/tap_view (selector), tap (x,y), swipe (x,y,x2,y2,duration_ms), text (synthetic text only), back, wait (seconds), gps (latitude,longitude), permission (permission,granted), offline/online, crashes, maestro. Emulator simulation is not physical-device acceptance."""
    grant("run_device_lab", project)
    return call("queue", {"project": project, "kind": "device_lab", "steps": steps, "artifact": artifact, "approved": approved})

@mcp.tool()
def get_device_lab_result(project: str, job: int) -> dict:
    """Read scoped Device Lab step results and evidence identifiers, without exposing unrelated device data."""
    grant("run_device_lab", project)
    return call("device_lab_result", {"project": project, "job": job})

@mcp.tool()
def get_device_lab_screenshot(project: str, job: int, artifact: int) -> Image:
    """Return an explicitly captured test-app screenshot from an authorized Device Lab run."""
    grant("run_device_lab", project)
    data = call("device_lab_screen", {"project": project, "job": job, "artifact": artifact})
    return Image(data=base64.b64decode(data, validate=True), format="png")

@mcp.tool()
def get_adm_ui_status(project: str) -> dict:
    """Read authorized ADM desktop bridge status, current safe page and last operation receipt."""
    grant("control_adm_ui", project)
    return call("ui_control_status", {"project": project})


@mcp.tool()
def control_adm_ui(project: str, operation: str, value: str) -> dict:
    """Navigate the locally authorized ADM desktop or type into its loaded-log search.
    Operations: navigate (Dashboard, Projects, Build Queue, Live Logs, Build History,
    Artifacts, Device Lab, Environment), log_filter (non-sensitive search text).
    Does not expose credentials, shell, production actions or arbitrary OS input.
    Poll get_adm_ui_status to confirm the UI accepted the operation.
    """
    grant("control_adm_ui", project)
    return call("ui_control_submit", {"project": project, "operation": operation, "value": value})


@mcp.tool()
def search_build_logs(project: str, job: int, query: str, after: int = 0, limit: int = 100) -> list[dict]:
    """Search persisted redacted logs for a literal term in an authorized project's job."""
    scoped(project)
    if not isinstance(query, str) or not 1 <= len(query) <= 120:
        raise ValueError("Enter a search term of 1–120 characters")
    if type(limit) is not int or not 1 <= limit <= 200 or type(after) is not int or after < 0:
        raise ValueError("Invalid result limit or cursor")
    with database() as db:
        if not db.execute("SELECT 1 FROM jobs WHERE id=? AND project=?", (job, project)).fetchone():
            raise ValueError("Job not found in authorized project")
        return [dict(row) for row in db.execute(
            "SELECT id,message FROM logs WHERE job=? AND id>? AND instr(lower(message),lower(?))>0 ORDER BY id LIMIT ?",
            (job, after, query, limit))]


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow", choices=sorted(WRITES), action="append", default=[])
    parser.add_argument("--project", action="append", default=[])
    args = parser.parse_args()
    if args.allow and not args.project:
        parser.error("mutating tool grants require --project PROJECT_ID")
    ALLOWED.update(args.allow)
    for project in args.project:
        current(project)
        PROJECTS.add(project)
    mcp.run(transport="stdio")

if __name__ == "__main__":
    main()
