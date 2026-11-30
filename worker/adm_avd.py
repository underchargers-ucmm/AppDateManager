"""Provision isolated AVDs with installed images, preserving existing assignments."""
import json
import pathlib
import platform
import re
import uuid

from adm_android import tool
from adm_store import database, put_setting, setting

IMAGE = re.compile(r"system-images;android-\d{2,3};(?:google_apis(?:_playstore)?|default);(?:arm64-v8a|x86_64)")
CAMERAS = ("emulated", "virtualscene", "none")


def compatible(image):
    abi = {"arm64": "arm64-v8a", "aarch64": "arm64-v8a", "x86_64": "x86_64"}.get(platform.machine())
    return bool(abi and IMAGE.fullmatch(image) and image.endswith(";" + abi))


def images(env):
    sdk = env.get("ANDROID_HOME")
    if not sdk:
        return []
    root = pathlib.Path(sdk)
    result = []
    for prop in root.glob("system-images/android-*/*/*/source.properties"):
        identifier = ";".join(prop.parent.relative_to(root).parts)
        if compatible(identifier):
            result.append(identifier)
    return sorted(result)


def request(env, data):
    image, camera = data.get("image"), data.get("camera", "virtualscene")
    if not isinstance(image, str) or image not in images(env):
        raise ValueError("Select a locally installed Android system image matching this Mac architecture")
    if camera not in CAMERAS:
        raise ValueError("Choose a supported synthetic camera mode")
    return {"image": image, "camera": camera}


def provision(runner, cwd, project, job, options):
    import adm_device_lab as lab
    key = "device_lab_provision:" + project["id"]
    adb = tool(runner.env, "adb")
    emulator = tool(runner.env, "emulator")
    manager = tool(runner.env, "avdmanager")
    occupied = {row["serial"] for row in lab.parse_devices(runner.text(
        cwd, [adb, "devices"], "Find occupied emulator ports", quiet=True))}
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = setting(db, "device_lab:" + project["id"], None)
        if current:
            raise ValueError("This project already has assigned test devices. Existing sessions are preserved.")
        saved = setting(db, key, None)
        if saved and saved["options"] != options:
            raise ValueError("Resume the existing emulator pair with its original image and camera settings")
        if not saved:
            for row in db.execute("SELECT value FROM settings WHERE key LIKE 'device_lab:%' OR key LIKE 'device_lab_provision:%'"):
                value = json.loads(row["value"])
                occupied.update(item["serial"] for item in value.get("pair", value).values())
            ports = [port for port in range(5554, 5683, 2) if f"emulator-{port}" not in occupied]
            if len(ports) < 2:
                raise ValueError("Two free Android emulator ports are required")
            suffix = uuid.uuid4().hex[:12]
            pair = {role: {"avd": f"ADM-{suffix}-{role}", "serial": f"emulator-{port}"}
                    for role, port in zip(lab.ROLES, ports)}
            saved = {"pair": pair, "options": options}
            put_setting(db, key, saved)
    pair = saved["pair"]
    if any(item["serial"] in occupied for item in pair.values()):
        raise ValueError("An assigned emulator port is occupied. Free it before resuming provisioning.")
    for row in pair.values():
        installed = runner.text(cwd, [emulator, "-list-avds"], "Check existing local AVDs", quiet=True).splitlines()
        if row["avd"] not in installed:
            runner.run(cwd, [manager, "create", "avd", "--name", row["avd"], "--package",
                             options["image"], "--device", "pixel"], "Create dedicated test AVD", quiet=True,
                       input_data=b"no\n")
    lab.save_pair(project["id"], pair, runner.env, provision_job=job["id"])
    return "Dedicated Client and Tasker AVDs are paired. Authorize the pair locally before running tests."


def camera_args(project, role, row):
    with database() as db:
        saved = setting(db, "device_lab_provision:" + project, None)
    if saved and saved["pair"].get(role) == row:
        camera = saved["options"]["camera"]
        return ["-camera-back", camera, "-camera-front", "none" if camera == "none" else "emulated"]
    return []
