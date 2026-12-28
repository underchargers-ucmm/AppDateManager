#!/usr/bin/env python3
"""The single local scheduler and execution engine for AppDateManager."""
import argparse
import base64
import contextlib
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
import threading
import time
import zipfile

# Installed Python sources live inside a signed application bundle.
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

import adm_platform  # First: on Windows it makes what follows.
import fcntl
import adm_adapters as adapters
import adm_android as android
import adm_expo as expo
import adm_files as files
import adm_preflight as preflight
import adm_project_env
import adm_sdk as sdk
import adm_sources as sources
import adm_terminal as terminal
import adm_toolchain as toolchain
import adm_workflow as workflow
from adm_preflight import Blocked as ConfigurationBlocked
from adm_process import Cancelled, Failed, Runner
from adm_store import (ACTIVE, APP_ID, DEFAULT_ROOT, ROOT, SHA, SCHEMA_VERSION, SEALED, MigrationError, seal, backup_database, check_integrity,
                       contained, database, digest_file, encode,
                       integer, project_row, put_setting, queue, save_project, setting, take_lock)

HERE = pathlib.Path(__file__).resolve().parent
LABEL = APP_ID + ".worker"
STOP = False
NON_REPLAYABLE = ("distribute", "rollout", "device_lab", "ios_install", "ios_runtime", "provision_emulators", "export_artifacts",
                  "install_project_node", "install_android_sdk", "terminal", "browser_install", "browser_lab",
                  "web_lab_install", "web_lab")


def bundle_version():
    if adm_platform.WINDOWS:  # The installer puts it there. A source folder has none.
        saved = HERE.parent / "version.json"
        return json.loads(saved.read_text("utf-8"))["version"] if saved.is_file() else None
    info = HERE.parents[1] / "Info.plist"
    if not info.is_file():
        return None
    with info.open("rb") as stream:
        return plistlib.load(stream).get("CFBundleShortVersionString")


START_WORKER_VERSION = bundle_version()


WINDOWS_ENV = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE", "USERNAME", "HOMEDRIVE", "HOMEPATH", "APPDATA",
               "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS",
               "PSMODULEPATH", "PYTHONUTF8"}


def configured_env(extra=None):
    prefixes = [str(pathlib.Path.home() / ".cargo/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    env = {key: value for key, value in os.environ.items()
           if key in {"HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "LANG", "LC_ALL", "JAVA_HOME", "ANDROID_HOME",
                      "ANDROID_SDK_ROOT", "ANDROID_AVD_HOME", "GRADLE_USER_HOME", "SSH_AUTH_SOCK", "SSL_CERT_FILE"}}
    if adm_platform.WINDOWS:  # Windows programs do not start without these. TEMP and HOME take the place of what a Mac calls them.
        env.update({key: value for key, value in os.environ.items() if key.upper() in WINDOWS_ENV})
        env.setdefault("HOME", str(pathlib.Path.home()))
        prefixes = [str(pathlib.Path.home() / ".cargo/bin")]
    env["PATH"] = os.pathsep.join([env.get("PATH", os.defpath), *prefixes])
    env.update(CI="true", GIT_TERMINAL_PROMPT="0", PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
    return android.environment({**env, **(extra or {})})


def project_environment(project):
    return toolchain.environment(configured_env(project["env"]), project)

def secrets_for(runner, project, wanted=None, *, environment=None):
    import adm_keys as keys
    import adm_environment as environments
    if wanted == {"EXPO_TOKEN"}:
        target = project["ota"]["environment"]
        environment = target if target else environment
    with database() as db:
        rows = keys.assigned(db, project["id"], environment or project.get("_credential_environment"))
        rows = rows if wanted else keys.for_scripts(db, rows)
    dedicated = {"EXPO_TOKEN", "GITHUB_TOKEN", "ADM_STORE_PASSWORD", "ADM_KEY_PASSWORD"}
    result = {}
    for row in rows:
        name = row["name"]
        if name not in wanted if wanted is not None else name in dedicated:
            continue
        try:
            value = keys.working_value(row)
        except (OSError, ValueError):
            raise preflight.Blocked("missing_credential", "Validate the assigned Keychain value for " + name + ".") from None
        runner.add_secret(value)
        if row["kind"] in keys.FILE_KINDS:
            path = environments.private_file(runner.id, row, value)
            runner.credential_files.append(path)
            value = str(path)
        result[name] = value
        if row["id"]:
            runner.credential_ids.add(row["id"])
    return result

def github_token(runner, project):
    import adm_logins
    token = secrets_for(runner, project, {"GITHUB_TOKEN"}).get("GITHUB_TOKEN")
    if token:
        with database() as db:
            known = adm_logins.expected(db, project["id"], "github")
        if known:  # A token that no one tied to an account may be of a kind that has none.
            adm_logins.check(project["id"], "github", token)
    return token

def git_credentials(runner, project):
    result = {}
    if project["repo"].startswith("https://github.com/"):
        token = github_token(runner, project)
        if token:
            header = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            runner.add_secret(header)
            result = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                      "GIT_CONFIG_VALUE_0": f"Authorization: Basic {header}"}
    return result

GIT_SILENCE = 120  # Seconds without one byte. A server that is still working sends progress or keepalives.


def git(runner, cwd, args, label, env=None):
    return runner.text(cwd, ["git", "-c", "core.hooksPath=/dev/null", "-c", "http.lowSpeedLimit=1", "-c", f"http.lowSpeedTime={GIT_SILENCE}",
                             *args], label, env=env, quiet=True)

def workspace(runner, project, job):
    checkout = sources.checkout(ROOT, project)
    local = sources.managed(project)
    sha = job["sha"]
    credentials = git_credentials(runner, project)
    if local:
        with database() as db:
            if (project.get("_credential_environment") and job["kind"] != "fetch"
                    and project["_credential_environment"] != setting(db, "environment_profile:" + project["id"], "development")):
                raise ValueError("The build environment changed after queueing")
            sha = sha or sources.head(db, project).get("sha")
            origin = sources.pinned(db, project, sha, execute=job["kind"] != "fetch")
        if job["kind"] == "fetch":
            sources.check_tree(origin, sha, project["directory"])
            return origin, sha
        credentials = {k: v for k, v in sources.local_git_env().items() if k != "PATH"}
        if checkout.resolve() != checkout or (checkout / ".git").is_symlink():
            raise ValueError("Build checkout must stay inside ADM state")
    else:
        origin = project["repo"]
    checkout.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not (checkout / ".git").is_dir():
        git(runner, checkout, ["init", "--quiet", *(["--template="] if local else [])],
            "Initialize ADM checkout", credentials if local else None)
        if sources.kind(project) in sources.SNAPSHOTS:
            attributes = checkout / ".git/info/attributes"
            attributes.parent.mkdir(exist_ok=True)
            attributes.write_text("* -text -crlf -ident -filter -working-tree-encoding\n")
    branch_ref = "refs/heads/" + project["branch"]
    if not local and sources.kind(project) == "remote_git" and job["kind"] in ("preflight", "tests", "build", "auto"):
        with database() as db:
            current = project_row(db, project["id"])
            if any(current[field] != project[field] for field in ("repo", "branch", "directory")):
                raise ValueError("Project source changed after queueing")
        # Fetch only the configured branch. A cached or server-addressable side SHA is insufficient.
        fetch = ["-c", "fetch.fsckObjects=true", "fetch", "--no-tags"]
        if (checkout / ".git/shallow").exists():
            fetch.append("--unshallow")
        git(runner, checkout, [*fetch, "--", origin, "+" + branch_ref + ":refs/adm/head"],
            "Verify tracked Git history", credentials)
        if sha:
            git(runner, checkout, ["merge-base", "--is-ancestor", sha, "refs/adm/head"],
                "Verify pinned commit belongs to the configured branch")
        else:
            sha = git(runner, checkout, ["rev-parse", "refs/adm/head^{commit}"], "Resolve immutable remote commit")
    elif sha:
        try:
            git(runner, checkout, ["cat-file", "-e", sha + "^{commit}"], "Locate pinned commit",
                credentials if local else None)
        except Failed:
            git(runner, checkout, ["fetch", "--no-tags", "--depth=1", "--", str(origin), sha],
                "Fetch pinned commit", credentials)
    else:
        git(runner, checkout, ["check-ref-format", branch_ref], "Validate tracked branch")
        git(runner, checkout, ["fetch", "--no-tags", "--depth=1", "--", str(origin), "+" + branch_ref + ":refs/adm/head"],
            f"Fetch {project['branch']} from configured repository", credentials)
        sha = git(runner, checkout, ["rev-parse", "refs/adm/head^{commit}"], "Resolve immutable remote commit")
    if not SHA.fullmatch(sha):
        raise ValueError("Repository did not return a full commit SHA")
    git(runner, checkout, ["update-ref", "refs/adm/commits/" + sha, sha], "Retain pinned commit",
        credentials if local else None)
    if not job["sha"]:
        with database() as db:
            # First: a poll that finds nothing new still ends an earlier poll error.
            db.execute("UPDATE projects SET remote_sha=?,poll_error=NULL WHERE id=? AND json_extract(config,'$.repo')=? AND json_extract(config,'$.branch')=?",
                       (sha, project["id"], project["repo"], project["branch"]))
            try:
                db.execute("UPDATE jobs SET sha=? WHERE id=?", (sha, job["id"]))
            except sqlite3.IntegrityError:
                return checkout, None
    if job["kind"] != "fetch":
        checkout_env = credentials if local else None
        prior = None
        if local:
            try:
                prior = git(runner, checkout, ["rev-parse", "HEAD"], "Read previous build revision", checkout_env)
            except Failed:
                pass
        git(runner, checkout, ["checkout", "--force", "--detach", sha], "Check out pinned commit", checkout_env)
        git(runner, checkout, ["clean", "-fdx" if local and prior != sha else "-fd"], "Clean untracked job outputs", checkout_env)
        if git(runner, checkout, ["rev-parse", "HEAD"], "Verify exact working commit", checkout_env) != sha:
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
            import adm_keys as keys
            with database() as db:
                credentials = [(row["id"], row["slot"], row["updated"]) for row in keys.assigned(db, project["id"])]
            values = [node, npm, encode(credentials), encode(project["env"]), project["directory"],
                      *[str(path.relative_to(checkout)) + ":" + digest_file(path) for path in files]]
            key = hashlib.sha256("\0".join(values).encode()).hexdigest()
            if (stamp.is_file() and stamp.read_text() == key
                    and any((parent / "node_modules/.package-lock.json").is_file() for parent in (cwd, checkout))):
                runner.log("Reusing installed npm dependencies")
                return
    stamp.unlink(missing_ok=True)
    runner.run(cwd, command, "Prepare project dependencies", project_code=True)
    if key:
        stamp.write_text(key)

def run_tests(runner, checkout, cwd, project, sha, steps=("unit", "integration", "ui")):
    commands = project["commands"]
    if not any(commands[key] for key in steps):
        raise ValueError("Configure at least one required test command before running a pipeline")
    for key in steps:
        if not commands[key]:
            continue
        runner.run(cwd, commands[key], f"Run {key} validation", project_code=True)
    clean_tracked(runner, checkout, sha)

def expo_config_preflight(runner, cwd, project):
    # Resolve the actual trusted checkout's config with the same environment as
    # prebuild. Never emit the resolved config or its environment to logs.
    if project["adapter"] != "expo" or project["commands"]["build"]:
        return
    try:
        config = json.loads(runner.text(
            cwd, ["npx", "--no-install", "expo", "config", "--type", "public", "--json"],
            "Preflight Expo application configuration", quiet=True, project_code=True))
    except (Failed, ValueError) as error:
        raise ConfigurationBlocked(*preflight.expo_hint(error)) from None
    if not isinstance(config, dict) or not isinstance(config.get("android", {}), dict):
        raise ConfigurationBlocked("expo_config", "Expo configuration must resolve to an object.")
    expected = project["android"]["package"]
    if expected and config.get("android", {}).get("package") != expected:
        raise ConfigurationBlocked("package_mismatch", "Expo Android package differs from the configured release identity.")
    runner.log("Expo configuration preflight passed (configuration values omitted)")


def restore_expo_prebuild_scripts(package, original):
    """Undo only Expo's known start-to-run script rewrites in the build checkout."""
    if package.is_symlink() or not package.is_file():
        raise ValueError("Expo prebuild replaced package.json with an unsafe path")
    current = package.read_bytes()
    if current == original:
        return
    before, after = json.loads(original), json.loads(current)
    expected = json.loads(original)
    changed = False
    for platform in ("android", "ios"):
        old = f"expo start --{platform}"
        new = f"expo run:{platform}"
        if (before.get("scripts", {}).get(platform) == old
                and after.get("scripts", {}).get(platform) == new):
            expected["scripts"][platform] = new
            changed = True
    if not changed or after != expected:
        raise ValueError("Expo prebuild changed package.json beyond permitted native script rewrites")
    package.write_bytes(original)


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
                clean_tracked(runner, checkout, sha)
                package = cwd / "package.json"
                contained(cwd, "package.json")
                if package.is_symlink() or not package.is_file():
                    raise ValueError("Expo prebuild requires a regular package.json")
                original_package = package.read_bytes()
                stamp.unlink(missing_ok=True)
                runner.run(cwd, ["npx", "--no-install", "expo", "prebuild", "--clean", "--platform", "android", "--no-install"],
                           "Generate Android project with the existing Expo configuration", project_code=True)
                restore_expo_prebuild_scripts(package, original_package)
                clean_tracked(runner, checkout, sha)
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
        maximum, used = project["android"]["version_floor"], None
        for row in db.execute("""SELECT a.metadata,j.sha FROM artifacts a JOIN jobs j ON a.job=j.id
                                WHERE a.kind IN ('apk','aab','apk-deleted','aab-deleted') AND j.sha IS NOT NULL"""):
            old = json.loads(row["metadata"])
            if any(info[key] != old.get(key) for key in ("package", "sha256")):
                continue
            old_version = old["version_code"]
            if row["sha"] != sha and old_version == info["version_code"]:
                used = row["sha"]
            maximum = max(maximum, old_version)
        for row in db.execute("SELECT metadata FROM baselines"):
            installed = json.loads(row["metadata"])
            if installed.get("package") == info["package"] and installed.get("sha256") == info["sha256"]:
                maximum = max(maximum, installed["version_code"] + 1)
        if used:
            raise ValueError(f"Android version code {info['version_code']} was already used for another commit, {used[:12]}. "
                             f"Set it to {maximum + 1} or higher in the source, commit, and build that commit.")
        if info["version_code"] < maximum:
            raise ValueError(f"Android version code {info['version_code']} is too low. It must be at least {maximum}. Set it in the source, commit, and build that commit.")

def early_version(checkout, cwd, project):
    """The version that this build will have, when the Android project states it plainly. Otherwise None, and only the finished file is checked."""
    for name in ("build.gradle", "build.gradle.kts"):
        path = cwd / "android/app" / name
        if not path.is_file() or not path.resolve().is_relative_to(checkout.resolve()):
            continue
        text = re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(errors="replace"), flags=re.S)
        codes, packages = re.findall(r"\bversionCode\b\s*=?\s*([^\n]*)", text), re.findall(r"""\bapplicationId\b\s*=?\s*["']([\w.]+)["']""", text)
        if len(codes) == 1 and codes[0].strip().isdigit() and packages == [project["android"]["package"]]:
            return {"version_code": int(codes[0]), "package": packages[0], "sha256": project["android"]["sha256"]}
    return None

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

def application_version(cwd):
    import tomllib
    for name, parser, field in (("package.json", json.loads, None), ("pyproject.toml", tomllib.loads, "project"),
                                ("Cargo.toml", tomllib.loads, "package")):
        path = cwd / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256 * 1024:
            continue
        try:
            parsed = parser(path.read_text())
            version = (parsed.get(field, {}) if field else parsed).get("version")
            if isinstance(version, str) and re.fullmatch(r"[A-Za-z0-9._+-]{1,80}", version):
                return version
        except (ValueError, AttributeError, OSError):
            continue
    return None


def record_artifact(db, job, path, kind, metadata):
    project = json.loads(job["snapshot"])
    request = json.loads(job["request"])
    checksum = digest_file(path)
    details = {**metadata, "project_id": job["project"], "source_type": sources.kind(project),
               "source_revision": job["sha"], "build_configuration": {
                   "adapter": project["adapter"], "format": request.get("format", kind),
                   "directory": project["directory"], "environment": request.get("credential_environment"),
                   "qa": bool(request.get("qa_overrides") or request.get("qa_overrides_used"))},
               "application_version": metadata.get("version_name") or metadata.get("version"),
               "signing_status": "verified" if kind in ("apk", "aab", "ios-app", "installed-apk") else "unverified",
               "checksum_sha256": checksum, "build_timestamp": time.time()}
    db.execute("INSERT INTO artifacts(job,project,kind,path,sha256,metadata) VALUES(?,?,?,?,?,?)",
               (job["id"], job["project"], kind, str(path), checksum, encode(details)))

def build(runner, checkout, cwd, project, job, kind, work, *, validate_only=False, expected=None):
    is_android = project["adapter"] in adapters.ANDROID
    import adm_recovery as recovery
    previous = runner.env
    try:
        with recovery.stage_receipt(runner, job, "build_preparation"):
            runner.env = {**previous, **secrets_for(runner, project, {"ADM_STORE_PASSWORD", "ADM_KEY_PASSWORD"})}
            if is_android:
                prepare_android(runner, checkout, cwd, project, job["sha"])
                if not validate_only and (info := early_version(checkout, cwd, project)):
                    with database() as db:
                        version_guard(db, project, job["sha"], [info])  # Now, and not after a long compilation.
                    runner.log(f"Version code {info['version_code']} is free for this commit")
            output_dir, command, outputs = adapters.build_plan(runner, checkout, cwd, project, kind)
            paths = [checkout / output for output in outputs]
            for raw, path in zip(outputs, paths):
                if path.resolve() != path:
                    raise ValueError("Artifact output paths cannot use symlinks")
                if path.is_file():
                    path.unlink()
                elif path.is_dir():
                    if git(runner, checkout, ["ls-files", "--", raw], "Check artifact output directory"):
                        raise ValueError("Generated artifact directory must not contain tracked files")
                    shutil.rmtree(path)
        with recovery.stage_receipt(runner, job, "compilation", command):
            runner.run(output_dir, command, "Compile local " + ("Android " + kind.upper() if is_android else "artifact"), project_code=True)
    finally:
        runner.env = previous
    staged = {}
    with recovery.stage_receipt(runner, job, "retain_outputs"):
        clean_tracked(runner, checkout, job["sha"])
        apk_paths = [path for path in paths if path.suffix == ".apk" and path.is_file() and path.resolve() == path]
        if not validate_only and apk_paths:
            staged = dict(zip(apk_paths, recovery.retain(job, project, apk_paths, work)))
    artifacts = []
    with recovery.stage_receipt(runner, job, "artifact_validation"):
        for path in paths:
            runner.check()
            if not path.exists() or path.resolve() != path:
                raise Failed("Configured artifact was not generated")
            if path.suffix.lower() in (".jks", ".keystore", ".p12", ".pem", ".key") or path.name.startswith(".env"):
                raise ValueError("Credential files cannot be collected as artifacts")
            artifact_kind = path.suffix.lstrip(".") if path.suffix in (".apk", ".aab") else "file"
            source = staged.get(path, path)
            if artifact_kind in ("apk", "aab"):
                info, _ = android.inspect(runner, cwd, source, project["android"])
            else:
                info = {"version": application_version(cwd)}
            dest = work / (str(len(artifacts) + 1) + "-" + path.name)
            if path.is_dir():
                dest = dest.with_suffix(".zip")
                archive_tree(path, dest)
            else:
                shutil.copyfile(source, dest)
                if artifact_kind in ("apk", "aab") and digest_file(dest) != digest_file(source):
                    raise ValueError("The verified Android artifact changed while copying.")
            artifacts.append((dest, artifact_kind, info))
        if is_android and not any(output_kind == kind for _, output_kind, _ in artifacts):
            raise Failed("Expected signed Android artifact wasn't generated")
    installable = next((path for path, output_kind, _ in artifacts if output_kind == "apk"), None)
    if is_android and project["android"]["maestro"]:
        with recovery.stage_receipt(runner, job, "android_device_tests"):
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
    with recovery.stage_receipt(runner, job, "artifact_registration"):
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
    if not re.fullmatch(r"[\w.:\[\]-]{1,128}", serial, re.ASCII):
        raise ValueError("Enter the serial of the device running the baseline APK")
    adb = [android.tool(runner.env, "adb"), "-s", serial]
    package = project["android"]["package"]
    if not package:
        raise ValueError("Configure the installed Android package identifier")
    if runner.text(work, [*adb, "get-state"], "Verify baseline device authorization") != "device":
        raise ValueError("Selected baseline device is offline or unauthorized")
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
        row = db.execute("""SELECT a.*,j.sha,j.state,j.request FROM artifacts a JOIN jobs j ON j.id=a.job
                           WHERE a.id=? AND a.project=?""", (request["artifact"], project["id"])).fetchone()
    if row is None or row["kind"] in ("test-report", "installed-apk") or row["state"] != "success":
        raise ValueError("Select an accepted build artifact")
    origin = json.loads(row["request"])
    if origin.get("qa_overrides") or origin.get("qa_overrides_used"):
        raise ValueError("QA artifacts cannot be distributed")
    if project["distribution"] != "github-release" or not project["repo"].startswith("https://github.com/"):
        raise ValueError("Enable the GitHub Releases target on the project")
    local = pathlib.Path(row["path"])
    if digest_file(local) != row["sha256"]:
        raise Failed("Stored artifact checksum changed")
    gh = android.tool(runner.env, "gh")
    repo = project["repo"].removeprefix("https://github.com/").removesuffix(".git")
    tag = request["tag"]
    token = github_token(runner, project)
    env = {"GH_TOKEN": token} if token else {}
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

def recorder(job):
    def record(path, artifact_kind, info):
        with database() as db:
            record_artifact(db, job, path, artifact_kind, info)
    return record


def execute(job, runner, project, request):
    runner.check()
    kind = job["kind"]
    work = ROOT / "artifacts" / str(job["id"])
    # A retry must preserve evidence and binary outputs from earlier attempts.
    work = work / ("attempt-" + str(job["attempt"])) if job["attempt"] > 1 else work
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    if kind == "export_artifacts":
        import adm_artifacts
        return adm_artifacts.export(runner, project["id"], job["id"], request, work, recorder(job))
    if kind == "recover_apk":
        import adm_recovery
        with adm_recovery.stage_receipt(runner, job, "artifact_recovery"):
            return adm_recovery.run(runner, project, job, request, work, clean_tracked, version_guard, record_artifact)
    if kind == "install_project_node":
        return toolchain.run(runner, work, job, request)
    if kind in sdk.SDK_JOB_KINDS:
        return sdk.run(runner, work, project, job, request)
    if kind == "fetch" and sources.managed(project):
        sha, detail = sources.refresh(project, check=runner.check)
        with database() as db:
            db.execute("UPDATE jobs SET sha=? WHERE id=?", (sha, job["id"]))
        return detail
    if kind == "prepare_workspace":
        existing = files.status(project["id"])
        if existing["ready"]:
            return "Existing development checkout preserved at base " + existing["base_sha"]
        checkout, sha = workspace(runner, project, {**job, "kind": "fetch"})
        return files.initialize(runner, project, checkout, sha, git)
    if kind == "terminal":
        if sources.managed(project):
            with database() as db:
                sources.pinned(db, project, files.source(db, project["id"]).get("sha"), execute=True)
        return terminal.run(runner, project, job, request, git)
    if kind in ("browser_install", "browser_lab"):
        import adm_browser as browser
        return browser.run(runner, project, job, request, work, recorder(job))
    if kind in ("web_lab_install","web_lab"):
        import adm_web_lab as web_lab
        with database() as db:
            if web_lab.config(db,project["id"])!=request["configuration"]:
                raise ValueError("Web Lab approval changed")
        checkout=None
        if kind=="web_lab":
            checkout,sha=workspace(runner,project,job)
            if sha!=request["sha"]:raise ValueError("Web Lab source changed")
            old=runner.env
            # Preserve the selected Node toolchain, not the production project environment.
            runner.env=toolchain.environment(configured_env(),project)
            try:
                prepare(runner,checkout,command_dir(checkout,project),project)
                runner.run(checkout,["npm","run","build:shared"],"Build shared TSKR contracts",project_code=True)
                clean_tracked(runner,checkout,sha)
                return web_lab.run(runner,project,job,request,work,recorder(job),checkout)
            finally:runner.env=old
        return web_lab.run(runner,project,job,request,work,recorder(job))
    if kind == "provision_emulators":
        import adm_avd
        return adm_avd.provision(runner, work, project, job, request)
    if kind == "device_lab":
        import adm_device_lab as lab
        checkout = None
        if any(step["action"] == "maestro" for step in request["steps"]):
            checkout, sha = workspace(runner, project, job)
            if sha != request["sha"]:
                raise ValueError("Maestro source SHA differs from the approved APK")
        return lab.run_lab(runner, project, job, request, work, recorder(job), checkout)
    if kind == "ios_runtime":
        import adm_runtime
        return adm_runtime.ios(runner,project,request,work)
    if kind == "ios_install":
        import adm_ios
        return adm_ios.install(runner, project, request, work)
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
    review = request.get("regression_review") if kind == "tests" else None
    if review:
        import adm_regression as regression
        with database() as db:
            current = project_row(db, project["id"])
            if regression.review_target(db, current, sha, review["revision"], True) != review:
                raise ValueError("The approved regression validation target changed.")
    if not review and kind in ("auto", "build", "tests", "preflight", "publish", "rollback"):
        import adm_regression as regression
        def ensure_baseline(commit):
            try:
                git(runner, checkout, ["cat-file", "-e", commit + "^{commit}"], "Locate reviewed regression baseline")
            except Failed:
                if sources.managed(project):
                    with database() as db:
                        origin = sources.pinned(db, project, commit)
                    credentials = {k: v for k, v in sources.local_git_env().items() if k != "PATH"}
                else:
                    origin, credentials = project["repo"], git_credentials(runner, project)
                git(runner, checkout, ["fetch", "--no-tags", "--depth=1", "--", str(origin), commit],
                    "Fetch reviewed regression baseline", credentials)
        regression.check_commit(runner, checkout, project, sha, git, ensure_baseline)
    if kind == "auto":
        with database() as db:
            if not project_row(db, project["id"])["auto"]:
                return "Commit already processed"
    cwd = command_dir(checkout, project)
    toolchain.require_selected(runner, cwd, project)
    target = project["ota"]["environment"] if kind in ("classify_ota", "publish", "rollback") else None
    runner.env.update(secrets_for(runner, project, environment=target))
    runner.env.update(preflight.file_environment(runner, project))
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
    import adm_environment
    required = adm_environment.required(project, checkout)
    if required != set(project.get("required_env", ())):
        project = {**project, "required_env": sorted(required)}
    if kind == "classify_ota":
        preflight.requirements(runner, cwd, project)
        prepare(runner, checkout, cwd, project)
        classification = expo.classify(runner, cwd, project)
        clean_tracked(runner, checkout, sha)
        receipt = {"source_sha": sha, **classification}
        with database() as db:
            put_setting(db, "ota_classification:" + str(job["id"]), receipt)
        return receipt["classification"].replace("_", " ")
    if request.get("format") == "ios-app":
        import adm_ios
        preflight.requirements(runner, cwd, project)
        if kind == "preflight":
            adm_ios.preflight(runner, cwd, project)
            return "iOS toolchain and development signing passed preflight"
        adm_ios.configuration(project)
        prepare(runner, checkout, cwd, project)
        run_tests(runner, checkout, cwd, project, sha)
        path, info = adm_ios.build(runner, checkout, cwd, project, work, git,
                                   lambda: clean_tracked(runner, checkout, sha))
        runner.check()
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT cancel FROM jobs WHERE id=?", (job["id"],)).fetchone()["cancel"]:
                raise Cancelled("Cancelled")
            record_artifact(db, job, path, adm_ios.KIND, info)
            detail = "Local signed iOS app built and verified; no installation or publication."
            db.execute("UPDATE jobs SET state='success',detail=?,finished=? WHERE id=?", (detail, time.time(), job["id"]))
        return detail
    native = kind in ("build", "auto", "publish", "rollback") or (kind in ("tests", "preflight") and bool(project["android"]["maestro"]))
    with database() as db:
        import adm_keys
        signing_registered = any(row["name"] == "ADM_STORE_PASSWORD" for row in
                                 adm_keys.assigned(db, project["id"], project.get("_credential_environment")))
    preflight.requirements(runner, cwd, project, native=native or kind == "preflight", signing_registered=signing_registered)
    prepare(runner, checkout, cwd, project)
    if native or kind == "preflight":
        expo_config_preflight(runner, cwd, project)
    if kind == "preflight":
        if project["adapter"] in adapters.ANDROID:
            base = runner.env
            try:
                runner.env = {**base, **secrets_for(runner, project, {"ADM_STORE_PASSWORD", "ADM_KEY_PASSWORD"})}
                android.check_keystore(runner, project["android"], cwd)
            finally:
                runner.env = base
        return "Project environment and available toolchain passed preflight"
    if review:
        run_tests(runner, checkout, cwd, project, sha, steps=review["checks"])
        runner.check()
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT cancel FROM jobs WHERE id=?", (job["id"],)).fetchone()["cancel"]:
                raise Cancelled("Cancelled")
            regression.record_validation(db, project["id"], job, review)
            detail = "Required Regression Guard checks passed for the reviewed commit"
            db.execute("UPDATE jobs SET state='success',detail=?,finished=? WHERE id=?",
                       (detail, time.time(), job["id"]))
        return detail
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
    project["_credential_environment"] = request.get("credential_environment")
    runner = Runner(job, lock_fd, project_environment(project))
    runner.stop = lambda: STOP
    sleeper = None
    diagnostic = None
    try:
        with database() as db:
            prevent_sleep = setting(db, "prevent_sleep", False)
        if prevent_sleep and sys.platform == "darwin":
            sleeper = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())], stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
        if prevent_sleep and adm_platform.WINDOWS:
            adm_platform.adm_windows.stay_awake(True)
        import adm_resources
        with adm_resources.measured(project["id"], job["kind"]):
            detail = execute(job, runner, project, request)
        state = "skipped" if detail == "Commit already processed" else "success"
    except Exception as error:
        diagnostic = preflight.failure(error)
        with database() as db:
            stages = setting(db, "build_stages:" + str(job["id"]), [])
        if stages and stages[-1]["attempt"] == job["attempt"] and stages[-1]["status"] == "failed":
            stage = stages[-1]["stage"]
            diagnostic["stage"] = stage
            if stage in ("artifact_validation", "artifact_registration"):
                diagnostic.update(retryable=False, recovery="recover_compiled_apk")
        state = "cancelled" if isinstance(error, Cancelled) else "failed"
        if isinstance(error, (ValueError, Cancelled, Failed)) and not isinstance(error, (json.JSONDecodeError, UnicodeError)):
            detail = runner.redact(str(error))
        else:
            detail = f"{type(error).__name__}. Check local toolchain, config and file permissions."
        runner.log(detail)
    finally:
        if runner.credential_files:
            shutil.rmtree(runner.credential_files[0].parent, ignore_errors=True)
        if adm_platform.WINDOWS:
            adm_platform.adm_windows.stay_awake(False)
        if sleeper:
            sleeper.terminate()
            sleeper.wait()
    if state == "success" and runner.credential_ids:
        import adm_keys
        try:
            adm_keys.used(project["id"], runner.credential_ids)
        except sqlite3.Error:
            runner.log("Credential usage receipt could not be recorded")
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
        elif state == "failed" and diagnostic["retryable"] and job["kind"] in ("auto", "build", "tests", "fetch", "preflight") and job["attempt"] <= project["retries"]:
            state = "queued"
            runner_note = f"{detail} Retrying automatically."
            put_setting(db, "job_diagnostic:" + str(job["id"]), {**diagnostic, "recovery": "retry_scheduled"})
            db.execute("UPDATE jobs SET state=?,detail=?,available=? WHERE id=?",
                       (state, runner_note, now + 5 * 2 ** (job["attempt"] - 1), job["id"]))
            return
        if state == "failed" and job["kind"] in ("auto", "fetch") and not current["sha"]:
            db.execute("UPDATE projects SET poll_error=? WHERE id=?", (detail, project["id"]))
        if job["kind"] == "terminal":
            db.execute("DELETE FROM settings WHERE key=?", ("terminal_input:" + str(job["id"]),))
        put_setting(db, "job_diagnostic:" + str(job["id"]), diagnostic if state == "failed" else None)
        db.execute("UPDATE jobs SET state=?,detail=?,finished=? WHERE id=?", (state, detail, now, job["id"]))

def claim(once=False):
    now = time.time()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if not once:
            put_setting(db, "worker", {"pid": os.getpid(), "updated": now, "bundle_version": START_WORKER_VERSION,
                                       "script": str(HERE / "adm_worker.py"), "schema": SCHEMA_VERSION})
        if setting(db, "self_update_pending", None):
            return None
        if db.execute("PRAGMA user_version").fetchone()[0] != SEALED:
            import adm_recover
            if not adm_recover.needed(adm_recover.journal()):  # The install is finished, by commit or recovery.
                seal(db)
        if setting(db, "restart_requested", False):
            put_setting(db, "restart_requested", False)
            return "restart"
        if setting(db, "paused", False):
            return None
        archived = setting(db, "archived_projects", {})
        for row in db.execute("SELECT id,config FROM projects WHERE next_poll<=?", (now,)).fetchall():
            project = json.loads(row["config"])
            if row["id"] in archived:
                continue
            if sources.managed(project):
                if project.get("source_refresh") != "automatic":
                    continue
                poll_kind = "fetch"
            elif project["auto"]:
                poll_kind = "auto"
            else:
                continue
            db.execute("UPDATE projects SET next_poll=? WHERE id=?", (now + project["poll_seconds"], row["id"]))
            if db.execute("SELECT 1 FROM jobs WHERE project=? AND kind=? AND state IN ('queued','running','publishing')",
                          (project["id"], poll_kind)).fetchone():
                continue
            try:
                queue(db, project, poll_kind)
            except sqlite3.IntegrityError:
                continue
        workflow.skip_blocked(db, now)
        import adm_resources
        # A build without enough disk waits; work that needs little space goes ahead of it.
        for job in db.execute("""SELECT * FROM jobs AS candidate WHERE state='queued' AND cancel=0 AND available<=?
                            AND (json_extract(candidate.request,'$.after_job') IS NULL OR EXISTS (
                              SELECT 1 FROM jobs AS parent WHERE parent.id=json_extract(candidate.request,'$.after_job')
                              AND parent.state='success'))
                            ORDER BY (kind='auto'),id""", (time.time(),)).fetchall():
            shortage = adm_resources.shortage(db, job)
            if shortage:
                if job["detail"] != shortage:
                    db.execute("UPDATE jobs SET detail=? WHERE id=?", (shortage, job["id"]))
                continue
            detail = "" if job["detail"].startswith(adm_resources.WAITING) else job["detail"]
            db.execute("UPDATE jobs SET state='running',attempt=attempt+1,started=?,detail=? WHERE id=?", (now, detail, job["id"]))
            return {**dict(job), "attempt": job["attempt"] + 1, "detail": detail}

def recover():
    private_inputs = ROOT / "private-process-inputs"
    if private_inputs.is_dir() and private_inputs.resolve() == private_inputs:
        shutil.rmtree(private_inputs)
    with database() as db:
        db.execute("UPDATE releases SET state='uncertain' WHERE state='submitting'")
        db.execute("UPDATE jobs SET state='uncertain',detail='Worker interrupted during Expo publication. Reconcile the receipt.',finished=? WHERE state='publishing'",
                   (time.time(),))
        import adm_recovery
        for row in db.execute("SELECT * FROM jobs WHERE state='running' AND kind IN ('build','auto') AND cancel=0").fetchall():
            if adm_recovery.retained(db, row):
                diagnostic = {"code": "validation_interrupted", "stage": "artifact_validation",
                              "retryable": False, "recovery": "recover_compiled_apk"}
                put_setting(db, "job_diagnostic:" + str(row["id"]), diagnostic)
                db.execute("""UPDATE jobs SET state='failed', finished=?,
                            detail='Compilation was retained. Recover and verify the APK without rebuilding.' WHERE id=?""",
                           (time.time(), row["id"]))
        placeholders = ",".join("?" for _ in NON_REPLAYABLE)
        db.execute(f"""UPDATE jobs SET state=CASE WHEN cancel=1 THEN 'cancelled' WHEN kind IN ({placeholders}) THEN 'failed'
                    WHEN attempt>json_extract(snapshot,'$.retries') THEN 'failed' ELSE 'queued' END,
                    detail='Worker interrupted. Check the job before retrying any external action.',available=?,
                    finished=CASE WHEN cancel=1 OR kind IN ({placeholders})
                                  OR attempt>json_extract(snapshot,'$.retries') THEN ? END WHERE state='running'""",
                   (*NON_REPLAYABLE, time.time(), *NON_REPLAYABLE, time.time()))


def recover_device_network():
    import adm_device_lab as lab
    with database() as db:
        pending = []
        for entry in db.execute("SELECT key FROM settings WHERE key LIKE 'device_lab_network:%' AND value <> 'null'"):
            _, project_id, role = entry["key"].split(":")
            pair = setting(db, "device_lab:" + project_id, {})
            if pair and role in pair:
                pending.append((project_row(db, project_id), role, pair[role]))
    for project, role, row in pending:
        try:
            lab.restore_network(project["id"], role, row, configured_env(project["env"]))
        except (ValueError, OSError, subprocess.TimeoutExpired):
            continue

def run_worker(once=False, wait_lock=False):
    if bundle_version() != START_WORKER_VERSION:
        raise ValueError("Start the worker from the currently installed ADM bundle.")
    # The migrator takes the same lock as the scheduler. Open the database
    # before acquiring that lock and before recovering or claiming any job.
    if worker_active() and not wait_lock:
        return
    while not STOP:
        try:
            with database():
                pass
            break
        except MigrationError:
            if not wait_lock or not worker_active():
                raise
            time.sleep(2)
    if STOP:
        return
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(ROOT / "worker.lock", os.O_CREAT | os.O_RDWR, 0o600)
    cloud_stop = threading.Event()
    cloud_thread = None
    try:
        while True:
            try:
                take_lock(fd)
                break
            except BlockingIOError:
                if not wait_lock or STOP:
                    return
                time.sleep(2)
        recover()
        recover_device_network()
        if not once:
            import adm_cloud
            cloud_thread = threading.Thread(target=adm_cloud.automation_loop, args=(cloud_stop,), daemon=True,
                                            name="adm-cloud")
            cloud_thread.start()
            import adm_owner_channel
            import adm_remote_approvals
            threading.Thread(target=adm_remote_approvals.loop, args=(cloud_stop,), daemon=True, name="adm-approvals").start()
            threading.Thread(target=adm_owner_channel.loop, args=(cloud_stop,), daemon=True, name="adm-owner-channel").start()
            import adm_ai_bridge
            import adm_autopilot
            import adm_full
            threading.Thread(target=adm_autopilot.loop, args=(cloud_stop,), daemon=True, name="adm-autopilot").start()
            threading.Thread(target=adm_full.revive, args=(cloud_stop,), daemon=True, name="adm-keep-running").start()
            threading.Thread(target=adm_ai_bridge.loop, args=(cloud_stop,), daemon=True, name="adm-questions").start()
        while not STOP:
            job = claim(once)
            if job == "restart":
                cloud_stop.set()
                if cloud_thread:
                    cloud_thread.join(timeout=2)
                os.execv(sys.executable, [sys.executable, *sys.argv])
            if job:
                process(job, fd)
            if once:
                return
            if not job:
                time.sleep(1)
    finally:
        cloud_stop.set()
        if cloud_thread:
            cloud_thread.join(timeout=2)
        os.close(fd)

def ensure_worker(*, allow_update=False):
    if not allow_update:
        with database() as db:
            if setting(db, "self_update_pending", None):
                return
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    if worker_active():
        return
    path = ROOT / "worker-output.log"
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "ab") as output:
        subprocess.Popen([sys.executable, str(HERE / "adm_worker.py"), "worker"], stdin=subprocess.DEVNULL,
                         stdout=output, stderr=output, start_new_session=True, env={**os.environ, "ADM_DATA_DIR": str(ROOT)})

def lock_held(path):
    try:
        with path.open("r") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        return False
    return False


def worker_active():
    return lock_held(ROOT / "worker.lock")

def launch_agent_path():
    return pathlib.Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")


def starts_at_login():
    return bool(adm_platform.adm_windows.login_command(LABEL)) if adm_platform.WINDOWS else launch_agent_path().is_file()


def launchctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, timeout=10, check=False)


def service_python():
    """The Python of the login service. The desktop app starts with the first python3 it finds, often one without the MCP package;
    the service must not move there, because an update checks ADM's MCP server with it."""
    choices = [sys.executable]
    with contextlib.suppress(OSError, ValueError, LookupError, TypeError, plistlib.InvalidFileException):
        choices.insert(0, plistlib.loads(launch_agent_path().read_bytes())["ProgramArguments"][0])
    choices += [str(pathlib.Path.home() / place / "bin/python") for place in (".venvs/adm-qa", ".adm-mcp")]
    for choice in choices:
        with contextlib.suppress(OSError, TypeError, subprocess.SubprocessError):
            if not subprocess.run([choice, "-c", "import mcp"], stdin=subprocess.DEVNULL, capture_output=True, timeout=20).returncode:
                return choice
    return sys.executable


def windows_start(enable):
    """At login pythonw starts adm_windows.py, which starts the worker without a window."""
    if ROOT != DEFAULT_ROOT:
        raise ValueError("Login automation belongs to the installed ADM. This run uses isolated state.")
    words = [str(pathlib.Path(sys.executable).with_name("pythonw.exe")), str(HERE / "adm_windows.py"), str(HERE / "adm_worker.py"), "worker", "--wait-lock"]
    adm_platform.adm_windows.at_login(LABEL, subprocess.list2cmdline(words) if enable else None)


def launch_agent(enable, *, remove=True):
    if adm_platform.WINDOWS:
        return windows_start(enable)
    if sys.platform != "darwin":
        raise ValueError("Login automation requires macOS launchd")
    if ROOT != DEFAULT_ROOT:
        raise ValueError("Login automation belongs to the installed ADM. This run uses isolated state.")
    path = launch_agent_path()
    target = f"gui/{os.getuid()}"
    service = target + "/" + LABEL
    loaded = launchctl("print", service)
    if not enable:
        if loaded.returncode == 0 and launchctl("bootout", service).returncode:
            raise ValueError("Could not unload ADM's login agent in the current macOS user session.")
        if remove:
            path.unlink(missing_ok=True)
        return
    data = {
        "Label": LABEL, "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 10,
        "ProgramArguments": [service_python(), str(HERE / "adm_worker.py"), "worker", "--wait-lock"],
        "EnvironmentVariables": {"PATH": configured_env()["PATH"], "ADM_DATA_DIR": str(ROOT)},
    }
    if path.is_file() and loaded.returncode == 0:
        try:
            current = plistlib.loads(path.read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            current = {}
        arguments_match = current.get("ProgramArguments") == data["ProgramArguments"]
        state_matches = current.get("EnvironmentVariables", {}).get("ADM_DATA_DIR") == str(ROOT)
        # launchd may still be using stale arguments after a plist was edited.
        if arguments_match and state_matches and all(arg.encode() in loaded.stdout for arg in data["ProgramArguments"][:2]):
            return
        launch_agent(False, remove=False)
    path.parent.mkdir(exist_ok=True, parents=True)
    staged = path.with_suffix(".plist.new")
    try:
        staged.write_bytes(plistlib.dumps(data))
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)
    if launchctl("bootstrap", target, str(path)).returncode:
        raise ValueError("launchd could not load ADM's login agent. Check its status before resuming the queue.")


def worker_identity(record):
    pid = record.get("pid")
    if type(pid) is not int or pid <= 1:
        return False
    if adm_platform.WINDOWS:
        return str(HERE / "adm_worker.py") + " worker" in adm_platform.adm_windows.processes().get(pid, (0, ""))[1].replace('"', "")
    proc = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "uid=", "-o", "command="],
                          text=True, capture_output=True, timeout=5, check=False)
    fields = proc.stdout.strip().split(maxsplit=1)
    script = str(HERE / "adm_worker.py")
    return (proc.returncode == 0 and len(fields) == 2 and fields[0] == str(os.getuid())
            and script + " worker" in fields[1])


def shutdown_worker(heartbeat):
    if not worker_active():
        return
    if worker_identity(heartbeat):
        with contextlib.suppress(ProcessLookupError):
            os.kill(heartbeat["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 12
    while worker_active() and time.monotonic() < deadline:
        time.sleep(0.15)
    if worker_active():
        raise ValueError("ADM worker lock is still held. Stop the old worker and its supervised commands before retrying.")


def installed_tunnel():
    import adm_permissions as permissions
    if not permissions.service_running():
        return None
    script = str(HERE / "mcp_server.py").encode()
    for name in permissions.PREFIXES:
        try:
            source, _ = permissions.read_config(permissions.tunnel_file(name))
            permissions.edit_config(source, name)
            if any(script in line and not line.lstrip().startswith(b"#") for line in source.encode().splitlines()):
                return name
        except (OSError, ValueError):
            continue
    raise ValueError("The running Homebrew tunnel does not identify the installed ADM stdio script. Review its local configuration.")


def update_progress(target, phase, **fields):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        pending = setting(db, "self_update_pending", None)
        if not pending or pending["target"] != target:
            raise ValueError("The ADM update reservation changed.")
        put_setting(db, "self_update_pending", {**pending, "phase": phase, "error": None, **fields})


def prepare_update(data):
    if data.get("current") != START_WORKER_VERSION or not START_WORKER_VERSION:
        raise ValueError("Prepare the update from the running signed ADM bundle.")
    target = data["target"]
    with database() as db:
        pending = setting(db, "self_update_pending", None)
    if not pending:
        call("self_update_begin", data)
    elif pending["target"] != target or pending["current"] != START_WORKER_VERSION:
        raise ValueError("A different ADM update is already reserved.")
    try:
        tunnel = installed_tunnel()
        agent = launch_agent_path().is_file() or (sys.platform == "darwin"
                                                    and launchctl("print", f"gui/{os.getuid()}/{LABEL}").returncode == 0)
        update_progress(target, "stopping_worker", login_agent=agent, tunnel=tunnel)
        with database() as db:
            heartbeat = setting(db, "worker", {})
        if agent:
            launch_agent(False, remove=False)
        shutdown_worker(heartbeat)
        deadline = time.monotonic() + 12
        while lock_held(ROOT / "tty.lock") and time.monotonic() < deadline:
            time.sleep(0.15)
        if lock_held(ROOT / "tty.lock"):
            raise ValueError("The interactive terminal broker did not stop. Close ADM terminal sessions and retry.")
        update_progress(target, "backing_up")
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            backup = backup_database(ROOT / "jobs.sqlite")
        update_progress(target, "ready_to_install", backup=backup)
    except (ValueError, OSError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        reason = str(error) if isinstance(error, ValueError) else "Could not stop the worker or back up its database."
        update_progress(target, "preparation_failed", error=reason)
        raise ValueError(reason) from None
    return True


@contextlib.contextmanager
def update_lock():
    with (ROOT / "self-update.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another ADM update check is in progress.") from None
        yield


def finish_update(version, pending):
    import adm_permissions as permissions
    target = pending["target"]
    try:
        update_progress(target, "checking_database")
        with database() as db:
            check_integrity(db)
        update_progress(target, "starting_worker")
        if pending.get("login_agent", starts_at_login()):
            launch_agent(True)
        ensure_worker(allow_update=True)
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            with database() as db:
                heartbeat = setting(db, "worker", {})
            if (heartbeat.get("bundle_version") == version and heartbeat.get("schema") == SCHEMA_VERSION
                    and worker_active() and worker_identity(heartbeat)):
                break
            time.sleep(0.2)
        else:
            raise ValueError("The new ADM worker did not report a matching version and schema.")
        if pending.get("tunnel"):
            update_progress(target, "restarting_tunnel")
            name = pending["tunnel"]
            if name != installed_tunnel():
                raise ValueError("Start the configured ADM tunnel service and retry the health check.")
            started = time.time()
            restarted = permissions.restart(name)
            deadline = time.monotonic() + 10  # For a moment after a start, macOS reports "xpcproxy" and not "running".
            while not restarted or not permissions.service_running():
                if not restarted or time.monotonic() > deadline:
                    raise ValueError("Homebrew could not restart the configured ADM tunnel service.")
                time.sleep(0.1)
            with database() as db:
                put_setting(db, "mcp_restarted:" + name, started)
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            current = setting(db, "self_update_pending", None)
            if not current or current["target"] != version:
                raise ValueError("The ADM update reservation changed.")
            put_setting(db, "paused", current["was_paused"])
            put_setting(db, "restart_requested", False)
            put_setting(db, "self_update_pending", None)
            put_setting(db, "self_update_health", {"version": version, "schema": SCHEMA_VERSION,
                                                   "tunnel_restarted": bool(current.get("tunnel")), "finished": time.time()})
    except (ValueError, OSError, sqlite3.Error, subprocess.TimeoutExpired) as error:
        reason = str(error) if isinstance(error, ValueError) else "The post-install health check could not complete."
        update_progress(target, "health_check_failed", error=reason)
        raise ValueError(reason) from None


def choose_files(multiple):
    """The Mac's own file dialog. An empty list means the owner cancelled."""
    if adm_platform.WINDOWS:
        return adm_platform.adm_windows.choose_files(multiple)
    script = ("set found to choose file with prompt \"Choose what to upload\"" + (" with multiple selections allowed" if multiple else "")
              + "\nif class of found is not list then set found to {found}\nset out to \"\"\nrepeat with one in found\nset out to out & POSIX path of one & linefeed\nend repeat\nreturn out")
    done = subprocess.run(["/usr/bin/osascript", "-e", script], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=600)
    return [line for line in done.stdout.splitlines() if line] if done.returncode == 0 else []


LOCAL_HOST_ACTIONS = ("host_access_status", "host_access_set", "host_terminal_mode", "host_emergency_stop",
                      "host_registration_revoke", "host_terminal_sessions", "host_terminal_open", "host_terminal_control",
                      "host_maintenance_status", "host_source_access", "host_maintenance_start", "host_maintenance_reconnect",
                      "full_terminal_status", "full_terminal_set", "full_terminal_tunnel", "full_terminal_run", "full_terminal_job",
                      "terminal_tab", "finder", "autopilot_status", "autopilot_start", "autopilot_stop", "autopilot_remove",
                      "autopilot_setup", "autopilot_setup_act", "autopilot_setup_save", "autopilot_rehearse",
                      "space_list", "space_remove", "autopilot_login_accept",
                      "autopilot_enable", "autopilot_resume", "autopilot_chat_stop", "autopilot_chat_allow", "always_status", "always_set",
                      "accounts_status", "accounts_access", "accounts_choose", "accounts_remove", "accounts_add", "accounts_sign_in", "accounts_cancel",
                      "chrome_windows", "chrome_choose", "chrome_open", "chrome_add", "chrome_allow", "chrome_setup", "chrome_state")


def local_host_action(action, data):
    """Owner controls that must keep working when the MCP connection is gone (Settings → MCP permissions)."""
    import adm_host
    import adm_native_terminal as native
    import adm_self_update as updater
    if action == "host_access_status":
        return {**adm_host.status(), "terminal": native.diagnostics() if data.get("diagnose") else None}
    if action == "host_access_set":
        return adm_host.configure(data.get("enabled"), data.get("confirmed"), data.get("revision"),
                                  data.get("default_profile", "full_development"), data.get("terminal_mode"))
    if action in ("always_status", "always_set"):
        import adm_always
        return adm_always.status() if action == "always_status" else adm_always.configure(data.get("projects"), data.get("on"), data.get("confirmed"))
    if action.startswith("chrome_"):
        import adm_chrome as chrome
        return {"chrome_windows": chrome.windows, "chrome_choose": lambda: chrome.choose(data["project"], data["profile"]),
                "chrome_open": lambda: chrome.show(data["profile"], data.get("address", "")), "chrome_add": chrome.add,
                "chrome_allow": lambda: chrome.allow(data["profile"], data.get("sites"), data.get("confirmed")),
                "chrome_setup": lambda: chrome.setup(data["profile"], data.get("step"), data.get("site", "")),
                "chrome_state": lambda: chrome.state(data["profile"])}[action]()
    if action.startswith("accounts_"):
        import adm_accounts as accounts
        service = data.get("service", "github")
        return {"accounts_status": lambda: accounts.status(service), "accounts_access": lambda: accounts.overview(service),
                "accounts_choose": lambda: accounts.choose(service, data["project"], data["account"]),
                "accounts_remove": lambda: accounts.remove(service, data["account"], data.get("confirmed")),
                "accounts_add": lambda: accounts.add(service, data.get("value")),
                "accounts_sign_in": accounts.start, "accounts_cancel": accounts.cancel}[action]()
    if action in ("space_list", "space_remove"):
        import adm_storage
        return adm_storage.surplus() if action == "space_list" else adm_storage.remove(data.get("digest"), data.get("confirmed"))
    if action.startswith("autopilot"):
        import adm_autopilot
        import adm_setup
        if action == "autopilot_setup":
            return adm_setup.status()
        if action == "autopilot_login_accept":
            import adm_logins
            adm_logins.accept(data["project"], data["service"])
            return adm_setup.status()
        if action == "autopilot_setup_act":
            return adm_setup.act(data["item"])
        if action == "autopilot_setup_save":
            return adm_setup.save(data["project"], data.get("backend"), data.get("accounts"), data.get("sites"))
        if action == "autopilot_rehearse":
            return adm_setup.rehearse(data["project"], data.get("confirmed"))
        if action == "autopilot_start":
            return adm_autopilot.start(data["project"], data.get("goal"), data.get("confirmed"), data.get("minutes"))
        if action == "autopilot_resume":
            return adm_autopilot.resume(data["job"], data.get("minutes"), data.get("confirmed"))
        if action == "autopilot_enable":
            return adm_autopilot.enable(data.get("on"), data.get("confirmed"))
        if action == "autopilot_stop":
            return adm_autopilot.stop(data["job"])
        if action in ("autopilot_chat_stop", "autopilot_chat_allow"):
            import adm_chats
            (adm_chats.stop if action.endswith("stop") else adm_chats.allow)(data["id"], data.get("confirmed"))
            return adm_autopilot.status()
        if action == "autopilot_remove":
            adm_autopilot.remove(data["job"])
        return adm_autopilot.status()
    if action.startswith("full_terminal"):
        import adm_full
        if action == "full_terminal_status":
            return adm_full.status()
        if action == "full_terminal_set":
            return adm_full.configure(data.get("enabled"), data.get("folders", {}), data.get("revision"), data.get("confirmed"))
        if action == "full_terminal_tunnel":
            return adm_full.set_tunnel(data.get("on"), data.get("confirmed"))
        if action == "full_terminal_run":
            return adm_full.start(data["project"], data["command"], data.get("cwd"), data.get("name") or "")
        if action == "full_terminal_job":
            job, operation = data["job"], data["operation"]
            if operation == "read":
                return adm_host.job(job, data.get("offset", 0))
            if operation == "keep":
                return adm_full.mark(job, data.get("keep"))
            if operation == "again":
                return adm_full.again(job)
            if operation == "stop":
                return adm_host.cancel_job("owner", job)
            raise ValueError("Unsupported command operation")
        raise ValueError("Unsupported terminal action")
    if action == "finder":
        import adm_finder
        return adm_finder.run(data)
    if action == "terminal_tab":  # Without a project it is one of the owner's own tabs.
        import adm_shell
        project = data.get("project") or adm_shell.OWNER
        own = project == adm_shell.OWNER
        until = time.monotonic() + (1.5 if data["operation"] == "read" and data.get("wait") is True else 0)
        while True:  # Each call from the window starts a new process, so one that finds nothing new waits a moment for it.
            page = adm_shell.request(data["operation"], {**data, "project": project, "host": own or data.get("host") is True, "full": own}, {"source": "local"})
            if time.monotonic() >= until or page["output"] or page["status"] != "running":
                return page
            time.sleep(.03)
    if action == "host_terminal_mode":
        return adm_host.set_terminal_mode(data.get("mode"))
    if action == "host_emergency_stop":
        return adm_host.emergency_stop(data.get("confirmed"), data.get("stop_tunnel") is True)
    if action == "host_registration_revoke":
        return adm_host.revoke_registration(data.get("project"), data.get("confirmed"))
    if action == "host_terminal_sessions":
        return native.listing()
    if action == "host_terminal_open":
        return native.open_session(data.get("project") or "owner", data.get("name") or "Owner", data.get("cwd"), actor="owner")
    if action == "host_terminal_control":
        session, operation = data.get("session"), data.get("operation")
        if operation in ("takeover", "release"):
            return native.owner_control(session, operation == "takeover")
        if operation == "interrupt":
            return native.interrupt(None, session, remote=False)
        record = native.meta(session)
        return native.manage(record["project"], session, operation, remote=False)
    if action == "host_maintenance_status":
        # Lightweight connection evidence on every status refresh; full probe on demand.
        return {"state": updater.state(), "log": updater.log_tail(data.get("offset", 0)),
                "health": adm_host.health() if data.get("health") else
                {"installed_app_version": adm_host.installed_version(), "running_bundle_version": START_WORKER_VERSION,
                 "connection": adm_host.connection_status()[0]}}
    if action == "host_source_access":
        return updater.source_access()
    if action == "host_maintenance_reconnect":
        if data.get("confirmed") is not True:
            raise ValueError("Confirm the tunnel restart locally.")
        return adm_host.restart_service("owner", "tunnel")
    if action == "host_maintenance_start":
        if data.get("confirmed") is not True:
            raise ValueError("Confirm the ADM maintenance run locally")
        return updater.start("owner", data.get("mode", "update"), data.get("ref", "main"), local=True,
                             commit=data.get("commit"))
    raise ValueError("Unsupported host action")


def diagnostics(project):
    env = project_environment(project) if project else configured_env()
    names = ("git", "node", "npm", "java", "javac", "gradle", "adb", "apksigner", "apkanalyzer",
             "emulator", "maestro", "gh", "eas", "xcodebuild", "flutter", "cargo")
    result = {name: android.tool(env, name, required=False) for name in dict.fromkeys((*names, *android.QA_CLI_TOOLS))}
    inventory = android.qa_tool_inventory(env)
    result.update({f"{name} (desktop)": "Installed" if installed else None
                   for name, installed in inventory["desktop"].items()})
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

UI_PAGES = ("Dashboard", "Projects", "Builds", "Testing", "Browser", "AI Workspace", "Settings")
UI_VISUAL_PAGES = UI_PAGES
UI_OPEN = ("Dashboard", "Builds")  # The others can show private values: their pictures need the privacy mask.
UI_TARGET = re.compile(r"(?:nav-(?:dashboard|projects|builds|testing|browser|ai-workspace|settings)|tab-[a-z0-9-]{1,40}|job-[1-9][0-9]{0,15}|log-filter|source-type|project-(?:enroll|name|source-location|branch|adapter|environment))")


def ui_interaction(operation, value, details):
    if operation == "navigate" and value in UI_PAGES or operation == "log_filter" and (
            isinstance(value, str) and len(value) <= 120 and all(ord(c) >= 32 for c in value)):
        return {"value": value}
    if operation in ("screenshot", "hierarchy") and not details:
        return {}
    if operation == "navigate":
        raise ValueError("Choose one of these pages: " + ", ".join(UI_PAGES) + ". Files, Terminal and Accounts stay with the owner; Files and Terminal have their own tools.")
    if not isinstance(details, dict):
        raise ValueError("Provide explicit interaction parameters")
    if operation == "click" and set(details) == {"target"} and isinstance(details["target"], str) and UI_TARGET.fullmatch(details["target"]):
        return details
    if operation == "type" and set(details) == {"target", "text"} and details["target"] == "log-filter":
        ui_interaction("log_filter", details["text"], {})
        return details
    if operation == "scroll" and set(details) == {"region", "pixels"} and details["region"] in ("content", "logs"):
        integer(details["pixels"], -1200, 1200, "Scroll pixels")
        return details
    if operation == "shortcut" and set(details) == {"key"} and details["key"] in ("find", "escape", "home", "end"):
        return details
    if operation == "drag" and set(details) == {"source", "target"} and details["target"] == "nav-builds":
        source = details["source"]
        if isinstance(source, str) and source.startswith("job-") and UI_TARGET.fullmatch(source):
            return details
    raise ValueError("Unsupported ADM UI interaction or parameters")


def ui_control(action, data):
    """A bounded mailbox for the actual ADM webview."""
    capture = action == "ui_control_capture"
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project = data["project"]
        if project == UI_ALL:
            # The All Projects view is enabled and driven only by the local webview.
            if action not in ("ui_control_enable", "ui_control_poll", "ui_control_ack", "ui_control_capture") or data.get("_actor"):
                raise ValueError("Unsupported UI bridge request")
        else:
            project = project_row(db, project)["id"]
            if action in ("ui_control_submit", "ui_control_status", "ui_control_screen") \
                    and not ui_live(setting(db, "ui_control:" + project, {})) and ui_live(setting(db, "ui_control:" + UI_ALL, {})):
                # All Projects shows every project, so the caller must hold UI control for every one of them.
                ids = {row["id"] for row in db.execute("SELECT id FROM projects")}
                if not ids <= set(data.get("covers") or ()):
                    raise ValueError("Remote UI control in All Projects needs control_adm_ui granted for every configured project. "
                                     "Select this project in ADM to control it alone.")
                project = UI_ALL
        key = "ui_control:" + project
        state = setting(db, key, {})
        if "enabled" not in state:  # Trusted Agent Mode includes this window. The owner's own switch on the page wins.
            import adm_policy
            state = {**state, "enabled": adm_policy.all_on(db)}
        now = time.time()
        command = state.get("command")
        if action == "ui_control_enable":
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
            if command and command["state"] in ("pending", "dispatched") and command["expires"] < now:
                command["state"] = "expired"
            if (command and command["state"] == "pending" and page is not None and data.get("ready") is True
                    and (command["operation"] in ("hierarchy", "screenshot") or data.get("interactive", True) is True)):
                command.update(state="dispatched", dispatched_page=page)
                put_setting(db, key, state)
                return {"enabled": True, "command": command}
        elif action in ("ui_control_ack", "ui_control_capture"):
            if (not state.get("enabled") or not command or command["id"] != data.get("id")
                    or command["state"] != "dispatched" or command["expires"] < now):
                raise ValueError("No matching in-flight UI operation")
            if capture:
                if command["operation"] != "screenshot" or command["dispatched_page"] not in UI_VISUAL_PAGES:
                    raise ValueError("This ADM page cannot be captured")
                if command["dispatched_page"] not in UI_OPEN and data.get("redacted") is not True:
                    raise ValueError("A picture of this page requires the desktop privacy mask")
            else:
                applied = data.get("applied") is True
                result = data.get("result")
                if result is not None:
                    if not isinstance(result, dict) or len(encode(result)) > 24000:
                        raise ValueError("Invalid desktop interaction receipt")
                    command["result"] = result
                command.update(state="applied" if applied else "rejected", finished=now,
                               page=data.get("page") if data.get("page") in UI_PAGES else None)
                if applied and command["operation"] == "screenshot":
                    path = ui_screenshot_path(project, command["id"])
                    if data.get("verified") is not True or not path.is_file():
                        command["state"] = "rejected"
                    else:
                        command["screenshot"] = {"sha256": digest_file(path), "bytes": path.stat().st_size}
        elif action == "ui_control_submit":
            if not state.get("enabled") or now - state.get("heartbeat", 0) > 15 or state.get("page") not in UI_PAGES:
                raise ValueError("Open ADM and enable remote UI control locally for this project or All Projects")
            if command and command["state"] in ("pending", "dispatched") and command["expires"] >= now:
                raise ValueError("A UI operation is already in flight")
            operation = data.get("operation")
            params = ui_interaction(operation, data.get("value"), data.get("interaction"))
            if operation in ("hierarchy", "screenshot") and state["page"] not in UI_VISUAL_PAGES:
                raise ValueError("Switch to a supported ADM page before capturing evidence")
            if operation == "click" and (params["target"].startswith("project-") or params["target"] == "source-type") and state["page"] != "Projects":
                raise ValueError("Open Projects before interacting with enrollment controls")
            state["command"] = {"id": os.urandom(16).hex(), "operation": operation,
                                **params, "state": "pending", "expires": now + 15}
        elif action == "ui_control_status":
            receipt = None
            if command:
                receipt = {key: command[key] for key in ("id", "operation", "state", "finished", "page", "result", "screenshot") if key in command}
                if command["state"] in ("pending", "dispatched") and command["expires"] < now:
                    receipt["state"] = "expired"
            return {"enabled": bool(state.get("enabled")),
                    "connected": now - state.get("heartbeat", 0) <= 15,
                    "page": state.get("page"), "command": receipt}
        elif action == "ui_control_screen":
            receipt = command and command.get("screenshot")
            if not state.get("enabled") or not receipt or command["state"] != "applied" or command["id"] != data.get("id"):
                raise ValueError("No verified ADM screenshot for that interaction")
            path = ui_screenshot_path(project, command["id"])
            if not path.is_file() or path.stat().st_size != receipt["bytes"] or digest_file(path) != receipt["sha256"]:
                raise ValueError("ADM screenshot changed or is unavailable")
            return base64.b64encode(path.read_bytes()).decode("ascii")
        else:
            raise ValueError("Unsupported UI bridge request")
        if not capture:
            if command and (action in ("ui_control_enable", "ui_control_submit") or command["state"] in ("expired", "rejected")):
                if command["operation"] == "screenshot":
                    ui_screenshot_path(project, command["id"]).unlink(missing_ok=True)
            put_setting(db, key, state)
            if action == "ui_control_poll":
                return {"enabled": True, "command": None}
            if action == "ui_control_submit":
                return {"id": state["command"]["id"], "state": "pending"}
            return {"enabled": bool(state.get("enabled"))}

    import adm_screen
    raw = adm_screen.capture(data.get("pid"))
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        latest = setting(db, key, {}).get("command")
        if not latest or latest["id"] != command["id"] or latest["state"] != "dispatched" or latest["expires"] < time.time():
            raise ValueError("The ADM screenshot request expired")
        path = ui_screenshot_path(project, command["id"])
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(raw)
    return True


UI_ALL = "*"


def ui_live(state):
    return bool(state.get("enabled")) and time.time() - state.get("heartbeat", 0) <= 15


def ui_screenshot_path(project, ticket):
    return ROOT / "ui-evidence" / ("all-projects" if project == UI_ALL else project) / (ticket + ".png")


def attention():
    """Everything waiting on the owner, from the existing queues. Deciding stays in each module's own review."""
    import adm_ai_bridge as bridge
    import adm_policy as policy
    import adm_release_approval as releases
    import adm_settings_review as reviews
    items, since = [], policy.cleared()
    with database() as db:
        projects = [project_row(db, row["id"]) for row in db.execute("SELECT id FROM projects ORDER BY rowid")]
        staged = {p["id"] for p in projects if setting(db, sources.key(p, "pending"), None)}
        asked = {p["id"] for p in projects if setting(db, "ai_bridge:" + p["id"], None)}
    for project in projects:
        add = lambda kind, title, project=project: items.append({"project": project["id"], "kind": kind, "title": title})
        if project["id"] in staged:
            add("source", "An incoming source revision is ready for review.")
        elif project["poll_error"]:
            add("source", project["poll_error"])
        for row in releases.status(project["id"]):
            if row["state"] == "pending":
                add("release", "Release request: " + row["kind"].replace("_", " "))
        if project["id"] in asked:
            for row in bridge.status(project["id"])["requests"]:
                if row["created"] > since and row["policy_current"] and (row["owner_approval_required"] and row["state"] in ("deferred", "owner_notified", "awaiting_chat")
                                              or row["state"] in ("deferred", "failed") and row["created"] > time.time() - 86400):
                    add("question", row["request"]["question"])
    for row in policy.requests():
        if row["state"] == "pending":
            items.append({"project": row["project"], "kind": "permission",
                          "title": f"{row['agent']} wants to use {policy.named(row['operation'])}"})
    for row in reviews.listing():
        if row["state"] == "pending":
            items.append({"project": None if row["scope"] == "*" else row["scope"], "kind": "settings",
                          "title": "Settings change: " + row["kind"].replace("_", " ")})
    return items


def call(action, data):
    def queue_requested(db, project, kind, request=None):
        request = dict(request or {})
        if data.get("_actor"):
            import adm_permissions
            operation = adm_permissions.JOB_OPERATIONS[kind]
            if kind == "device_lab":
                if request.get("physical_devices"):
                    operation = "run_assigned_device"
                elif any(step["action"] == "gallery_remove" for step in request["steps"]):
                    operation = "remove_test_media"
            request["_authorization"] = adm_permissions.authorize_job(db, project["id"], data["_actor"], operation)
        return queue(db, project, kind, request)

    if action == "enroll_project":
        return sources.enroll(data)
    if action == "attention":
        if data.get("_actor"):
            raise ValueError("The approval inbox is local to ADM.")
        return attention()
    if action in ("source_status", "source_stage", "source_apply", "source_reject", "source_approve"):
        with database() as db:
            project = project_row(db, data["project"])
            if action == "source_status":
                return sources.status(db, project, data.get("sha"), local=not data.get("_actor"))
            if not sources.managed(project) or data.get("_actor") or data.get("confirmed") is not True:
                raise ValueError("Review and approve this enrolled source locally in ADM.")
            if setting(db, "self_update_pending", None):
                raise ValueError("Finish the ADM update before changing the source.")
        if action == "source_stage":
            if sources.kind(project) not in (*sources.ARCHIVES, "local_git"):
                raise ValueError("Refresh the approved local path for this source type.")
            sources.refresh(project, data)
        elif action == "source_apply":
            sources.apply_candidate(project, data["sha"], data.get("checksum"), data["expected_sha"], data.get("review"))
            if sources.kind(project) == "local_git":
                with contextlib.suppress(ValueError):  # Re-verify through the normal refresh, unless one is already queued.
                    call("queue", {"project": project["id"], "kind": "fetch"})
        elif action == "source_reject":
            sources.reject_candidate(project, data["review"])
        else:
            sources.approve(project, data["sha"])
        with database() as db:
            return sources.status(db, project_row(db, project["id"]),
                                  data.get("sha") if action == "source_approve" else None, local=True)
    if action == "credential":
        import adm_keys
        return adm_keys.legacy_write(data["project"], data["name"], data.get("value"))
    if action in ("key_manager_list", "key_manager_change"):
        import adm_keys
        if action == "key_manager_list":
            return adm_keys.listing(data.get("project"), data.get("id"))
        return adm_keys.mutate(data["operation"], data)
    if action in ("host_file_status", "host_file_enroll", "host_file_revoke", "host_file_approve"):
        import adm_file_manager as host_files
        if data.get("_actor"):
            raise ValueError("Host file enrollment and approval are local desktop operations")
        project = data["project"]
        if action == "host_file_status":
            return host_files.local_status(project)
        if action == "host_file_enroll":
            return host_files.enroll(project, data["path"], data["mode"], data.get("confirmed"))
        if action == "host_file_revoke":
            return host_files.revoke(project, data["root_id"], data.get("confirmed"))
        return host_files.approve(project, data["root_id"], data["plan_id"], data.get("confirmed"))
    if action in ("project_access", "save_project_access", "save_all_project_access"):
        import adm_permissions
        if action == "project_access":
            return adm_permissions.development_status(data["project"])
        if action == "save_all_project_access":
            if data.get("_actor"):
                raise ValueError("Review shared access locally in ADM.")
            return adm_permissions.set_development_all(data["revisions"], data["profile"], data.get("confirmed"), data.get("shared_revision"))
        return adm_permissions.set_development(data["project"], data["profile"], data["revision"], data.get("confirmed"), data.get("as_override") is True)
    if action == "interactive_shell":
        import adm_shell
        return adm_shell.request(data["operation"], data)
    if action in ("development_approvals", "development_approval_decide"):
        import adm_release_approval
        if action == "development_approvals":
            return adm_release_approval.status(data["project"], data.get("id"))
        number = adm_release_approval.decide(data["project"], data["id"], data.get("approved"))
        if number:
            ensure_worker()
        return number
    if action == "artifact_recovery":
        import adm_recovery
        return adm_recovery.inventory(data["project"])
    if action == "ota_classification":
        with database() as db:
            if not db.execute("SELECT 1 FROM jobs WHERE id=? AND project=? AND kind='classify_ota'", (data["id"], data["project"])).fetchone():
                raise ValueError("OTA classification job not found in this project")
            return setting(db, "ota_classification:" + str(data["id"]))
    if action.startswith("environment_"):
        import adm_environment as environments
        with database() as db:
            current = project_row(db, data["project"])
        if action == "environment_import":
            return environments.import_dotenv(current["id"], data["text"], data["filename"], data["environment"])
        if action == "environment_export":
            return environments.export_local(current["id"], data["environment"])
        if action == "environment_configure":
            return environments.configure(current["id"], data["operation"], data)
        if action == "environment_validate":
            base = project_environment(current)
            detail = environments.inspect(current, base, adm_project_env.status(current["id"], base))
            return environments.validate(current, detail)
        raise ValueError("Unknown environment operation")
    if action == "browser_clear_provider_profile":
        import adm_browser as browser
        return browser.clear_profile(data["project"],data["provider"],data.get("approved"))
    if action in ("browser_provider_acceptance","browser_verify_retained_session","browser_renew_provider_profile"):
        import adm_browser as browser
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            project=project_row(db,data["project"])
            if db.execute(f"SELECT 1 FROM jobs WHERE project=? AND kind IN ('browser_lab','browser_install') AND state IN {ACTIVE}",(project["id"],)).fetchone():
                raise ValueError("Finish the current browser job first")
            if action=="browser_verify_retained_session":
                request=browser.reuse_request(db,project,data.get("provider"),data.get("approved"))
            elif action=="browser_renew_provider_profile":
                request=browser.renewal_request(db,project,data.get("provider"),data.get("approved"))
            else:
                request=browser.provider_request(db,project,data)
            number=queue(db,project,"browser_lab",request)
        ensure_worker()
        return number
    if action in ("web_lab_status","web_lab_configure","web_lab_result","web_lab_screen"):
        import adm_web_lab as web_lab
        if action=="web_lab_status":return web_lab.status(data["project"])
        if action=="web_lab_configure":
            return web_lab.configure(data["project"],data["enabled"],data.get("approved"),data.get("backend_ref"),data.get("mapbox",False))
        return web_lab.evidence(data["project"],data["job"],data.get("artifact") if action=="web_lab_screen" else None)
    if action.startswith("ai_bridge_"):
        import adm_ai_bridge as bridge
        if action == "ai_bridge_setup_sessions":
            if data.get("_actor"):
                raise ValueError("Review AI session setup locally in ADM.")
            return bridge.setup_sessions(data["profile"], data["permission_revision"], data["sessions"], data.get("confirmed"),
                                         data.get("share_chats") is True)
        if action == "ai_bridge_configure_all":
            if data.get("_actor"):
                raise ValueError("Review shared AI settings locally in ADM.")
            return bridge.configure_all(data["revisions"], data["changes"], data.get("confirmed"), data.get("shared_revision"))
        if action == "ai_bridge_answer":
            return bridge.answer(data["code"], data["answer"], data["ask_owner"], data.get("_actor"))
        if action == "ai_bridge_chats":
            if data.get("_actor"):
                raise ValueError("The owner's chats are shown only in ADM.")
            import adm_policy
            with database() as db:
                ids = [row["id"] for row in db.execute("SELECT id FROM projects")]
            since, found = adm_policy.cleared(), {ident: bridge.status(ident) for ident in ids}
            return {"projects": {ident: {"config": chat["config"], "usage": chat["usage"], "requests": [row for row in chat["requests"] if row["created"] > since]} for ident, chat in found.items()},
                    "policy": adm_policy.status()}
        project = data["project"]
        if action == "ai_bridge_connect":
            if data.get("_actor"):
                raise ValueError("The owner turns ChatGPT answers on in ADM.")
            return bridge.connect(project, data["on"], data["revision"], data.get("confirmed"), data.get("chat_url", ""), data.get("browser_profile", ""),
                                  data.get("daily_limit", 12), data.get("rules", ""), data.get("share_chat") is True)
        if action == "ai_bridge_status":
            result = bridge.status(project, data.get("request_id"))
            if not data.get("_actor") and not data.get("request_id"):
                result["shared"] = bridge.shared_status(project)
            return result
        if action == "ai_bridge_inherit":
            if data.get("_actor"):
                raise ValueError("Review shared settings locally in ADM.")
            return bridge.inherit_shared(project, data["revision"], data["shared_revision"], data.get("confirmed"))
        if action == "ai_bridge_browser_profiles":
            if data.get("_actor"):
                raise ValueError("Select a Chrome profile locally in ADM.")
            return bridge.chrome_profiles()
        if action == "ai_bridge_configure":
            if data.get("_actor"):
                raise ValueError("Review AI workspace permissions locally.")
            return bridge.configure(project, data["enabled"], data["browser_enabled"],
                                    data["daily_limit"], data.get("rules", ""), data["revision"], data.get("confirmed"),
                                    data.get("browser_profile", ""), data.get("review_mode", "chat"),
                                    data.get("chat_url", ""), data.get("chat_send_enabled", False), data.get("as_override") is True,
                                    data.get("share_chat") is True)
        if action == "ai_bridge_check":
            if data.get("_actor"):
                raise ValueError("Test the AI connection locally in ADM.")
            return bridge.check_connection(project)
        if action == "ai_bridge_submit":
            return bridge.submit(project, data["request_id"], data["kind"], data["question"],
                                 data.get("evidence", ""), data["requires_owner"], data.get("sha"), data.get("_actor"), options=data.get("options"))
        if action == "ai_bridge_chat_send":
            return bridge.send_chat_prompt(project, data["request_id"], data["request_sha256"],
                                           data["policy_revision"], data.get("_actor"))
        if action == "ai_bridge_clear_send":
            if data.get("_actor"):
                raise ValueError("Only the owner deletes unsent text, in ADM.")
            return bridge.clear_and_send(project, data["request_id"], data["request_sha256"], data.get("confirmed"))
        if action == "ai_bridge_chat_decision":
            return bridge.submit_chat_decision(project, data["request_id"], data["request_sha256"],
                                               data["policy_revision"], data["response"], data.get("_actor"))
        if action == "ai_bridge_owner_note":
            if data.get("_actor"):
                raise ValueError("The owner instruction must be recorded locally.")
            return bridge.owner_note(project, data["request_id"], data["request_sha256"],
                                     data.get("instruction"), data.get("confirmed"), data.get("choice"))
        if action == "ai_bridge_browser":
            return bridge.open_browser(project, data["target"])
        raise ValueError("Unsupported AI workspace action.")
    if action in ("browser_status", "browser_configure", "browser_result", "browser_screen"):
        import adm_browser as browser
        if action == "browser_status":
            return browser.status(data["project"])
        if action == "browser_configure":
            return browser.configure(data["project"], data.get("origin"), data["enabled"], data.get("approved"),data.get("extra_origins"),data.get("oauth_test",False))
        return browser.evidence(data["project"], data["job"], data.get("artifact") if action == "browser_screen" else None)
    if action.startswith("cloud_billing_"):
        import adm_billing as billing
        if action == "cloud_billing_status":
            return billing.status()
        if action == "cloud_billing_connect":
            return billing.connect(data.get("token"),data.get("approved"))
        if action == "cloud_billing_refresh":
            return billing.refresh()
        if action == "cloud_billing_disconnect":
            return billing.disconnect(data.get("approved"))
        if action == "cloud_billing_save_usage":
            return billing.save_usage(data.get("record"),data.get("approved"))
        raise ValueError("Unsupported local billing operation")
    if action.startswith("cloud_"):
        import adm_cloud as cloud
        if action == "cloud_status":
            return cloud.status(data.get("project"))
        if action == "cloud_account":
            return cloud.account(data["operation"], data.get("email"), data.get("password"))
        if action == "cloud_enable":
            return cloud.set_enabled(data["project"], data["enabled"], data.get("approved"))
        if action == "cloud_automatic":
            result = cloud.set_automatic(data["project"], data["enabled"], data.get("approved"))
            if data["enabled"]:
                ensure_worker()
            return result
        if action == "cloud_queue_project":
            return cloud.queue_project(data["project"], data.get("approved"))
        if action == "cloud_queue_note":
            return cloud.queue_note(data["project"], data["title"], data["body"], data["category"], data.get("approved"))
        if action == "cloud_queue_jobs":
            return cloud.queue_job_history(data["project"], data.get("approved"))
        if action == "cloud_queue_session":
            return cloud.queue_session(data["project"], data["label"], data["status"], data.get("summary",""),
                                       data.get("next_steps",""), data.get("blockers",""), data.get("session_id"), data.get("approved"))
        if action == "cloud_coordination":
            return cloud.set_coordination(data["project"],data["enabled"],data.get("approved"))
        if action == "cloud_feature_candidates":
            return cloud.feature_candidates(data["project"])
        if action == "cloud_merge_feature":
            return cloud.merge_feature(data["project"],data["id"],data["remote_revision"],data["local_revision"],data.get("approved"))
        if action == "cloud_capacity":
            return cloud.capacity(data["project"])
        if action == "cloud_capacity_limit":
            return cloud.set_capacity_limit(data["limit_mb"],data.get("approved"))
        if action == "cloud_usage":
            return cloud.usage(data["project"])
        if action == "cloud_maintenance":
            return cloud.maintenance(data["project"], data.get("receipt_days",90), data.get("archive_days",180),
                                     data.get("apply",False), data.get("approved"))
        if action == "cloud_lease":
            return cloud.lease(data["project"],data["operation"],data["resource"],data.get("session_id"),
                               data.get("lease_id"),data.get("fence"),data.get("ttl",60),data.get("approved"),data.get("auto_renew_seconds",0))
        if action == "cloud_sync":
            return cloud.sync(data["project"], data.get("approved"))
        if action == "cloud_discard_conflict":
            return cloud.discard_conflict(data["project"], data["operation"], data.get("approved"))
        raise ValueError("Unsupported ADM Cloud action")
    if action in ("regression_status", "regression_changes", "regression_save", "regression_save_local", "regression_pin_baseline"):
        import adm_regression as regression
        if action == "regression_status":
            return regression.status(data["project"])
        if action == "regression_changes":
            return regression.changes(data["project"])
        if action == "regression_pin_baseline":
            return regression.pin_baseline(data["project"], data["sha"], data["expected_revision"], data.get("approved"))
        return regression.save(data["project"], data["expected_revision"], data["feature"],
                               data.get("approved"), local=action == "regression_save_local")
    if action in ("ui_control_enable", "ui_control_poll", "ui_control_ack", "ui_control_submit", "ui_control_status",
                  "ui_control_capture", "ui_control_screen"):
        return ui_control(action, data)
    if action == "test_accounts":
        import adm_test_accounts
        return adm_test_accounts.run(data["project"], data["operation"], data)
    if action == "project_toolchain":
        with database() as db:
            project = project_row(db, data["project"])
        return toolchain.status(project["id"], project_environment(project))
    if action == "android_sdk":
        with database() as db:
            project = project_row(db, data["project"])
        if project["adapter"] not in adapters.ANDROID:
            raise ValueError("Select an Android project")
        return sdk.status(project, project_environment(project))
    if action == "project_environment":
        with database() as db:
            project = project_row(db, data["project"])
        import adm_environment
        base = project_environment(project)
        return adm_environment.inspect(project, base, adm_project_env.status(project["id"], base))
    if action == "update_project_environment":
        return adm_project_env.update(data["project"], data["expected_revision"], data.get("changes"),
                                      data.get("restore"), data.get("approved"))
    if action in ("workspace_status", "workspace_list", "workspace_read", "workspace_diff", "workspace_write"):
        project = data["project"]
        try:
            if action == "workspace_status":
                return files.status(project)
            if action == "workspace_list":
                return files.browse(project, data.get("path", ""), data.get("after", ""), data.get("limit", 60))
            if action == "workspace_read":
                return files.read(project, data["path"])
            if action == "workspace_diff":
                return files.diff(project, data["path"], data.get("context", 3))
            return files.write(project, data["path"], data["content"], data.get("expected_sha256"), data.get("approved"),data.get("lease_id"),data.get("fence"))
        except OSError:
            raise ValueError("The development path is missing, linked, or inaccessible.") from None
    if action == "terminal_inventory":
        return terminal.inventory(data["project"])
    if action == "terminal_read":
        return terminal.read(data["project"], data["job"], data.get("after", 0), data.get("limit", 100))
    if action == "terminal_input":
        return terminal.send(data["project"], data["job"], data["answer"])
    if action in ("device_video_status","device_video_control"):
        import adm_video
        if action=="device_video_status":
            return adm_video.status(data["project"],data["job"],viewer=data.get("viewer") is True)
        return adm_video.control(data["project"],data["job"],data["role"],data["operation"],data.get("fields",{}),data.get("approved"))
    if action == "device_lab_preview_consent":
        import adm_device_lab as lab
        return lab.preview_consent(data["project"],data["enabled"],data.get("approved"))
    if action == "device_lab_preview_status":
        import adm_device_lab as lab
        with database() as db:
            project_row(db,data["project"])
            return {"enabled":lab.preview_approved(db,data["project"])}
    if action == "device_lab_live_frame":
        import adm_device_lab as lab
        return lab.read_live_frame(data["project"],data["job"])
    if action == "device_lab_local_mirror":
        import adm_device_lab as lab
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            project = project_row(db,data["project"])
            if db.execute(f"SELECT 1 FROM jobs WHERE project=? AND kind='device_lab' AND state IN {ACTIVE}",(project["id"],)).fetchone():
                raise ValueError("Finish the current Device Lab job before opening a local preview")
            request = lab.prepare_request(db,project,{"approved":data.get("approved"),
                "artifact":data.get("artifact"),"steps":[{"role":data.get("role"),"action":"local_mirror","seconds":data.get("seconds",60)}]},
                local_mirror=True)
            number=queue(db,project,"device_lab",request)
        ensure_worker()
        return number
    if action in ("device_lab_physical", "device_lab_wireless"):
        import adm_device_lab as lab
        with database() as db:
            project = project_row(db, data["project"])
        env = project_environment(project)
        if action == "device_lab_physical":
            return lab.save_physical(project["id"], data["serials"], env)
        return lab.wireless(env, data["operation"], data["host"], data["port"], data.get("code"))
    if action in ("team", "team_lead", "team_free"):
        import adm_team
        if action == "team":
            return adm_team.read(data["project"], "owner")
        return adm_team.lead(data["project"], data["agent"]) if action == "team_lead" else adm_team.free(data["project"], data["task"])
    if action.startswith(("web_browser", "browser_profile")):
        import adm_live
        import adm_profiles as profiles
        if action == "browser_profiles":
            return profiles.every()
        if action == "browser_profile_save":
            return profiles.save(data.get("profile"), data["fields"], data["revision"])
        if action == "browser_profile_choose":
            return profiles.choose(data["project"], data["profile"], data["revision"])
        if action == "browser_profile_delete":
            if adm_live.request("browser", data["profile"], "status", {})["state"] != "closed":
                raise ValueError("Close this profile's browser first")
            return profiles.remove(data["profile"], data["revision"], data.get("confirmed"))
        if action == "browser_profile_downloads":
            folder = str(profiles.downloads(profiles.get(data["profile"])))
            os.startfile(folder) if adm_platform.WINDOWS else subprocess.run(["/usr/bin/open", folder], check=True, timeout=20)
            return {"opened": True}
        if action == "web_browser_agents":
            import adm_web
            return adm_web.set_agents(data["profile"], data["sites"], data.get("changes", "ask"), owner=True)
        if action == "web_browser_choose":
            return adm_live.request("browser", data["profile"], "upload", {"paths": choose_files(data.get("multiple") is True)})
        return adm_live.request("browser", data["profile"], data["operation"], data["fields"])
    if action in ("device_screen", "qa_scenarios"):
        import adm_live
        with database() as db:
            project_row(db, data["project"])
        return adm_live.request({"device_screen": "device", "qa_scenarios": "scenario"}[action], data["project"], data["operation"], data["fields"])
    if action in ("devices_status", "devices_assign", "devices_agents", "devices_control"):
        import adm_devices as devices
        if action == "devices_status":
            return devices.status(data["project"], configured_env())
        if action == "devices_assign":
            return devices.assign(data["project"], data["devices"], configured_env())
        if action == "devices_agents":
            return devices.set_agents(data["project"], data["allowed"], owner=True)
        return devices.operate(data["project"], data["operation"], data["device"], data.get("fields", {}), configured_env())
    if action=="diagnostic_history":
        import adm_device_lab as lab
        return lab.history(data["project"],data["role"],10)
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
    if action in ("admin_settings_reviews", "admin_settings_decide", "admin_diagnostic_logs"):
        if data.get("_actor"):
            raise ValueError("Review these settings locally in ADM.")
        if action == "admin_diagnostic_logs":
            import adm_logs
            return {"sources": adm_logs.catalog()} if not data.get("source") else adm_logs.page(
                data["source"], data.get("offset"), data.get("generation"), data.get("limit", 32768), data.get("query"))
        import adm_settings_review as review
        if action == "admin_settings_reviews":
            return review.listing()
        return review.decide(data["id"], data["review_digest"], data.get("approved"))
    if action in ("policy_status", "policy_save", "policy_remove", "policy_decide", "policy_restore", "policy_allow_all", "policy_clear"):
        if data.get("_actor"):
            raise ValueError("Permission rules and decisions are local to ADM.")
        import adm_policy as policy
        if action == "policy_status":
            return policy.status()
        if action == "policy_save":
            return policy.save_rule(data.get("rule"), data.get("confirmed"))
        if action == "policy_remove":
            return policy.remove_rule(data["id"], data.get("confirmed"))
        if action == "policy_allow_all":
            return policy.allow_all(data.get("on"), data.get("confirmed"))
        if action == "policy_clear":
            return policy.clear(data.get("confirmed"))
        if action == "policy_restore":
            return policy.restore_access(data.get("confirmed"))
        return policy.public(policy.decide(data["id"], data["review_digest"], data.get("choice"), "local_owner"))
    if action in ("trusted_status", "trusted_folders", "project_archive", "project_remove"):
        if data.get("_actor"):
            raise ValueError("The owner does this in ADM.")
        if action.startswith("trusted"):
            import adm_trusted as trusted
            return trusted.status() if action == "trusted_status" else trusted.configure(data.get("kind"), data.get("folders"), data.get("confirmed"))
        import adm_projects as projects
        if data.get("confirmed") is not True:
            raise ValueError("Confirm it in ADM.")
        return projects.remove(data["project"], "owner") if action == "project_remove" else projects.archive(data["project"], data["on"] is True, "owner")
    if action in ("scoped_terminal_status", "scoped_terminal_save"):
        if data.get("_actor"):
            raise ValueError("Terminal boundaries are local to ADM.")
        import adm_scoped
        if action == "scoped_terminal_status":
            return adm_scoped.status(data["project"])
        return adm_scoped.configure(data["project"], data.get("fields"), data.get("revision"), data.get("confirmed"))
    if action in ("remote_approvals_status", "remote_approvals_save"):
        if data.get("_actor"):
            raise ValueError("Remote approvals are set up locally in ADM.")
        import adm_remote_approvals as remote
        return remote.status() if action == "remote_approvals_status" else remote.configure(
            data.get("enabled"), data.get("page"), data.get("confirmed"))
    if action in ("owner_channel_status", "owner_channel_link", "owner_channel_unlink"):
        if data.get("_actor"):
            raise ValueError("The owner channel is local to ADM.")
        import adm_owner_channel as channel
        if action == "owner_channel_status":
            return channel.status()
        if action == "owner_channel_unlink":
            return channel.unlink(data.get("confirmed"))
        return channel.link(data.get("token"), data.get("confirmed"))
    if action in ("mcp_permissions_status", "mcp_permissions_save", "mcp_permissions_attach"):
        import adm_permissions as permissions
        name = data["profile"]
        if action == "mcp_permissions_status":
            return permissions.status(name)
        if action == "mcp_permissions_attach":
            return permissions.attach(name)
        if "scope" in data:
            if data.get("_actor"):
                raise ValueError("Review grant changes locally in ADM.")
            return permissions.save_scoped(name, data["revision"], data["scope"], data.get("projects", {}),
                                           data.get("changes", {}), data.get("project_ids"), data.get("confirmed"),
                                           data.get("inherit") is True)
        return permissions.save(name, data["projects"], data["revision"], data.get("routine") is True, data.get("selected"))
    if action == "inspect_artifact":
        import adm_artifacts
        return adm_artifacts.inspect(data["project"], data["id"])
    if action == "job_status":
        with database() as db:
            row = db.execute("SELECT id,sha,state,detail FROM jobs WHERE id=?", (data["id"],)).fetchone()
            if row is None:
                raise ValueError("Job not found")
            return dict(row)
    if action == "resources":
        import adm_resources
        return adm_resources.storage() if data.get("storage") else adm_resources.snapshot()
    if action == "job_diagnostic":
        return preflight.job_diagnostic(data["id"])
    if action == "self_update_prepare":
        with database():
            pass
        with update_lock():
            return prepare_update(data)
    if action == "worker_stop":
        with database() as db:
            heartbeat = setting(db, "worker", {})
        if sys.platform == "darwin" and (launch_agent_path().is_file()
                                         or launchctl("print", f"gui/{os.getuid()}/{LABEL}").returncode == 0):
            launch_agent(False, remove=False)
        shutdown_worker(heartbeat)
        return True
    if action == "self_maintenance_finish":
        # Second half of a source self-update: the newly installed bundle runs the shared health path.
        with database() as db:
            pending = setting(db, "self_update_pending", None)
        if (not pending or pending.get("source") != "self_maintenance" or pending["target"] != data.get("current")
                or START_WORKER_VERSION != data.get("current")):
            raise ValueError("No self-maintenance install is waiting for this bundle")
        with update_lock():
            finish_update(START_WORKER_VERSION, pending)
        return True
    if action in LOCAL_HOST_ACTIONS:
        if data.get("_actor"):
            raise ValueError("Owner host controls are local desktop settings")
        return local_host_action(action, data)
    if action == "self_update_status":
        with database() as db:
            return {"pending": setting(db, "self_update_pending", None),
                    "health": setting(db, "self_update_health", None),
                    "migration": setting(db, "schema_migration", None)}
    if action == "desktop_start":
        version = data["current"]
        with database() as db:
            pending = setting(db, "self_update_pending", None)
        if pending and pending.get("source") == "self_maintenance":
            # A source self-update owns this reservation. Finish nothing here; recover it if its supervisor died.
            import adm_recover
            adm_recover.recover("desktop_start")
            return False
        if sys.platform == "darwin" and START_WORKER_VERSION == version:
            if pending and pending["target"] == version:
                with update_lock():
                    finish_update(version, pending)
                return True
            if pending:
                return False
            if launch_agent_path().is_file():
                launch_agent(True)
        if adm_platform.WINDOWS and starts_at_login() and ROOT == DEFAULT_ROOT:
            windows_start(True)  # An update can move the files.
        if START_WORKER_VERSION and START_WORKER_VERSION == version:
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                existing = setting(db, "worker", {})
                if not setting(db, "self_update_pending", None) and existing.get("bundle_version") != version and worker_active():
                    # The current job can finish. The existing scheduler re-execs before claiming another.
                    put_setting(db, "restart_requested", True)
        ensure_worker()
        return True
    if action == "wake":
        ensure_worker()
        return True
    if action in ("standalone_qa_targets", "standalone_qa_approve", "standalone_qa_revoke"):
        import adm_standalone_qa as standalone
        if action == "standalone_qa_targets":
            return standalone.local_targets(data["project"], configured_env(), data.get("serial"))
        if action == "standalone_qa_revoke":
            return standalone.revoke(data["project"])
        return standalone.approve(data["project"], data["serial"], data["package"],
                                  data["minutes"], data.get("confirmed"), configured_env(), data.get("appium_session"))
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
        if action not in ("overview", "logs", "search_logs", "artifact_path"):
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
            put_setting(db, "self_update_pending", {"current": current, "target": target, "was_paused": setting(db, "paused", False), "phase": "reserved"})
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
        if pending and action not in ("overview", "logs", "search_logs", "artifact_path"):
            raise ValueError("ADM self-update is holding the queue. Restart the installed version or follow recovery instructions.")
        if action == "overview":
            return {
                "projects": [project_row(db, row["id"]) for row in db.execute("SELECT id FROM projects ORDER BY rowid")],
                "archived": sorted(setting(db, "archived_projects", {})),
                "jobs": [dict(row) for row in db.execute(f"""SELECT id,project,kind,sha,state,detail,attempt,queued,started,finished
                         FROM jobs ORDER BY (state IN {ACTIVE}) DESC,id DESC LIMIT 250""")],
                "artifacts": [dict(row) for row in db.execute("SELECT * FROM artifacts WHERE kind NOT LIKE '%-deleted' ORDER BY id DESC LIMIT 250")],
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
        if action == "search_logs":
            query = data["query"]
            after = integer(data.get("after", 0), 0, 2**53 - 1, "Log cursor")
            limit = integer(data.get("limit", 100), 1, 200, "Result limit")
            if not isinstance(query, str) or not 1 <= len(query) <= 120:
                raise ValueError("Enter a log search term of 1–120 characters")
            return [dict(row) for row in db.execute(
                "SELECT id,message FROM logs WHERE job=? AND id>? AND instr(lower(message),lower(?))>0 ORDER BY id LIMIT ?",
                (data["id"], after, query, limit))]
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
        if action == "cancel":
            changed = db.execute("""UPDATE jobs SET cancel=1,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END,
                                    finished=CASE WHEN state='queued' THEN ? ELSE finished END
                                    WHERE id=? AND state IN ('queued','running') AND cancel=0""", (time.time(), data["id"]))
            if changed.rowcount != 1:
                raise ValueError("Only queued or running work can be cancelled before release submission")
            return True
        if action == "retry":
            old = db.execute("SELECT * FROM jobs WHERE id=?", (data["id"],)).fetchone()
            if old is None or old["state"] not in ("failed", "cancelled") or old["kind"] not in ("auto", "build", "tests", "fetch", "preflight"):
                raise ValueError("This job cannot be retried. Release jobs require a fresh approval or reconciliation.")
            db.execute("UPDATE jobs SET state='queued',cancel=0,available=?,finished=NULL,detail='' WHERE id=?",
                       (time.time(), data["id"]))
            db.commit()
            ensure_worker()
            return old["id"]
        if action == "queue_project_checks":
            project = project_row(db, data["project"])
            receipt = workflow.enqueue(db, project, data["sha"], data["steps"], data.get("format", "apk"), queue_requested)
            db.commit()
            ensure_worker()
            return receipt
        if action == "regression_validate_head":
            import adm_regression as regression
            project = project_row(db, data["project"])
            review = regression.review_target(db, project, data["sha"], data["expected_revision"], data.get("approved"))
            number = queue(db, project, "tests", {"sha": data["sha"], "regression_review": review})
            db.commit()
            ensure_worker()
            return number
        if action != "queue":
            raise ValueError("Unknown ADM operation")
        project = project_row(db, data["project"])
        kind = data["kind"]
        if kind == "recover_apk":
            import adm_recovery
            old = adm_recovery.source(db, project, data["source_job"])
            if not adm_recovery.candidates(db, project, old):
                raise ValueError("No recoverable compiled output was found")
            if db.execute("SELECT 1 FROM jobs WHERE project=? AND kind='recover_apk' AND state IN ('queued','running','success') AND json_extract(request,'$.source_job')=?",
                          (project["id"], old["id"])).fetchone():
                raise ValueError("This APK recovery is already queued or completed")
            number = queue_requested(db, project, kind, {
                "sha": old["sha"], "source_job": old["id"],
                "qa_overrides_used": bool(json.loads(old["request"]).get("qa_overrides"))})
            db.commit()
            ensure_worker()
            return number
        if kind == "terminal":
            if not files.status(project["id"])["ready"]:
                raise ValueError("Prepare the project's development checkout first")
            if sources.managed(project):
                sources.pinned(db, project, files.source(db, project["id"]).get("sha"), execute=True)
            number = queue_requested(db, project, kind, terminal.request(project, data))
            db.commit()
            ensure_worker()
            return number
        if kind in sdk.SDK_JOB_KINDS:
            if project["adapter"] not in adapters.ANDROID:
                raise ValueError("Select an Android project")
            if db.execute(f"SELECT 1 FROM jobs WHERE project=? AND kind=? AND state IN {ACTIVE}",
                          (project["id"], kind)).fetchone():
                raise ValueError("An Android SDK job is already queued or running")
            number = queue_requested(db, project, kind, sdk.request(db, project, project_environment(project), data))
            db.commit()
            ensure_worker()
            return number
        if kind == "install_project_node":
            if data.get("approved") is not True:
                raise ValueError("Approve the selected Node installation")
            if db.execute("SELECT 1 FROM jobs WHERE project=? AND kind=? AND state IN " + str(ACTIVE),
                          (project["id"], kind)).fetchone():
                raise ValueError("A Node installation is already queued or running")
            number = queue_requested(db, project, kind, toolchain.request(db, project["id"], data))
            db.commit()
            ensure_worker()
            return number
        if kind == "export_artifacts":
            import adm_artifacts
            number = queue_requested(db, project, kind, adm_artifacts.request(db, project["id"], data.get("ids")))
            db.commit()
            ensure_worker()
            return number
        if kind == "provision_emulators":
            import adm_avd
            if project["adapter"] not in adapters.ANDROID:
                raise ValueError("Emulator provisioning requires an Android project")
            if setting(db, "device_lab:" + project["id"], None) or db.execute(
                "SELECT 1 FROM jobs WHERE project=? AND kind=? AND state IN " + str(ACTIVE),
                (project["id"], kind),
            ).fetchone():
                raise ValueError("Keep the existing device pair or wait for provisioning to finish")
            number = queue_requested(db, project, kind, adm_avd.request(configured_env(project["env"]), data))
            db.commit()
            ensure_worker()
            return number
        if kind in ("web_lab_install","web_lab"):
            import adm_web_lab as web_lab
            number=queue_requested(db,project,kind,web_lab.prepare(db,project,data))
            db.commit()
            ensure_worker()
            return number
        if kind in ("browser_install", "browser_lab"):
            import adm_browser as browser
            number = queue_requested(db, project, kind, browser.prepare(db, project, data))
            db.commit()
            ensure_worker()
            return number
        if kind in ("ios_install","ios_runtime"):
            import adm_ios
            number = queue_requested(db, project, kind, adm_ios.install_request(db, project, data))
            db.commit()
            ensure_worker()
            return number
        if kind == "device_lab":
            import adm_device_lab as lab
            request = lab.prepare_request(db, project, data)
            number = queue_requested(db, project, kind, request)
            db.commit()
            ensure_worker()
            return number
        if kind not in ("fetch", "build", "tests", "preflight", "baseline", "publish", "reconcile", "rollback", "rollout",
                        "distribute", "prepare_workspace", "classify_ota"):
            raise ValueError("Unknown job type")
        if kind == "fetch" and sources.managed(project) and db.execute(
                f"SELECT 1 FROM jobs WHERE project=? AND kind='fetch' AND state IN {ACTIVE}", (project["id"],)).fetchone():
            raise ValueError("A source refresh is already queued or running")
        if kind == "classify_ota" and not data.get("sha"):
            raise ValueError("Select a pinned source commit for OTA classification")
        if kind in ("publish", "rollback", "rollout", "distribute") and data.get("approved") is not True:
            raise ValueError("Explicit release approval is required")
        request = {key: data[key] for key in ("sha", "release", "group", "serial", "artifact", "tag", "format", "percent", "qa_overrides") if key in data}
        if kind == "baseline":
            request.setdefault("serial", project["android"]["serial"])
            if not request["serial"]:
                raise ValueError("Select the baseline device serial")
            if request["serial"] != project["android"]["serial"]:
                pair = setting(db, "device_lab:" + project["id"], {}) or {}
                choices = set(setting(db, "physical_devices:" + project["id"], [])) | {item["serial"] for item in pair.values()}
                if request["serial"] not in choices:
                    raise ValueError("Assign the baseline device to this project in local Device Lab")
        if kind in ("publish", "rollback") and (not request.get("sha") or data.get("channel") != project["ota"]["channel"]):
            raise ValueError("Approve the exact commit and current Expo channel")
        if kind == "rollout":
            integer(request.get("percent"), 1, 100, "Rollout percentage")
            if data.get("channel") != project["ota"]["channel"]:
                raise ValueError("Approve the exact current Expo channel")
        if kind == "distribute" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,150}", request.get("tag", "")):
            raise ValueError("Enter the existing GitHub draft release tag")
        if request.get("format") == "ios-app":
            if kind not in ("build", "preflight"):
                raise ValueError("Select local iOS preflight or build")
            import adm_ios
            adm_ios.configuration(project)
        else:
            if request.get("format", "apk") not in ("apk", "aab", "qa-apk"):
                raise ValueError("Unknown Android artifact format")
            if kind == "build" and project["adapter"] not in adapters.ANDROID and request.get("format") != "qa-apk":
                request.pop("format", None)
        try:
            number = queue_requested(db, project, kind, request)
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
            detail = str(error) if isinstance(error, MigrationError) or type(error) is ValueError else f"{type(error).__name__}. Check the ADM configuration and local permissions."
            print(encode({"error": detail}))
    else:
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        try:
            run_worker(args.once, args.wait_lock)
        except MigrationError as error:
            print(str(error), file=sys.stderr)
            sys.exit(1)

if __name__ == "__main__":
    main()
