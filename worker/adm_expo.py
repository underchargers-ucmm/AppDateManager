"""Installed-binary OTA compatibility and recoverable EAS publication."""
import json
import os
import pathlib
import re
import shlex
import time
import uuid

import adm_android as android
from adm_process import Failed
from adm_store import database, encode, project_row

EAS_VERSION = "27.11.0"
HERE = pathlib.Path(__file__).resolve().parent

def require_config(project):
    if project["adapter"] != "expo" or not all(project["ota"][key] for key in ("project", "channel", "environment", "profile")):
        raise ValueError("Set your Expo project ID, build profile, environment and channel")

def profile(settings, name, seen=()):
    if name in seen or len(seen) >= 10:
        raise ValueError("Invalid EAS build profile inheritance")
    current = settings[name]
    parent = current.get("extends")
    return {**(profile(settings, parent, (*seen, name)) if parent else {}), **current}

def check_profile(cwd, project):
    require_config(project)
    ota = project["ota"]
    try:
        current = profile(json.loads((cwd / "eas.json").read_text())["build"], ota["profile"])
    except (KeyError, OSError):
        raise ValueError("The configured EAS profile is missing")
    if current.get("channel") != ota["channel"] or current.get("environment") != ota["environment"]:
        raise ValueError("Configured EAS profile channel or environment changed")

def candidate(runner, cwd, project):
    check_profile(cwd, project)
    cfg = json.loads(runner.text(cwd, ["npx", "--no-install", "expo", "config", "--type", "public", "--json"],
                                 "Resolve Expo application configuration", quiet=True, project_code=True))
    updates = cfg.get("updates", {})
    options = cfg.get("android", {})
    actual = {
        "project": cfg.get("extra", {}).get("eas", {}).get("projectId"),
        "package": options.get("package"),
        "url": updates.get("url"),
    }
    if (actual != {"project": project["ota"]["project"], "package": project["android"]["package"],
                   "url": "https://u.expo.dev/" + project["ota"]["project"]}
            or not actual["package"] or updates.get("enabled") is False
            or updates.get("codeSigningCertificate") or updates.get("disableAntiBrickingMeasures")
            or updates.get("requestHeaders", {}).get("expo-channel-name", project["ota"]["channel"]) != project["ota"]["channel"]
            or options.get("runtimeVersion", cfg.get("runtimeVersion")) != {"policy": "fingerprint"}):
        return None
    info = json.loads(runner.text(cwd, ["npx", "--no-install", "expo-updates", "runtimeversion:resolve",
                                       "--platform", "android"], "Resolve Expo Android native fingerprint", quiet=True, project_code=True))
    runtime = info.get("runtimeVersion")
    if not info.get("fingerprintSources") or not isinstance(runtime, str) or not re.fullmatch(r"[a-f0-9]{40,64}", runtime):
        return None
    return {**actual, "runtime": runtime, "fingerprint": runtime, "channel": project["ota"]["channel"],
            "sha1": project["android"]["sha1"], "sha256": project["android"]["sha256"]}

def classify(runner, cwd, project):
    require_config(project)
    with database() as db:
        row = db.execute("SELECT metadata FROM baselines WHERE project=?", (project["id"],)).fetchone()
        legacy = db.execute("SELECT 1 FROM sqlite_master WHERE name='legacy_jobs'").fetchone()
        if legacy and db.execute("SELECT 1 FROM legacy_jobs WHERE project=? AND kind='ota' AND state IN ('running','uncertain')",
                                 (project.get("legacy_path", project["repo"]),)).fetchone():
            raise ValueError("Resolve the legacy worker's uncertain OTA in Expo before authorizing this project")
    if row is None:
        runner.log("No installed APK baseline is recorded")
        return {"classification": "baseline_required", "reason": "installed_apk_missing", "candidate": None}
    baseline = json.loads(row["metadata"])
    if baseline.get("source") != "adb":
        return {"classification": "baseline_required", "reason": "installed_apk_unverified", "candidate": None}
    actual = candidate(runner, cwd, project)
    if not actual:
        return {"classification": "native_rebuild_required", "reason": "candidate_identity_unverified", "candidate": None}
    mismatches = sorted(key for key, value in actual.items() if baseline.get(key) != value)
    if mismatches:
        runner.log("Installed APK fingerprint or release identity did not match this commit")
        return {"classification": "native_rebuild_required", "reason": "installed_apk_mismatch",
                "mismatches": mismatches, "candidate": actual}
    if not actual["sha1"] or not actual["sha256"]:
        raise ValueError("Pin both trusted Android signing certificate fingerprints before classifying OTA.")
    return {"classification": "ota_compatible", "reason": "installed_apk_verified", "candidate": actual}


def compatible(runner, cwd, project):
    result = classify(runner, cwd, project)
    return result["candidate"] if result["classification"] == "ota_compatible" else None

def eas_cli(runner):
    node = android.tool(runner.env, "node")
    entry = os.environ.get("ADM_EAS_CLI") or android.tool(runner.env, "eas")
    real = pathlib.Path(entry).resolve()
    package = real.parent.parent / "package.json"
    try:
        metadata = json.loads(package.read_text())
    except (OSError, ValueError):
        raise ValueError(f"Install eas-cli@{EAS_VERSION} in the ADM toolchain")
    if metadata.get("name") != "eas-cli" or metadata.get("version") != EAS_VERSION or real.name != "run":
        raise ValueError(f"Install eas-cli@{EAS_VERSION} in the ADM toolchain")
    return node, str(real)

def eas(runner, cwd, env, args, title, *, expected=None, rejection=None):
    node, entry = eas_cli(runner)
    if not env.get("EXPO_TOKEN"):
        raise ValueError("Add the Expo access token in Credentials")
    guard = []
    if expected:
        guard = ["--require", str(HERE / "adm_eas_guard.cjs")]
        env = {**env, "ADM_EXPO_EXPECTED": encode(expected), "ADM_EXPO_REJECTION": str(rejection)}
    raw = runner.text(cwd, [node, *guard, entry, *args, "--non-interactive", "--json"], title, quiet=True, env=env, project_code=True)
    return json.loads(raw)

def channel_branch(runner, cwd, project, env):
    channel = project["ota"]["channel"]
    data = eas(runner, cwd, env, ["channel:view", channel], "Verify live Expo channel mapping")["currentPage"]
    mapping = json.loads(data["branchMapping"])["data"]
    branches = data["updateBranches"]
    if (data.get("name") != channel or data.get("isPaused") or len(mapping) != 1 or len(branches) != 1
            or mapping[0].get("branchMappingLogic") not in ("true", True)
            or mapping[0].get("branchId") != branches[0]["id"]):
        raise ValueError("Expo channel must be active and mapped to a single unconditional branch")
    return branches[0]["name"]

def receipt_from(payload, marker, runtime, branch):
    if not isinstance(payload, list) or len(payload) != 1:
        raise ValueError("Expected one Android update in the remote receipt")
    data = payload[0]
    remote_runtime = data.get("runtimeVersion") or (data.get("runtime") or {}).get("version")
    remote_branch = data["branch"]["name"] if isinstance(data.get("branch"), dict) else data.get("branch")
    if (data.get("platform") != "android" or remote_runtime != runtime or remote_branch != branch
            or data.get("message") != marker):
        raise ValueError("Remote receipt differs from the approved Android publication")
    return str(uuid.UUID(data["group"]))

def export_bundle(runner, cwd, project, env, dist):
    node, entry = eas_cli(runner)
    if not env.get("EXPO_TOKEN"):
        raise ValueError("Add the Expo access token in Credentials")
    fixed = ["env", "-u", "EXPO_TOKEN", "EXPO_NO_DOTENV=1", "NODE_ENV=production",
             "npx", "--no-install", "expo", "export", "--platform", "android", "--output-dir", str(dist)]
    runner.run(cwd, [node, entry, "env:exec", project["ota"]["environment"], shlex.join(fixed),
                     "--non-interactive"], "Export Android bundle with the configured EAS environment", quiet=True, env=env,
               project_code=dist)

def publish(runner, cwd, project, job, expected, env, dist, *, verify_source, original=None):
    ota = project["ota"]
    runtime = expected["runtime"]
    operation, branch = "publish", None
    release_sha = job["sha"] if original is None else original["sha"]
    if original:
        branch = channel_branch(runner, cwd, project, env)
        if (branch != original["branch"] or runtime != original["runtime"] or ota["project"] != original["project_uuid"]
                or ota["channel"] != original["channel"]):
            raise ValueError("The rollback target must match the current project, channel, runtime and branch")
        groups = eas(runner, cwd, env, ["update:list", "--branch", branch, "--platform", "android",
                     "--runtime-version", runtime, "--limit", "1"], "Check active Expo update")["currentPage"]
        if not groups:
            raise Failed("No active Android update for this runtime was found")
        active = str(uuid.UUID(groups[0]["group"]))
        operation = f"rollback:{original['id']}:{active}"
        with database() as db:
            restored = db.execute("""SELECT 1 FROM releases WHERE project=? AND channel=? AND remote_group=?
                                    AND operation LIKE ? AND state='published'""",
                                  (project["id"], ota["channel"], active, f"rollback:{original['id']}:%")).fetchone()
        if active == original["remote_group"] or restored:
            return f"Expo group {active} already serves the requested update"
    with database() as db:
        existing = db.execute("""SELECT state,remote_group FROM releases
            WHERE project_uuid=? AND channel=? AND runtime=? AND sha=? AND operation=?""",
            (ota["project"], ota["channel"], runtime, release_sha, operation)).fetchone()
        if existing:
            if existing["state"] == "published":
                return f"Existing Expo group {existing['remote_group']}"
            raise Failed("A matching Expo publication needs reconciliation")
        if db.execute("SELECT 1 FROM releases WHERE project_uuid=? AND channel=? AND state IN ('submitting','uncertain')",
                      (ota["project"], ota["channel"])).fetchone():
            raise Failed("Reconcile the earlier publication before sending another update")
    if original is None:
        export_bundle(runner, cwd, project, env, dist)
        verify_source()
        branch = channel_branch(runner, cwd, project, env)
    marker = f"ADM {release_sha} {uuid.uuid4().hex}"
    flags = ["--platform", "android", "--message", marker]
    if original:
        old = eas(runner, cwd, env, ["update:view", original["remote_group"]], "Verify rollback source receipt")
        if receipt_from(old, original["marker"], runtime, branch) != original["remote_group"]:
            raise ValueError("The selected Expo group did not match its stored receipt")
        args = ["update:republish", "--group", original["remote_group"], "--destination-branch", branch, *flags]
    else:
        args = ["update", "--branch", branch, "--environment", ota["environment"], *flags,
                "--skip-bundler", "--input-dir", str(dist)]
        if ota["rollout"] < 100:
            args += ["--rollout-percentage", str(ota["rollout"])]
    runner.check()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = project_row(db, project["id"])
        fields = ("repo", "branch", "directory", "adapter", "env", "commands", "android", "ota")
        if (any(project[field] != current[field] for field in fields)
                or (job["kind"] == "auto" and not (current["auto"] and current["ota"]["auto"]))):
            raise Failed("Project release configuration changed after this job was queued")
        updated = db.execute("UPDATE jobs SET state='publishing' WHERE id=? AND cancel=0", (job["id"],))
        if updated.rowcount != 1:
            raise Failed("Publication cancelled before submission")
        release = db.execute("""INSERT INTO releases(project,job,project_uuid,channel,branch,runtime,sha,operation,marker,state,created)
            VALUES(?,?,?,?,?,?,?,?,?,'submitting',?)""",
            (project["id"], job["id"], ota["project"], ota["channel"], branch, runtime,
             release_sha, operation, marker, time.time())).lastrowid
    rejection = dist.parent / "runtime-rejected"
    try:
        response = eas(runner, cwd, env, args, "Submit Expo rollback" if original else "Submit Expo update",
                       expected=None if original else expected, rejection=rejection)
    except Failed:
        if rejection.is_file() and rejection.read_text() == "runtime-rejected":
            with database() as db:
                db.execute("DELETE FROM releases WHERE id=? AND state='submitting'", (release,))
                db.execute("UPDATE jobs SET state='running' WHERE id=?", (job["id"],))
            raise Failed("EAS did not resolve the verified installed runtime. No update group was created.")
        raise
    # Republish returns the raw update mutation objects. A separate lookup
    # validates the normalized record and the unique publication marker.
    if original and isinstance(response, list) and len(response) == 1 and response[0].get("group"):
        group = str(uuid.UUID(response[0]["group"]))
        response = eas(runner, cwd, env, ["update:view", group], "Verify rollback receipt")
    group = receipt_from(response, marker, runtime, branch)
    with database() as db:
        db.execute("UPDATE releases SET state='published',remote_group=? WHERE id=?", (group, release))
        db.execute("UPDATE jobs SET state='success',detail=?,finished=? WHERE id=?",
                   (f"Expo group {group}", time.time(), job["id"]))
    return f"Expo group {group}"

def reconcile(runner, cwd, project, release, env, supplied_group):
    require_config(project)
    if release["project_uuid"] != project["ota"]["project"]:
        raise ValueError("Restore the original Expo project configuration before reconciliation")
    if supplied_group:
        candidates = [str(uuid.UUID(supplied_group))]
    else:
        candidates = []
        for offset in range(0, 200, 20):
            page = eas(runner, cwd, env, ["update:list", "--branch", release["branch"], "--platform", "android",
                       "--runtime-version", release["runtime"], "--limit", "20", "--offset", str(offset)],
                       "Search Expo for the publication marker")["currentPage"]
            candidates.extend(row["group"] for row in page if row["message"].endswith(release["marker"]))
            if len(page) < 20:
                break
    if len(candidates) != 1:
        raise Failed(f"No unambiguous Expo receipt was found. Verify marker {release['marker']} in Expo and supply a group UUID.")
    update = eas(runner, cwd, env, ["update:view", candidates[0]], "Recover the Expo release receipt")
    group = receipt_from(update, release["marker"], release["runtime"], release["branch"])
    with database() as db:
        db.execute("UPDATE releases SET state='published',remote_group=? WHERE id=?", (group, release["id"]))
        db.execute("UPDATE jobs SET state='success',detail=?,finished=? WHERE id=?",
                   (f"Recovered Expo group {group}", time.time(), release["job"]))
    return f"Recovered Expo group {group}"


def advance_rollout(runner, cwd, project, release, env, target):
    check_profile(cwd, project)
    if release["project_uuid"] != project["ota"]["project"] or release["channel"] != project["ota"]["channel"]:
        raise ValueError("The release target changed since publication")
    branch = channel_branch(runner, cwd, project, env)
    if release["branch"] != branch:
        raise ValueError("The Expo channel no longer points to the recorded branch")
    group = release["remote_group"]
    current = eas(runner, cwd, env, ["update:view", group], "Verify the rollout group")
    receipt_from(current, release["marker"], release["runtime"], branch)
    groups = eas(runner, cwd, env, ["update:list", "--branch", branch, "--platform", "android",
                 "--runtime-version", release["runtime"], "--limit", "1"], "Read the active rollout")["currentPage"]
    if not groups or groups[0]["group"] != group:
        raise ValueError("The selected update is no longer active for this Android runtime")
    previous = groups[0].get("rolloutPercentage")
    if previous is None or target < previous:
        raise ValueError("A rollout can only advance an active staged update")
    if target > previous:
        eas(runner, cwd, env, ["update:edit", group, "--rollout-percentage", str(target)], "Advance Expo staged rollout")
        groups = eas(runner, cwd, env, ["update:list", "--branch", branch, "--platform", "android",
                     "--runtime-version", release["runtime"], "--limit", "1"], "Verify rollout percentage")["currentPage"]
        if not groups or groups[0]["group"] != group or groups[0].get("rolloutPercentage") != target:
            raise Failed("The rollout percentage could not be confirmed. Check Expo before retrying.")
    return f"Expo group {group} is at {target}% rollout"
