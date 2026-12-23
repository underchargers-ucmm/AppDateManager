"""Project preflight and safe diagnostics for the persistent job queue."""
import errno
import json
import os
import pathlib
import re
import shlex
import shutil
import stat

from adm_android import tool
from adm_process import Failed
from adm_store import database, setting

ANDROID = {"android", "expo", "react-native", "flutter"}


class Blocked(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def file_environment(runner, project):
    """Read only the project owner's explicit dotenv input names, with no expansion."""
    source = project.get("build_env_file")
    allowed = set(project.get("required_env", []))
    if not source or not allowed:
        return {}
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "r", encoding="utf-8") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise OSError("Invalid environment file")
            text = file.read(262145)
        if len(text) > 262144:
            raise OSError("Environment file is oversized")
    except (OSError, UnicodeError):
        raise Blocked("environment_file", "Review access to the local environment file selected in Projects.") from None
    result = {}
    for line in text.splitlines():
        match = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)", line)
        if not match or match[1] not in allowed or match[1] in runner.env:
            continue
        name, raw = match.groups()
        try:
            if raw.startswith(('"', "'")):
                parts = shlex.split(raw, comments=True)
                if len(parts) != 1:
                    raise ValueError("expected one value")
                value = parts[0]
            else:
                value = re.split(r"(?<!\S)#", raw, maxsplit=1)[0].strip()
            if "\0" in value or "$" in raw or "`" in raw or len(value) > 32768 or name in result:
                raise ValueError("invalid or repeated value")
        except ValueError:
            raise Blocked("environment_file", "Review the literal local value for " + name + ".") from None
        result[name] = value
        runner.add_secret(value)
    return result


def requirements(runner, cwd, project, native=False, signing_registered=False):
    missing = [name for name in project.get("required_env", []) if not runner.env.get(name, "").strip()]
    if missing:
        raise Blocked("missing_environment", "Set required project inputs: " + ", ".join(missing))
    commands = project["commands"]
    names = {value[0] for key, value in commands.items() if value and
             (native or key != "build") and "/" not in value[0] and not value[0].startswith("-")}
    if native and not commands["build"] and project["adapter"] in ANDROID:
        names.update(("javac", "apksigner", "apkanalyzer"))
        if project["adapter"] in ("expo", "react-native"):
            names.add("node")
        if project["adapter"] == "flutter":
            names.add("flutter")
    missing = [name for name in sorted(names) if not tool(runner.env, name, required=False)]
    if missing:
        raise Blocked("missing_tool", "Install or configure required executables: " + ", ".join(missing))
    if native or commands["prepare"]:
        gib = project.get("min_free_gib", 4 if native and project["adapter"] in ANDROID else 1)
        if shutil.disk_usage(cwd).free < gib * 1024**3:
            raise Blocked("insufficient_storage", f"Free at least {gib} GiB on the ADM workspace volume.")
    if not native or project["adapter"] not in ANDROID:
        return
    config = project["android"]
    if not config["package"] or not config["sha1"] or not config["sha256"]:
        raise Blocked("signing_identity", "Set the Android package and both existing signing certificate pins.")
    if config["keystore"] or config["alias"]:
        if not config["keystore"] or not config["alias"] or not pathlib.Path(config["keystore"]).is_file():
            raise Blocked("signing_identity", "Select the existing Android keystore and alias in Projects.")
        if not signing_registered and not runner.env.get("ADM_STORE_PASSWORD"):
            raise Blocked("missing_credential", "Register ADM_STORE_PASSWORD in ADM Credentials.")
    if commands["build"]:
        return
    sdk = runner.env.get("ANDROID_HOME")
    if sdk and runner.env.get("ANDROID_SDK_ROOT") not in (None, sdk):
        raise Blocked("sdk_mismatch", "Point ANDROID_HOME and ANDROID_SDK_ROOT to the same SDK.")
    if not sdk or not any(path.is_file() for path in pathlib.Path(sdk).glob("platforms/android-*/android.jar")):
        raise Blocked("missing_sdk", "Install an Android SDK platform and configure ANDROID_HOME.")
    requirements = (("sdk_platform", "SDK platform", "platforms/android-{}/android.jar"),
                    ("build_tools", "Build Tools", "build-tools/{}/source.properties"),
                    ("ndk", "NDK", "ndk/{}/source.properties"))
    for key, label, path in requirements:
        version = config.get(key)
        if version and not (pathlib.Path(sdk) / path.format(version)).is_file():
            raise Blocked("missing_sdk_component", f"Install Android {label} {version} in the configured SDK.")
    if config.get("java_major"):
        actual = re.match(r"javac (\d+)(?:\.|$)", runner.text(cwd, ["javac", "-version"], "Check configured Android JDK", quiet=True, capture_stderr=True))
        if not actual or int(actual[1]) != config["java_major"]:
            raise Blocked("jdk_version", f"Use JDK {config['java_major']} for this Android project.")
    if project["adapter"] == "expo" and project["ota"]["profile"]:
        import adm_expo
        try:
            settings = json.loads((cwd / "eas.json").read_text())
            selected = adm_expo.profile(settings["build"], project["ota"]["profile"])
        except (OSError, KeyError, TypeError, ValueError):
            raise Blocked("expo_profile", "Check the configured Expo profile in the pinned eas.json.") from None
        expected = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", str(selected.get("node", "")))
        if expected:
            actual = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", runner.text(cwd, ["node", "--version"], "Check local Node against Expo profile", quiet=True))
            if not actual or actual[1] != expected[1] or tuple(map(int, actual.groups())) < tuple(map(int, expected.groups())):
                raise Blocked("node_version", f"Use Node {expected[0]} or a newer patch/minor in Node {expected[1]} for this Expo profile.")


def expo_hint(failure):
    # Classify only stable phrases. The private subprocess output never goes in a receipt.
    body = getattr(failure, "diagnostics", "").lower()
    for phrase, code, message in (
        ("production android package id", "production_package", "Set the reviewed production Android package ID."),
        ("positive tskr_production_version_code", "production_version", "Set the approved positive production version code."),
        ("production v2 booking backend", "backend_config", "Configure the required production backend mode in ADM Projects."),
        ("reviewed production supabase", "backend_identity", "The app rejected the configured canonical Supabase URL, project ref or publishable key. Review the existing production inputs."),
        ("public mapbox token", "mapbox_credential", "Register the approved public Mapbox token in ADM Credentials."),
        ("approved production firebase config", "firebase_config", "Select the matching production Firebase Android file in ADM Projects."),
    ):
        if phrase in body:
            return code, message
    return "expo_config", ("Expo configuration preflight failed. Review required project environment variables, "
                           "credential registration, backend identity, and Expo profile before retrying.")


def failure(error):
    if isinstance(error, Blocked):
        return {"code": error.code, "retryable": False}
    if isinstance(error, OSError):
        code = {errno.ENOSPC: "insufficient_storage", errno.EDQUOT: "insufficient_storage",
                errno.ENOENT: "missing_dependency", errno.EACCES: "file_permissions",
                errno.ETIMEDOUT: "temporary_network"}.get(error.errno, "local_io")
        return {"code": code, "retryable": code == "temporary_network"}
    if isinstance(error, Failed):
        output = getattr(error, "diagnostics", "").lower()
        for code, pattern in (
            ("insufficient_storage", r"no space left on device|disk quota exceeded|enospc"),
            ("authentication", r"authentication failed|could not read username|permission denied \(publickey\)|unauthorized|invalid credentials"),
            ("toolchain_version", r"unsupported class file major|requires java \d|unsupported engine|ebadengine"),
            ("temporary_network", r"connection (?:timed out|reset)|operation too slow|temporary failure in name resolution|econnreset|etimedout|eai_again|502 bad gateway|503 service unavailable"),
            ("dependency_lock", r"another (?:gradle|npm) (?:process|instance)|timeout waiting to lock"),
        ):
            if re.search(pattern, output):
                return {"code": code, "retryable": code in ("temporary_network", "dependency_lock")}
        if str(error) == "Job timed out":
            return {"code": "timeout", "retryable": True}
        return {"code": "command_failed", "retryable": False}
    return {"code": "invalid_configuration" if isinstance(error, ValueError) else "local_failure",
            "retryable": False}


def job_diagnostic(job):
    with database() as db:
        diagnostic = setting(db, "job_diagnostic:" + str(job), None)
        stages = setting(db, "build_stages:" + str(job), [])
        return {**(diagnostic or {}), "stages": stages} if stages else diagnostic
