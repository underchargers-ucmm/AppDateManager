"""Discover and install approved Android SDK packages through the local SDK manager."""
import os
import pathlib
import re
import shutil
import stat
import time

from adm_android import tool
from adm_avd import compatible, images
from adm_preflight import Blocked
from adm_process import Failed
from adm_remote import revision
from adm_store import database, put_setting, setting
from adm_toolchain import config, install_env

SDK_JOB_KINDS = ("refresh_android_sdk", "install_android_sdk")
MAX_CATALOG = 120


def sdk_root(env):
    location = env.get("ANDROID_HOME")
    if not location:
        return None
    root = pathlib.Path(location)
    if not root.is_absolute() or not root.is_dir():
        return None
    root = root.resolve()
    other = env.get("ANDROID_SDK_ROOT")
    if other and pathlib.Path(other).resolve() != root:
        return None
    return root


def manager(root):
    if root is None:
        return None
    candidate = tool({"ANDROID_HOME": str(root), "PATH": ""}, "sdkmanager", required=False)
    if candidate:
        resolved = pathlib.Path(candidate).resolve()
        if resolved.is_relative_to(root / "cmdline-tools"):
            return str(resolved)
    return None


def required(project):
    android = project["android"]
    packages = {"platform-tools": "platform-tools/adb", "emulator": "emulator/emulator"}
    if android.get("sdk_platform"):
        label = "android-" + str(android["sdk_platform"])
        packages["platforms;" + label] = f"platforms/{label}/android.jar"
    for component, key in (("build-tools", "build_tools"), ("ndk", "ndk")):
        version = android.get(key)
        if version:
            packages[f"{component};{version}"] = f"{component}/{version}/source.properties"
    return packages


def verification_path(project, package):
    if compatible(package):
        return package.replace(";", "/") + "/system.img"
    return required(project).get(package)


def installed(root, project, package):
    path = verification_path(project, package)
    if not path or root is None:
        return False
    marker = (root / path).resolve()
    if not marker.is_relative_to(root) or not marker.is_file():
        return False
    if package in {"platform-tools", "emulator"}:
        return os.access(marker, os.X_OK)
    return not compatible(package) or marker.with_name("source.properties").is_file()


def catalog(project, output):
    """Keep only exact project components and compatible stable emulator images."""
    available = False
    result = set()
    for line in output.splitlines():
        row = line.strip()
        if row in {"Available Packages:", "Available Updates:"}:
            available = True
        if available and "|" in row:
            package = row.split("|", 1)[0].strip()
            if verification_path(project, package):
                result.add(package)
    components = sorted(result.intersection(required(project)))
    images_by_api = sorted(result.difference(components),
                           key=lambda value: (int(value.split(";")[1].removeprefix("android-")), value),
                           reverse=True)
    return components + images_by_api[:MAX_CATALOG - len(components)]


def cached(db, project, root, current_revision):
    saved = setting(db, "android_sdk_catalog:" + project, {})
    if saved.get("sdk") == str(root) and saved.get("revision") == current_revision:
        return saved
    return {}


def status(project, env):
    root = sdk_root(env)
    with database() as db:
        current_revision = revision(config(db, project["id"]))
        saved = cached(db, project["id"], root, current_revision)
    local_images = images({"ANDROID_HOME": str(root)}) if root else []
    packages = dict.fromkeys([*required(project), *local_images, *saved.get("packages", [])])
    return {"revision": current_revision, "sdk_ready": root is not None, "manager_ready": bool(manager(root)),
            "refreshed": saved.get("at"), "installed": [name for name in packages if installed(root, project, name)],
            "available": saved.get("packages", []), "required": sorted(required(project))}


def request(db, project, env, data):
    root = sdk_root(env)
    if not manager(root):
        raise ValueError("Select a local Android SDK with Android SDK Command-line Tools installed")
    current_revision = revision(config(db, project["id"]))
    result = {"sdk": str(root), "revision": current_revision}
    if data["kind"] == "refresh_android_sdk":
        return result
    if data.get("approved") is not True:
        raise ValueError("Approve the listed Android SDK packages")
    if data.get("expected_revision") != current_revision:
        raise ValueError("Project configuration changed. Refresh the Android SDK catalog.")
    packages = data.get("packages")
    if not isinstance(packages, list) or not 1 <= len(packages) <= 8 or any(not isinstance(item, str) for item in packages):
        raise ValueError("Select between one and eight Android SDK packages")
    candidates = set(cached(db, project["id"], root, current_revision).get("packages", []))
    if not set(packages).issubset(candidates):
        raise ValueError("Refresh the catalog and choose packages offered for this project and host")
    return {**result, "packages": list(dict.fromkeys(packages))}


def run(runner, cwd, project, job, options):
    root = sdk_root(runner.env)
    executable = manager(root)
    with database() as db:
        current_revision = revision(config(db, project["id"]))
    if not executable or str(root) != options["sdk"] or current_revision != options["revision"]:
        raise Blocked("sdk_configuration", "Review the local SDK and project configuration and queue a fresh SDK job.")
    java = runner.env.get("JAVA_HOME")
    runner.env = {**install_env(), "ANDROID_HOME": str(root), "ANDROID_SDK_ROOT": str(root), "LANG": "C"}
    if java and pathlib.Path(java).is_absolute():
        runner.env["JAVA_HOME"] = java
    runner.env["PATH"] = os.pathsep.join(("/opt/homebrew/bin", "/usr/local/bin", runner.env["PATH"]))
    argv = [executable, "--sdk_root=" + str(root), "--channel=0"]
    if job["kind"] == "refresh_android_sdk":
        output = runner.text(cwd, [*argv, "--list"], "List compatible Android SDK packages", quiet=True, limit=1_048_576)
        packages = catalog(project, output)
        with database() as db:
            put_setting(db, "android_sdk_catalog:" + project["id"],
                        {"sdk": str(root), "at": time.time(), "revision": current_revision, "packages": packages})
        return f"Android SDK catalog refreshed with {len(packages)} compatible packages."

    info = root.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o022 or not os.access(root, os.W_OK):
        raise Blocked("sdk_permissions", "Select a writable Android SDK directory owned by this ADM user.")
    packages = options["packages"]
    missing = [name for name in packages if not installed(root, project, name)]
    if missing:
        if any(not (root / verification_path(project, name)).resolve().is_relative_to(root) for name in missing):
            raise Blocked("sdk_permissions", "Review symlinks in the selected Android SDK before installing packages.")
        space = 8 if any(compatible(name) for name in missing) else 2
        if shutil.disk_usage(root).free < space * 1024**3:
            raise Blocked("insufficient_storage", f"Free at least {space} GiB on the Android SDK volume.")
        try:
            runner.run(cwd, [*argv, "--install", *missing], "Install approved Android SDK packages", quiet=True)
        except Failed as error:
            if "license" in error.diagnostics.lower():
                raise Blocked("sdk_license", "Review and accept the selected packages' licenses locally in Android Studio.") from None
            raise
    if any(not installed(root, project, name) for name in packages):
        raise Blocked("sdk_installation", "The SDK manager did not install all requested files. Check the selected SDK and licenses.")
    return "Verified Android SDK package installation: " + ", ".join(packages)
