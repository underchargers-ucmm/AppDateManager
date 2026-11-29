#!/usr/bin/env python3
"""The single local scheduler and execution engine for AppDateManager."""
import argparse
import base64
import fcntl
import hashlib
import json
import os
import pathlib
import plistlib
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import zipfile

import adm_adapters as adapters
import adm_android as android
import adm_expo as expo
import adm_keychain as keychain
from adm_process import Cancelled, Failed, Runner
from adm_store import (ACTIVE, APP_ID, ENV, ROOT, SHA, contained, database, digest_file, encode,
                       integer, project_row, put_setting, queue, save_project, setting)

HERE = pathlib.Path(__file__).resolve().parent
LABEL = APP_ID + ".worker"
STOP = False

def configured_env(extra=None):
    prefixes = [str(pathlib.Path.home() / ".cargo/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    env = {key: value for key, value in os.environ.items()
           if key in {"HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "LANG", "LC_ALL", "JAVA_HOME", "ANDROID_HOME",
                      "ANDROID_SDK_ROOT", "ANDROID_AVD_HOME", "GRADLE_USER_HOME", "SSH_AUTH_SOCK", "SSL_CERT_FILE"}}
    env["PATH"] = os.pathsep.join([env.get("PATH", os.defpath), *prefixes])
    env.update(CI="1", GIT_TERMINAL_PROMPT="0", PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
    return android.environment({**env, **(extra or {})})

def secrets_for(runner, project, wanted=None):
    with database() as db:
        names = [row["name"] for row in db.execute("SELECT name FROM credentials WHERE project=?", (project["id"],))]
    names = [name for name in names if name in wanted] if wanted else [name for name in names if name not in {"EXPO_TOKEN", "GITHUB_TOKEN"}]
    result = {}
    for name in names:
        value = keychain.get(project["id"], name)
        result[name] = value
        runner.add_secret(value)
    return result

def git_credentials(runner, project):
    result = {}
    if project["repo"].startswith("https://github.com/"):
        token = secrets_for(runner, project, {"GITHUB_TOKEN"}).get("GITHUB_TOKEN")
        if token:
            header = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            runner.add_secret(header)
            result = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                      "GIT_CONFIG_VALUE_0": f"Authorization: Basic {header}"}
    return result

def git(runner, cwd, args, label, env=None):
    return runner.text(cwd, ["git", "-c", "core.hooksPath=/dev/null", *args], label, env=env, quiet=True)

def workspace(runner, project, job):
    root = ROOT / "workspaces" / project["id"]
    cache_key = hashlib.sha256(project["repo"].encode()).hexdigest()[:20]
    checkout = root / cache_key
    checkout.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not (checkout / ".git").is_dir():
        git(runner, checkout, ["init", "--quiet"], "Initialize ADM checkout")
    credentials = git_credentials(runner, project)
    branch_ref = "refs/heads/" + project["branch"]
    sha = job["sha"]
    if sha:
        try:
            git(runner, checkout, ["cat-file", "-e", sha + "^{commit}"], "Locate pinned commit")
        except Failed:
            git(runner, checkout, ["fetch", "--no-tags", "--depth=1", "--", project["repo"], sha],
                "Fetch pinned commit", credentials)
    else:
        git(runner, checkout, ["check-ref-format", branch_ref], "Validate tracked branch")
        git(runner, checkout, ["fetch", "--no-tags", "--depth=1", "--", project["repo"], "+" + branch_ref + ":refs/adm/head"],
            f"Fetch {project['branch']} from configured repository", credentials)
        sha = git(runner, checkout, ["rev-parse", "refs/adm/head^{commit}"], "Resolve immutable remote commit")
    if not SHA.fullmatch(sha):
        raise ValueError("Repository did not return a full commit SHA")
    git(runner, checkout, ["update-ref", "refs/adm/commits/" + sha, sha], "Retain pinned commit")
    if not job["sha"]:
        with database() as db:
            try:
                db.execute("UPDATE jobs SET sha=? WHERE id=?", (sha, job["id"]))
            except sqlite3.IntegrityError:
                return checkout, None
            db.execute("UPDATE projects SET remote_sha=?,poll_error=NULL WHERE id=? AND json_extract(config,'$.repo')=? AND json_extract(config,'$.branch')=?",
                       (sha, project["id"], project["repo"], project["branch"]))
    if job["kind"] != "fetch":
        git(runner, checkout, ["checkout", "--force", "--detach", sha], "Check out pinned commit")
        git(runner, checkout, ["clean", "-fd"], "Clean untracked job outputs")
        if git(runner, checkout, ["rev-parse", "HEAD"], "Verify exact working commit") != sha:
            raise Failed("Working checkout changed unexpectedly")
    return checkout, sha

def clean_tracked(runner, checkout, sha):
    result = git(runner, checkout, ["status", "--porcelain", "--untracked-files=no"], "Verify tracked inputs")
    if result or git(runner, checkout, ["rev-parse", "HEAD"], "Verify the pinned commit") != sha:
        raise Failed("A pipeline command changed the pinned commit or tracked build inputs")

def command_dir(checkout, project):
    directory = contained(checkout, project["directory"])
    if not directory.is_dir():
        raise ValueError("Configured application directory does not exist at this commit")
    return directory

def prepare(runner, checkout, cwd, project):
    command = project["commands"]["prepare"]
    if not command:
        return
    stamp = checkout / ".git/adm-prepare"
    key = None
    if project["cache_prepare"] and command == ["npm", "ci"]:
        names = git(runner, checkout, ["ls-files", "-z"], "Inspect dependency cache inputs").split("\0")
        files = [contained(checkout, name) for name in names if pathlib.Path(name).name in
                 {"package.json", "package-lock.json", ".npmrc", "npm-shrinkwrap.json"}]
        lockfiles = [path for path in files if path.name in {"package-lock.json", "npm-shrinkwrap.json"}]
        if lockfiles and all('"file:' not in path.read_text() for path in files):
            node = runner.text(cwd, ["node", "--version"], "Detect Node cache version")
            npm = runner.text(cwd, ["npm", "--version"], "Detect npm cache version")
            with database() as db:
                credentials = [list(row) for row in db.execute(
                    "SELECT name,updated FROM credentials WHERE project=? ORDER BY name", (project["id"],))]
            values = [node, npm, encode(credentials), encode(project["env"]), project["directory"],
                      *[str(path.relative_to(checkout)) + ":" + digest_file(path) for path in files]]
            key = hashlib.sha256("\0".join(values).encode()).hexdigest()
            if (stamp.is_file() and stamp.read_text() == key
                    and any((parent / "node_modules/.package-lock.json").is_file() for parent in (cwd, checkout))):
                runner.log("Reusing installed npm dependencies")
                return
    stamp.unlink(missing_ok=True)
    runner.run(cwd, command, "Prepare project dependencies")
    if key:
        stamp.write_text(key)

def run_tests(runner, checkout, cwd, project, sha):
    steps = ("unit", "integration", "ui")
    commands = project["commands"]
    if not any(commands[key] for key in steps):
        raise ValueError("Configure at least one required test command before running a pipeline")
    for key in steps:
        if not commands[key]:
            continue
        runner.run(cwd, commands[key], f"Run {key} validation")
    clean_tracked(runner, checkout, sha)

class ConfigurationBlocked(ValueError):
    """Deterministic preflight failure; changing inputs is required before retry."""


def expo_config_preflight(runner, cwd, project):
    # Resolve the actual trusted checkout's config with the same environment as
    # prebuild. Never emit the resolved config or its environment to logs.
    if project["adapter"] != "expo" or project["commands"]["build"]:
        return
    try:
        config = json.loads(runner.text(
            cwd, ["npx", "--no-install", "expo", "config", "--type", "public", "--json"],
            "Preflight Expo application configuration", quiet=True))
    except (Failed, ValueError) as error:
        raise ConfigurationBlocked(
            "Expo configuration preflight failed. Review required project environment variables, "
            "credential registration, backend identity, and Expo profile before retrying."
        ) from error
    if not isinstance(config, dict):
        raise ConfigurationBlocked("Expo configuration must resolve to an object.")
    expected = project["android"]["package"]
    if expected and config.get("android", {}).get("package") != expected:
        raise ConfigurationBlocked("Expo Android package differs from the configured release identity.")
    runner.log("Expo configuration preflight passed (configuration values omitted)")


def prepare_android(runner, checkout, cwd, project, sha):
    if runner.env.get("ANDROID_HOME") and runner.env.get("ANDROID_SDK_ROOT") not in (None, runner.env["ANDROID_HOME"]):
        raise ValueError("ANDROID_HOME and ANDROID_SDK_ROOT point to different installations")
    for name in ("javac", "apksigner", "apkanalyzer"):
        android.tool(runner.env, name)
    runner.run(cwd, [android.tool(runner.env, "javac"), "-version"], "Validate Android build JDK")
    if project["adapter"] in ("expo", "react-native"):
        runner.run(cwd, [android.tool(runner.env, "node"), "--version"], "Validate Node for Android bundling")
    android.check_keystore(runner, project["android"], cwd)
    if project["adapter"] == "expo" and not project["commands"]["build"]:
        native = contained(cwd, "android")
        native_rel = str(native.relative_to(checkout))
        tracked = git(runner, checkout, ["ls-files", "--", native_rel], "Detect Expo native workflow")
        if not tracked:
            # Keep the same project identifiers and dependencies. Clean only the
            # generated native tree in the ADM checkout when inputs change.
            runtime = None
            try:
                runtime = expo.candidate(runner, cwd, project)
            except (Failed, ValueError):
                if project["ota"]["auto"]:
                    raise
            stamp = checkout / ".git/adm-native"
            fingerprint = runtime["runtime"] if runtime else None
            if fingerprint and stamp.is_file() and stamp.read_text() == fingerprint and (native / "gradlew").is_file():
                runner.log("Reusing Expo Android native project")
            else:
                runner.run(cwd, ["npx", "--no-install", "expo", "prebuild", "--clean", "--platform", "android", "--no-install"],
                           "Generate Android project with the existing Expo configuration")
                stamp.write_text(fingerprint or "")
        if project["ota"]["channel"]:
            # Expo CNG does not set the EAS build channel on local Gradle builds.
            # Set only the new build's channel, leaving tracked project sources intact.
            if tracked:
                runner.log("Tracked Android project must provide its own Expo Updates channel")
            else:
                set_generated_channel(native, project["ota"]["channel"])
    clean_tracked(runner, checkout, sha)

def set_generated_channel(native, channel):
    import xml.etree.ElementTree as ET
    path = native / "app/src/main/AndroidManifest.xml"
    tree = ET.parse(path)
    app = tree.find("application")
    if app is None:
        raise ValueError("Generated Android manifest has no application")
    name = "expo.modules.updates.UPDATES_CONFIGURATION_REQUEST_HEADERS_KEY"
    item = next((item for item in app.findall("meta-data") if item.get(android.ATTR + "name") == name), None)
    if item is None:
        item = ET.SubElement(app, "meta-data", {android.ATTR + "name": name})
    headers = json.loads(item.get(android.ATTR + "value", "{}"))
    if "expo-channel-name" in headers and headers["expo-channel-name"] != channel:
        raise ValueError("Generated Android manifest already uses a different Expo channel")
    if headers.get("expo-channel-name") == channel:
        return
    item.set(android.ATTR + "value", encode({**headers, "expo-channel-name": channel}))
    ET.register_namespace("android", android.ATTR[1:-1])
    ET.register_namespace("tools", "http://schemas.android.com/tools")
    tree.write(path, encoding="utf-8", xml_declaration=True)

def version_guard(db, project, sha, records):
    for info in records:
        if not info.get("version_code"):
            continue
        maximum = project["android"]["version_floor"]
        for row in db.execute("""SELECT a.metadata,j.sha FROM artifacts a JOIN jobs j ON a.job=j.id
                                WHERE a.kind IN ('apk','aab') AND j.sha IS NOT NULL"""):
            old = json.loads(row["metadata"])
            if any(info[key] != old.get(key) for key in ("package", "sha256")):
                continue
            old_version = old["version_code"]
            if row["sha"] != sha and old_version == info["version_code"]:
                raise ValueError("This version code was already used for another commit")
            maximum = max(maximum, old_version)
        for row in db.execute("SELECT metadata FROM baselines"):
            installed = json.loads(row["metadata"])
            if installed.get("package") == info["package"] and installed.get("sha256") == info["sha256"]:
                maximum = max(maximum, installed["version_code"] + 1)
        if info["version_code"] < maximum:
            raise ValueError(f"Android version code must be at least {maximum}")

def archive_tree(source, destination):
    blocked = {".git", ".env", "gradle.properties", "local.properties"}
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for child in sorted(source.rglob("*")):
            if (child.is_symlink() or not child.is_relative_to(source)
                    or any(part in blocked or part.startswith(".env.") for part in child.relative_to(source).parts)
                    or child.suffix.lower() in (".keystore", ".jks", ".p12", ".pem", ".key")):
                raise ValueError("Artifact directory contains a symlink or credential file")
            if child.is_file():
                archive.write(child, child.relative_to(source))

def record_artifact(db, job, path, kind, metadata):
    db.execute("INSERT INTO artifacts(job,project,kind,path,sha256,metadata) VALUES(?,?,?,?,?,?)",
               (job["id"], job["project"], kind, str(path), digest_file(path), encode(metadata)))

def build(runner, checkout, cwd, project, job, kind, work, *, validate_only=False, expected=None):
    is_android = project["adapter"] in adapters.ANDROID
    previous = runner.env
    runner.env = {**previous, **secrets_for(runner, project, {"ADM_STORE_PASSWORD", "ADM_KEY_PASSWORD"})}
    if is_android:
        prepare_android(runner, checkout, cwd, project, job["sha"])
    output_dir, command, outputs = adapters.build_plan(runner, checkout, cwd, project, kind)
    paths = [checkout / output for output in outputs]
    for path in paths:
        if path.resolve() != path:
            raise ValueError("Artifact output paths cannot use symlinks")
    for raw, path in zip(outputs, paths):
        if path.is_file():
            path.unlink()
        elif path.is_dir():
            if git(runner, checkout, ["ls-files", "--", raw], "Check artifact output directory"):
                raise ValueError("Generated artifact directory must not contain tracked files")
            shutil.rmtree(path)
    runner.run(output_dir, command, "Compile local " + ("Android " + kind.upper() if is_android else "artifact"))
    runner.env = previous
    clean_tracked(runner, checkout, job["sha"])
    artifacts = []
    for path in paths:
        runner.check()
        if not path.exists() or path.resolve() != path:
            raise Failed("Configured artifact was not generated")
        if path.suffix.lower() in (".jks", ".keystore", ".p12", ".pem", ".key") or path.name.startswith(".env"):
            raise ValueError("Credential files cannot be collected as artifacts")
        artifact_kind = path.suffix.lstrip(".") if path.suffix in (".apk", ".aab") else "file"
        if artifact_kind in ("apk", "aab"):
            info, _ = android.inspect(runner, cwd, path, project["android"])
        else:
            info = {}
        dest = work / (str(len(artifacts) + 1) + "-" + path.name)
        if path.is_dir():
            dest = dest.with_suffix(".zip")
            archive_tree(path, dest)
        else:
            shutil.copyfile(path, dest)
        artifacts.append((dest, artifact_kind, info))
    installable = next((path for path, output_kind, _ in artifacts if output_kind == "apk"), None)
    if is_android and not any(output_kind == kind for _, output_kind, _ in artifacts):
        raise Failed("Expected signed Android artifact wasn't generated")
    if is_android and project["android"]["maestro"]:
        if not installable:
            raise Failed("Maestro is required. Build both a signed APK and AAB in the same pipeline or select APK.")
        if expected:
            binary = android.expo_apk(runner, cwd, installable, project)
            if any(binary.get(key) != value for key, value in expected.items()):
                raise Failed("The Maestro APK does not match the installed Expo release runtime")
        test_reports(runner, checkout, project, job, installable)
    if validate_only:
        for path, _, _ in artifacts:
            path.unlink()
        return "Android emulator validation passed"
    runner.check()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT cancel FROM jobs WHERE id=?", (job["id"],)).fetchone()["cancel"]:
            raise Cancelled("Cancelled")
        version_guard(db, project, job["sha"], [info for _, _, info in artifacts])
        for path, kind, info in artifacts:
            record_artifact(db, job, path, kind, info)
        detail = f"Local build and configured validation passed. {len(artifacts)} artifact(s) verified."
        db.execute("UPDATE jobs SET state='success',detail=?,finished=? WHERE id=?", (detail, time.time(), job["id"]))
    return detail

def test_reports(runner, checkout, project, job, apk):
    reports = ROOT / "reports" / str(job["id"]) / str(job["attempt"])
    try:
        android.test_maestro(runner, checkout, project, apk, reports)
    finally:
        if reports.exists():
            with database() as db:
                for report in sorted(reports.iterdir()):
                    if report.is_file() and report.suffix in (".xml", ".png"):
                        record_artifact(db, job, report, "test-report", {})

def baseline(runner, project, job, request, work):
    expo.require_config(project)
    serial = request["serial"]
    if not re.fullmatch(r"[\w.:-]{1,128}", serial, re.ASCII):
        raise ValueError("Enter the serial of the device running the baseline APK")
    adb = [android.tool(runner.env, "adb"), "-s", serial]
    package = project["android"]["package"]
    if not package:
        raise ValueError("Configure the installed Android package identifier")
    result = runner.text(work, [*adb, "shell", "pm", "path", package], "Find the package installed on the selected device")
    paths = [line[8:] for line in result.splitlines() if line.startswith("package:") and
             (line.endswith("/base.apk") or len(result.splitlines()) == 1)]
    if len(paths) != 1:
        raise Failed("Installed package did not have a single base APK")
    path = work / "installed.apk"
    runner.run(work, [*adb, "pull", paths[0], str(path)], "Read installed base APK")
    info = {**android.expo_apk(runner, work, path, project), "source": "adb",
            "captured_at": time.time(), "device_kind": "emulator" if serial.startswith("emulator-") else "device"}
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        runner.check()
        db.execute("INSERT INTO baselines VALUES(?,?) ON CONFLICT(project) DO UPDATE SET metadata=excluded.metadata",
                   (project["id"], encode(info)))
        record_artifact(db, job, path, "installed-apk", info)
        db.execute("UPDATE jobs SET state='success',detail=?,finished=? WHERE id=?",
                   ("Installed APK identity verified", time.time(), job["id"]))
    return "Installed APK identity verified"

def distribute(runner, project, request):
    with database() as db:
        row = db.execute("""SELECT a.*,j.sha,j.state FROM artifacts a JOIN jobs j ON j.id=a.job
                           WHERE a.id=? AND a.project=?""", (request["artifact"], project["id"])).fetchone()
    if row is None or row["kind"] in ("test-report", "installed-apk") or row["state"] != "success":
        raise ValueError("Select an accepted build artifact")
    if project["distribution"] != "github-release" or not project["repo"].startswith("https://github.com/"):
        raise ValueError("Enable the GitHub Releases target on the project")
    local = pathlib.Path(row["path"])
    if digest_file(local) != row["sha256"]:
        raise Failed("Stored artifact checksum changed")
    gh = android.tool(runner.env, "gh")
    repo = project["repo"].removeprefix("https://github.com/").removesuffix(".git")
    tag = request["tag"]
    env = secrets_for(runner, project, {"GITHUB_TOKEN"})
    env = {"GH_TOKEN": env["GITHUB_TOKEN"]} if env else {}
    raw = runner.text(ROOT, [gh, "release", "view", "--repo", repo, "--json", "isDraft,targetCommitish,assets", "--", tag],
                      "Verify existing draft release", quiet=True, env=env)
    release = json.loads(raw)
    if not release["isDraft"] or release["targetCommitish"] != row["sha"]:
        raise Failed("Select an existing draft release whose target is the exact artifact commit")
    if any(item["name"] == local.name for item in release["assets"]):
        raise Failed("The draft already has an asset with this name")
    runner.run(ROOT, [gh, "release", "upload", "--repo", repo, "--", tag, str(local)],
               "Upload verified artifact to GitHub draft release", quiet=True, env=env)
    return "Verified artifact uploaded to the existing draft release"

def execute(job, runner, project, request):
    kind = job["kind"]
    work = ROOT / "artifacts" / str(job["id"])
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    if kind == "device_lab":
        import adm_device_lab as lab
        checkout = None
        if any(step["action"] == "maestro" for step in request["steps"]):
            checkout, sha = workspace(runner, project, job)
            if sha != request["sha"]:
                raise ValueError("Maestro source SHA differs from the approved APK")
        def record(path, artifact_kind, info):
            with database() as db:
                record_artifact(db, job, path, artifact_kind, info)
        return lab.run_lab(runner, project, job, request, work, record, checkout)
    if kind == "baseline":
        return baseline(runner, project, job, request, work)
    if kind == "distribute":
        return distribute(runner, project, request)
    checkout, sha = workspace(runner, project, job)
    if sha is None:
        return "Commit already processed"
    job["sha"] = sha
    if kind == "fetch":
        return f"Fetched {sha}"
    if kind == "auto":
        with database() as db:
            if not project_row(db, project["id"])["auto"]:
                return "Commit already processed"
    cwd = command_dir(checkout, project)
    runner.env.update(secrets_for(runner, project))
    if project["adapter"] == "expo" and project["ota"]["profile"]:
        runner.env.setdefault("EAS_BUILD_PROFILE", project["ota"]["profile"])
        runner.env.setdefault("NODE_ENV", "production")
    if kind == "rollout":
        with database() as db:
            release = db.execute("SELECT * FROM releases WHERE id=? AND project=? AND state='published'",
                                 (request["release"], project["id"])).fetchone()
        if release is None:
            raise ValueError("Published Expo group not found")
        return expo.advance_rollout(runner, cwd, project, release, secrets_for(runner, project, {"EXPO_TOKEN"}),
                                    request["percent"])
    if kind == "reconcile":
        with database() as db:
            release = db.execute("SELECT * FROM releases WHERE id=? AND project=? AND state='uncertain'",
                                 (request["release"], project["id"])).fetchone()
        if release is None:
            raise ValueError("Uncertain Expo release not found")
        return expo.reconcile(runner, cwd, project, release, secrets_for(runner, project, {"EXPO_TOKEN"}), request.get("group"))
    prepare(runner, checkout, cwd, project)
    if kind in ("build", "auto", "publish", "rollback") or (kind == "tests" and project["android"]["maestro"]):
        expo_config_preflight(runner, cwd, project)
    run_tests(runner, checkout, cwd, project, sha)
    if kind == "tests":
        if project["android"]["maestro"]:
            return build(runner, checkout, cwd, project, job, "apk", work, validate_only=True)
        return "Configured tests passed"
    shape = request.get("format", "apk")
    wants_ota = kind in ("publish", "rollback") or (kind == "auto" and project["ota"]["auto"])
    if wants_ota:
        try:
            expected = expo.compatible(runner, cwd, project)
        except (ValueError, Failed, OSError) as error:
            if kind != "auto":
                raise
            runner.log(f"OTA classification could not be verified ({type(error).__name__}). Building locally.")
            expected = None
        if expected:
            if project["android"]["maestro"]:
                build(runner, checkout, cwd, project, job, "apk", work, validate_only=True, expected=expected)
            prior = None
            if kind == "rollback":
                with database() as db:
                    prior = db.execute("SELECT * FROM releases WHERE id=? AND project=? AND state='published'",
                                       (request["release"], project["id"])).fetchone()
                if prior is None:
                    raise ValueError("Published Expo rollback source not found")
            return expo.publish(runner, cwd, project, job, expected, secrets_for(runner, project, {"EXPO_TOKEN"}),
                                work / "expo-export",
                                verify_source=lambda: clean_tracked(runner, checkout, sha), original=prior)
        if kind != "auto":
            raise Failed("No verified installed APK matches this commit. Run a local Android build.")
    return build(runner, checkout, cwd, project, job, shape, work)

def process(job, lock_fd):
    project = json.loads(job["snapshot"])
    request = json.loads(job["request"])
    runner = Runner(job, lock_fd, configured_env(project["env"]))
    runner.stop = lambda: STOP
    sleeper = None
    blocked = False
    try:
        with database() as db:
            prevent_sleep = setting(db, "prevent_sleep", False)
        if prevent_sleep and sys.platform == "darwin":
            sleeper = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
        detail = execute(job, runner, project, request)
        state = "skipped" if detail == "Commit already processed" else "success"
    except Exception as error:
        blocked = isinstance(error, ConfigurationBlocked)
        state = "cancelled" if isinstance(error, Cancelled) else "failed"
        if isinstance(error, (ValueError, Cancelled, Failed)) and not isinstance(error, (json.JSONDecodeError, UnicodeError)):
            detail = runner.redact(str(error))
        else:
            detail = f"{type(error).__name__}. Check local toolchain, config and file permissions."
        runner.log(detail)
    finally:
        if sleeper:
            sleeper.terminate()
            sleeper.wait()
    now = time.time()
    with database() as db:
        current = db.execute("SELECT state,sha,cancel FROM jobs WHERE id=?", (job["id"],)).fetchone()
        if current["state"] == "success":
            return
        if current["state"] == "publishing":
            db.execute("UPDATE releases SET state='uncertain' WHERE job=? AND state='submitting'", (job["id"],))
            state, detail = "uncertain", "Expo publication outcome unknown. Reconcile the receipt before retrying."
        elif current["cancel"]:
            state, detail = "cancelled", "Cancelled"
        elif state == "failed" and not blocked and job["kind"] in ("auto", "build", "tests", "fetch") and job["attempt"] <= project["retries"]:
            state = "queued"
            runner_note = f"{detail} Retrying automatically."
            db.execute("UPDATE jobs SET state=?,detail=?,available=? WHERE id=?",
                       (state, runner_note, now + 5 * 2 ** (job["attempt"] - 1), job["id"]))
            return
        if state == "failed" and job["kind"] in ("auto", "fetch") and not current["sha"]:
            db.execute("UPDATE projects SET poll_error=? WHERE id=?", (detail, project["id"]))
        db.execute("UPDATE jobs SET state=?,detail=?,finished=? WHERE id=?", (state, detail, now, job["id"]))

def claim(once=False):
    now = time.time()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if not once:
            put_setting(db, "worker", {"pid": os.getpid(), "updated": now})
        if setting(db, "self_update_pending", None):
            return None
        if setting(db, "restart_requested", False):
            put_setting(db, "restart_requested", False)
            return "restart"
        if setting(db, "paused", False):
            return None
        for row in db.execute("SELECT id,config FROM projects WHERE next_poll<=?", (now,)).fetchall():
            project = json.loads(row["config"])
            if not project["auto"]:
                continue
            db.execute("UPDATE projects SET next_poll=? WHERE id=?", (now + project["poll_seconds"], row["id"]))
            if db.execute("SELECT 1 FROM jobs WHERE project=? AND kind='auto' AND state IN ('queued','running','publishing')",
                          (project["id"],)).fetchone():
                continue
            try:
                queue(db, project, "auto")
            except sqlite3.IntegrityError:
                continue
        job = db.execute("""SELECT * FROM jobs WHERE state='queued' AND cancel=0 AND available<=?
                            ORDER BY (kind='auto'),id LIMIT 1""", (time.time(),)).fetchone()
        if job:
            db.execute("UPDATE jobs SET state='running',attempt=attempt+1,started=? WHERE id=?", (now, job["id"]))
            return {**dict(job), "attempt": job["attempt"] + 1}

def recover():
    with database() as db:
        db.execute("UPDATE releases SET state='uncertain' WHERE state='submitting'")
        db.execute("UPDATE jobs SET state='uncertain',detail='Worker interrupted during Expo publication. Reconcile the receipt.',finished=? WHERE state='publishing'",
                   (time.time(),))
        db.execute("""UPDATE jobs SET state=CASE WHEN cancel=1 THEN 'cancelled' WHEN kind IN ('distribute','rollout','device_lab') THEN 'failed'
                    WHEN attempt>json_extract(snapshot,'$.retries') THEN 'failed' ELSE 'queued' END,
                    detail='Worker interrupted. Check the job before retrying any external action.',available=? WHERE state='running'""", (time.time(),))

def run_worker(once=False, wait_lock=False):
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(ROOT / "worker.lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait_lock or STOP:
                    return
                time.sleep(2)
        recover()
        while not STOP:
            job = claim(once)
            if job == "restart":
                os.execv(sys.executable, [sys.executable, *sys.argv])
            if job:
                process(job, fd)
            if once:
                return
            if not job:
                time.sleep(1)
    finally:
        os.close(fd)

def ensure_worker():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (ROOT / "worker.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
    path = ROOT / "worker-output.log"
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "ab") as output:
        subprocess.Popen([sys.executable, str(HERE / "adm_worker.py"), "worker"], stdin=subprocess.DEVNULL,
                         stdout=output, stderr=output, start_new_session=True, env={**os.environ, "ADM_DATA_DIR": str(ROOT)})

def worker_active():
    if not (ROOT / "worker.lock").exists():
        return False
    with (ROOT / "worker.lock").open("r") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False

def launch_agent(enable):
    if sys.platform != "darwin":
        raise ValueError("Login automation requires macOS launchd")
    directory = pathlib.Path.home() / "Library/LaunchAgents"
    directory.mkdir(exist_ok=True, parents=True)
    path = directory / (LABEL + ".plist")
    target = f"gui/{os.getuid()}"
    if not enable:
        subprocess.run(["/bin/launchctl", "bootout", target + "/" + LABEL], capture_output=True)
        path.unlink(missing_ok=True)
        return
    if path.exists():
        existing = subprocess.run(["/bin/launchctl", "print", target + "/" + LABEL], capture_output=True)
        if existing.returncode == 0:
            return
    data = {
        "Label": LABEL, "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
        "ProgramArguments": [sys.executable, str(HERE / "adm_worker.py"), "worker", "--wait-lock"],
        "EnvironmentVariables": {"PATH": configured_env()["PATH"], "ADM_DATA_DIR": str(ROOT)},
    }
    path.write_bytes(plistlib.dumps(data))
    result = subprocess.run(["/bin/launchctl", "bootstrap", target, str(path)], capture_output=True)
    if result.returncode:
        path.unlink(missing_ok=True)
        raise ValueError("launchd could not load the login agent in this macOS user session")

def diagnostics(project):
    env = configured_env(project["env"] if project else None)
    names = ("git", "node", "npm", "java", "javac", "gradle", "adb", "apksigner", "apkanalyzer",
             "emulator", "maestro", "gh", "eas", "xcodebuild", "flutter", "cargo")
    result = {name: android.tool(env, name, required=False) for name in names}
    sdk = env.get("ANDROID_HOME")
    result["Android SDK"] = sdk if sdk and pathlib.Path(sdk).is_dir() else None
    if sdk and pathlib.Path(sdk).is_dir():
        platforms = sorted(path.name for path in (pathlib.Path(sdk) / "platforms").glob("android-*") if (path / "android.jar").is_file())
        result["SDK platforms"] = ", ".join(platforms) or None
    for name, arguments in (("git", ["--version"]), ("node", ["--version"]), ("java", ["-version"]),
                            ("adb", ["devices"]), ("emulator", ["-list-avds"])):
        if not result[name]:
            continue
        try:
            probe = subprocess.run([result[name], *arguments], cwd=ROOT, env=env, capture_output=True, timeout=5)
            output = (probe.stdout + probe.stderr).decode(errors="replace").strip()
            result[name + " check"] = (output[:1200] or "OK") if probe.returncode == 0 else "Tool exists but failed its check"
        except (OSError, subprocess.TimeoutExpired):
            result[name + " check"] = "Tool did not respond"
    return result

UI_PAGES = ("Dashboard", "Projects", "Build Queue", "Live Logs", "Build History", "Artifacts", "Device Lab", "Environment")


def ui_control(action, data):
    """A bounded mailbox for the actual ADM webview, not an OS input bridge."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project = project_row(db, data["project"])["id"]
        key = "ui_control:" + project
        state = setting(db, key, {})
        now = time.time()
        if action == "ui_control_enable":
            # This is only exposed to the local desktop, never as an MCP tool.
            if type(data.get("enabled")) is not bool:
                raise ValueError("Expected explicit local UI authorization")
            state = {"enabled": data["enabled"], "heartbeat": 0, "page": None, "command": None}
        elif action == "ui_control_poll":
            if not state.get("enabled"):
                return {"enabled": False, "command": None}
            page = data.get("page")
            if page not in UI_PAGES:
                page = None
            state.update(heartbeat=now, page=page)
            command = state.get("command")
            if command and command["state"] == "pending":
                if command["expires"] < now:
                    command["state"] = "expired"
                elif page is not None and data.get("ready") is True:
                    command["state"] = "dispatched"
                    put_setting(db, key, state)
                    return {"enabled": True, "command": command}
            if command and command["state"] == "dispatched" and command["expires"] < now:
                command["state"] = "expired"
        elif action == "ui_control_ack":
            command = state.get("command")
            if not state.get("enabled") or not command or command["id"] != data.get("id") or command["state"] != "dispatched":
                raise ValueError("No matching in-flight UI operation")
            command["state"] = "applied" if data.get("applied") is True else "rejected"
        elif action == "ui_control_submit":
            if not state.get("enabled") or now - state.get("heartbeat", 0) > 15 or state.get("page") not in UI_PAGES:
                raise ValueError("Open ADM, select this project and enable remote UI control locally")
            old = state.get("command")
            if old and old["state"] in ("pending", "dispatched") and old["expires"] >= now:
                raise ValueError("A UI operation is already in flight")
            operation = data.get("operation")
            value = data.get("value")
            if operation == "navigate":
                if value not in UI_PAGES:
                    raise ValueError("Unsupported ADM screen")
            elif operation == "log_filter":
                if not isinstance(value, str) or len(value) > 120 or any(ord(c) < 32 for c in value):
                    raise ValueError("Enter a bounded, non-sensitive log search term")
            else:
                raise ValueError("Unsupported UI operation")
            state["command"] = {"id": os.urandom(16).hex(), "operation": operation,
                                "value": value, "state": "pending", "expires": now + 15}
        elif action == "ui_control_status":
            command = state.get("command")
            return {"enabled": bool(state.get("enabled")),
                    "connected": now - state.get("heartbeat", 0) <= 15,
                    "page": state.get("page"), "command": None if not command else {
                        "id": command["id"], "operation": command["operation"],
                        "state": "expired" if command["state"] in ("pending", "dispatched") and command["expires"] < now else command["state"]}}
        else:
            raise ValueError("Unsupported UI bridge request")
        put_setting(db, key, state)
        if action == "ui_control_poll":
            return {"enabled": bool(state.get("enabled")), "command": None}
        if action == "ui_control_submit":
            return {"id": state["command"]["id"], "state": "pending"}
        return {"enabled": bool(state.get("enabled"))}


def call(action, data):
    if action in ("ui_control_enable", "ui_control_poll", "ui_control_ack", "ui_control_submit", "ui_control_status"):
        return ui_control(action, data)
    if action == "test_accounts":
        import adm_test_accounts
        return adm_test_accounts.run(data["project"], data["operation"], data)
    if action in ("device_lab_inventory", "device_lab_save_pair", "device_lab_enable", "device_lab_result", "device_lab_screen", "device_lab_identity", "device_lab_signing"):
        import adm_device_lab as lab
        with database() as db:
            project = project_row(db, data["project"])
        env = configured_env(project["env"])
        if action == "device_lab_inventory":
            return lab.inventory(project["id"], env)
        if action == "device_lab_enable":
            return lab.set_enabled(project["id"], data["enabled"])
        if action == "device_lab_identity":
            return lab.confirm_identity(project["id"], data["role"], data["confirmed"])
        if action == "device_lab_signing":
            return lab.signing_preflight(project, env)
        if action == "device_lab_result":
            return lab.read_report(project["id"], data["job"])
        if action == "device_lab_screen":
            return lab.read_screen(project["id"], data["job"], data["artifact"])
        return lab.save_pair(project["id"], data["pair"], env)
    if action == "wake":
        ensure_worker()
        return True
    if action == "diagnostics":
        with database() as db:
            project = project_row(db, data["project"]) if data.get("project") else None
        return diagnostics(project)
    if action == "launch_agent":
        launch_agent(data["enabled"] is True)
        return True
    if action == "restart":
        if worker_active():
            with database() as db:
                if db.execute("SELECT 1 FROM jobs WHERE state IN ('running','publishing')").fetchone():
                    raise ValueError("Wait for the active job or cancel it before restarting the worker")
                put_setting(db, "restart_requested", True)
        else:
            with database() as db:
                put_setting(db, "restart_requested", False)
            ensure_worker()
        return True
    with database() as db:
        if action not in ("overview", "logs", "artifact_path"):
            db.execute("BEGIN IMMEDIATE")
        pending = setting(db, "self_update_pending", None)
        if action == "self_update_begin":
            if pending:
                raise ValueError("An interrupted or active ADM update is holding the queue")
            if db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running','publishing')").fetchone():
                raise ValueError("Finish or cancel all queued and active jobs before updating ADM")
            current, target = data["current"], data["target"]
            if not all(isinstance(v, str) and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v) for v in (current, target)):
                raise ValueError("Only stable release versions are supported")
            if tuple(map(int, target.split("."))) <= tuple(map(int, current.split("."))):
                raise ValueError("The update must be newer than the installed version")
            put_setting(db, "self_update_pending", {"current": current, "target": target, "was_paused": setting(db, "paused", False)})
            put_setting(db, "paused", True)
            return True
        if action == "self_update_complete":
            if not pending:
                return False
            if data.get("current") != pending["target"]:
                return False
            put_setting(db, "restart_requested", worker_active())
            put_setting(db, "paused", pending["was_paused"])
            put_setting(db, "self_update_pending", None)
            return True
        if pending and action not in ("overview", "logs", "artifact_path"):
            raise ValueError("ADM self-update is holding the queue. Restart the installed version or follow recovery instructions.")
        if action == "overview":
            return {
                "projects": [project_row(db, row["id"]) for row in db.execute("SELECT id FROM projects ORDER BY rowid")],
                "jobs": [dict(row) for row in db.execute(f"""SELECT id,project,kind,sha,state,detail,attempt,queued,started,finished
                         FROM jobs ORDER BY (state IN {ACTIVE}) DESC,id DESC LIMIT 250""")],
                "artifacts": [dict(row) for row in db.execute("SELECT * FROM artifacts ORDER BY id DESC LIMIT 250")],
                "releases": [dict(row) for row in db.execute("SELECT * FROM releases ORDER BY id DESC LIMIT 250")],
                "baselines": {row["project"]: json.loads(row["metadata"]) for row in db.execute("SELECT * FROM baselines")},
                "credentials": [dict(row) for row in db.execute("SELECT * FROM credentials ORDER BY project,name")],
                "settings": {key: setting(db, key, False) for key in ("paused", "prevent_sleep")},
                "self_update_pending": pending,
                "worker": worker_active(),
                "launch_agent": (pathlib.Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")).is_file(),
            }
        if action == "artifact_path":
            row = db.execute("SELECT path FROM artifacts WHERE id=?", (data["id"],)).fetchone()
            if row is None:
                raise ValueError("Artifact was not found")
            path = pathlib.Path(row["path"])
            if not path.is_file() or not path.resolve().is_relative_to(ROOT.resolve()):
                raise ValueError("Artifact file is missing from local storage")
            return str(path)
        if action == "logs":
            return [dict(row) for row in db.execute("SELECT id,message FROM logs WHERE job=? AND id>? ORDER BY id LIMIT 500",
                                                    (data["id"], data.get("after", 0)))]
        if action == "save":
            return save_project(db, data["project"])
        if action == "import_example":
            path = HERE / ("tskr.example.json" if data.get("name") == "tskr" else "projects.example.json")
            known = [json.loads(row["config"]) for row in db.execute("SELECT config FROM projects")]
            return [save_project(db, sample) for sample in json.loads(path.read_text()) if not any(
                sample["repo"] == old["repo"] and sample.get("directory", ".") == old["directory"] for old in known)]
        if action == "settings":
            for key in ("paused", "prevent_sleep"):
                if key in data:
                    put_setting(db, key, data[key] is True)
            return True
        if action == "credential":
            project = project_row(db, data["project"])
            name, value = data["name"], data.get("value")
            if (not ENV.fullmatch(name) or name.startswith(("LD_", "DYLD_", "GIT_CONFIG_"))
                    or (name.startswith("ADM_") and name not in keychain.MANAGED)
                    or name in {"PATH", "NODE_OPTIONS", "PYTHONPATH", "PYTHONHOME", "GIT_DIR", "GIT_WORK_TREE", "GIT_SSH_COMMAND"}
                    or (value is not None and (not 1 <= len(value) <= 32768 or "\0" in value))):
                raise ValueError("Invalid credential environment variable or length")
            keychain.change(project["id"], name, value)
            if value is None:
                db.execute("DELETE FROM credentials WHERE project=? AND name=?", (project["id"], name))
            else:
                db.execute("INSERT OR REPLACE INTO credentials VALUES(?,?,?)", (project["id"], name, time.time()))
            return True
        if action == "cancel":
            changed = db.execute("""UPDATE jobs SET cancel=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
                                    finished=CASE WHEN state='queued' THEN ? ELSE finished END
                                    WHERE id=? AND state IN ('queued','running') AND cancel=0""", (time.time(), data["id"]))
            if changed.rowcount != 1:
                raise ValueError("Only queued or running work can be cancelled before release submission")
            return True
        if action == "retry":
            old = db.execute("SELECT * FROM jobs WHERE id=?", (data["id"],)).fetchone()
            if old is None or old["state"] not in ("failed", "cancelled") or old["kind"] not in ("auto", "build", "tests", "fetch"):
                raise ValueError("This job cannot be retried. Release jobs require a fresh approval or reconciliation.")
            db.execute("UPDATE jobs SET state='queued',cancel=0,attempt=0,available=?,finished=NULL,detail='' WHERE id=?",
                       (time.time(), data["id"]))
            db.commit()
            ensure_worker()
            return old["id"]
        if action != "queue":
            raise ValueError("Unknown ADM operation")
        project = project_row(db, data["project"])
        kind = data["kind"]
        if kind == "device_lab":
            import adm_device_lab as lab
            request = lab.prepare_request(db, project, data)
            number = queue(db, project, kind, request)
            db.commit()
            ensure_worker()
            return number
        if kind not in ("fetch", "build", "tests", "baseline", "publish", "reconcile", "rollback", "rollout", "distribute"):
            raise ValueError("Unknown job type")
        if kind in ("publish", "rollback", "rollout", "distribute") and data.get("approved") is not True:
            raise ValueError("Explicit release approval is required")
        request = {key: data[key] for key in ("sha", "release", "group", "serial", "artifact", "tag", "format", "percent") if key in data}
        if kind in ("publish", "rollback") and (not request.get("sha") or data.get("channel") != project["ota"]["channel"]):
            raise ValueError("Approve the exact commit and current Expo channel")
        if kind == "rollout":
            integer(request.get("percent"), 1, 100, "Rollout percentage")
            if data.get("channel") != project["ota"]["channel"]:
                raise ValueError("Approve the exact current Expo channel")
        if kind == "distribute" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,150}", request.get("tag", "")):
            raise ValueError("Enter the existing GitHub draft release tag")
        if request.get("format", "apk") not in ("apk", "aab"):
            raise ValueError("Unknown Android artifact format")
        if kind == "build" and project["adapter"] not in adapters.ANDROID:
            request.pop("format", None)
        try:
            number = queue(db, project, kind, request)
        except sqlite3.IntegrityError:
            raise ValueError("A matching job is already queued")
    ensure_worker()
    return number

def stop(*_):
    global STOP
    STOP = True

def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("call")
    worker = modes.add_parser("worker")
    worker.add_argument("--once", action="store_true")
    worker.add_argument("--wait-lock", action="store_true")
    args = parser.parse_args()
    if args.mode == "call":
        try:
            request = json.load(sys.stdin)
            print(encode({"ok": call(request["action"], request.get("data") or {})}))
        except (ValueError, TypeError, KeyError, OSError, sqlite3.Error) as error:
            detail = str(error) if type(error) is ValueError else f"{type(error).__name__}. Check the ADM configuration and local permissions."
            print(encode({"error": detail}))
    else:
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        run_worker(args.once, args.wait_lock)

if __name__ == "__main__":
    main()
