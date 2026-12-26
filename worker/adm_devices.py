"""Test devices assigned to a project: iPhone simulators, Android emulators and Android phones.

Fixed commands only; an agent never supplies one. adm_touch adds the live screen.
"""
import base64
import json
import pathlib
import plistlib
import re
import shlex
import shutil
import subprocess
import tempfile
import time

import adm_host as host
from adm_android import tool
from adm_device_lab import AVD, PACKAGE, parse_devices, screen_size
from adm_store import database, project_row, put_setting, setting

KEY = "devices:"
STARTED = "devices_started"  # {udid: boot time}. A later boot by someone else no longer matches.
ACTIONS = {"boot": (), "shutdown": (), "launch": (), "terminate": (), "screenshot": (), "appearance": ("style",), "install": ("path",)}
RUNTIME = re.compile(r"com\.apple\.CoreSimulator\.SimRuntime\.iOS-(\d+-\d+)(?:-.+)?")
BUNDLE = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
IOS_ONLY = ("boot", "shutdown", "appearance", "install")  # Device Lab already starts, stops and installs verified APKs on Android.
OFFLINE = 15  # Seconds to wait for a device that drops off ADB, which emulators do for a moment, most of all on ports above 5586.
MAX_SCREEN = 16 * 1024 * 1024
FAILED = {"launch": "The app did not start. Install the app on this device first, then launch it.",
          "install": "The simulator did not accept this app.",
          "terminate": "The app is not running on this device."}


def simctl(env, *args, timeout=30):
    xcrun = shutil.which("xcrun", path=env.get("PATH"))
    if not xcrun:
        raise ValueError("Install Xcode on this Mac to use iPhone simulators")
    return output([xcrun, "simctl", *args], env, FAILED.get(args[0], f"Simulator command failed: {args[0]}"), timeout)


def adb(env, serial, *args, timeout=30, problem="The Android device did not accept this action. Check that it is unlocked and connected."):
    deadline = time.monotonic() + OFFLINE
    while True:
        try:
            return output([tool(env, "adb"), "-s", serial, *args], env, problem, timeout)
        except Offline:  # The command never reached the device, so asking again cannot do it twice.
            if time.monotonic() > deadline:
                raise ValueError(problem) from None
            time.sleep(.3)


class Offline(ValueError):
    pass


def output(argv, env, problem, timeout):
    try:
        result = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError("The device did not respond. Check it, then try again.") from None
    # "closed": Android restarts its ADB service soon after booting and turns new commands away.
    if result.returncode and re.fullmatch(rb"(adb: |error: )+(device ('[^']+' not found|offline|still authorizing)|closed)", result.stderr.strip()):
        raise Offline(problem)
    if result.returncode:  # The raw message can contain app output.
        raise ValueError(problem)
    return result.stdout


def discover(env):
    """Every device ADM can see. An emulator is known by its name, because its port changes between starts."""
    rows, xcrun, android = [], shutil.which("xcrun", path=env.get("PATH")), tool(env, "adb", required=False)
    if not xcrun and not android:
        raise ValueError("Install Xcode or the Android SDK on this Mac to use test devices")
    for runtime, devices in (json.loads(simctl(env, "list", "-j", "devices", "available"))["devices"] if xcrun else {}).items():
        version = RUNTIME.fullmatch(runtime)
        rows += [{"id": d["udid"], "platform": "ios", "kind": "simulator", "name": d["name"], "runtime": "iOS " + version[1].replace("-", "."),
                  "booted": d["state"] == "Booted", "state": d["state"], "boot": d.get("lastBootedAt"), "serial": d["udid"]} for d in devices if version]
    for device in parse_devices(output([android, "devices", "-l"], env, "ADB did not answer", 15).decode(errors="replace")) if android else []:
        if device["state"] != "device":
            continue
        serial, name = device["serial"], None
        if serial.startswith("emulator-"):
            name = (adb(env, serial, "emu", "avd", "name").decode(errors="replace").splitlines() or [""])[0].strip()
            if not AVD.fullmatch(name):
                continue  # Still starting.
        release = adb(env, serial, "shell", "getprop", "ro.build.version.release").decode(errors="replace").strip()
        rows.append({"id": "avd:" + name if name else serial, "platform": "android", "kind": "emulator" if name else "phone", "name": name or serial,
                     "runtime": "Android " + release[:20], "booted": True, "state": "Booted", "boot": None, "serial": serial})
    return rows


def ours(db, device):
    started = setting(db, STARTED, {})
    return device["booted"] and device["id"] in started and started[device["id"]] == device["boot"]


def status(project, env):
    devices = discover(env)
    with database() as db:
        project_row(db, project)
        saved = setting(db, KEY + project, {})
        rows = [{**{k: v for k, v in d.items() if k not in ("boot", "serial")}, "assigned": d["id"] in saved.get("devices", ()), "started_by_adm": ours(db, d)}
                for d in devices]
    return {"devices": rows, "agents": saved.get("agents", False)}


def assign(project, identifiers, env):
    known = {d["id"] for d in discover(env)}
    with database() as db:
        kept = set(setting(db, KEY + project, {}).get("devices", ()))  # One that is switched off stays assigned.
    if not isinstance(identifiers, list) or any(not isinstance(i, str) for i in identifiers) or not set(identifiers) <= known | kept:
        raise ValueError("Choose exact devices from the current list")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        for row in db.execute("SELECT id FROM projects WHERE id<>?", (project,)).fetchall():
            if set(setting(db, KEY + row["id"], {}).get("devices", ())) & set(identifiers):
                raise ValueError(f"A selected device is assigned to {project_row(db, row['id'])['name']}. Remove it there first.")
        put_setting(db, KEY + project, {"devices": sorted(set(identifiers)), "agents": False})
    return status(project, env)


def set_agents(project, allowed, owner=False):
    """The owner hands control to agents or takes it back. Taking it back also stops agent screenshots."""
    if type(allowed) is not bool:
        raise ValueError("Choose whether agents may control the devices")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        saved = setting(db, KEY + project, {})
        if not saved.get("devices"):
            raise ValueError("Assign a device first")
        put_setting(db, KEY + project, {**saved, "agents": allowed, "taken": owner and not allowed})
    return {"agents": allowed}


def allowed(project, identifier, agent, authorize):
    with database() as db:
        row = project_row(db, project)
        if authorize:
            authorize(db)
        saved = setting(db, KEY + project, {})
    if agent == "always" and not saved.get("taken"):  # The switch "Always allow". A device that another project has stays with it.
        with database() as db:
            for other in db.execute("SELECT id FROM projects WHERE id<>?", (project,)).fetchall():
                if identifier in setting(db, KEY + other["id"], {}).get("devices", ()):
                    raise ValueError(f"This device belongs to {project_row(db, other['id'])['name']}.")
        return row
    if identifier not in saved.get("devices", ()):
        raise ValueError("Assign this device to the project in Device Lab first")
    if agent and not saved.get("agents"):
        raise ValueError("The owner has control of the devices. Ask the owner to hand them over in Device Lab.")
    return row


def find(env, identifier):
    device = next((d for d in discover(env) if d["id"] == identifier), None)
    if device is None:
        raise ValueError("This device is off or no longer connected. Check it in Device Lab.")
    return device


def app_id(row, platform):
    value = row["env"].get("IOS_BUNDLE_IDENTIFIER", "") if platform == "ios" else row["android"].get("package") or ""
    if not (BUNDLE if platform == "ios" else PACKAGE).fullmatch(value):
        raise ValueError(f"Set {'IOS_BUNDLE_IDENTIFIER' if platform == 'ios' else 'the Android package'} in the project settings")
    return value


def simulator_app(value, bundle):
    """Installing over the same app keeps its data and sign-ins. A different app is refused."""
    path = pathlib.Path(value).expanduser() if isinstance(value, str) and value.strip() else None
    try:
        info = plistlib.loads((path / "Info.plist").read_bytes())
    except (TypeError, OSError, ValueError, plistlib.InvalidFileException):
        raise ValueError("Choose the .app folder that Xcode built for the simulator") from None
    if path.suffix != ".app" or info.get("CFBundleIdentifier") != bundle or "iPhoneSimulator" not in info.get("CFBundleSupportedPlatforms", []):
        raise ValueError("Choose this project's own app, built for the simulator")
    return str(path.resolve())


def capture(env, device):
    if device["platform"] == "android":
        raw = adb(env, device["serial"], "exec-out", "screencap", "-p")
    else:
        with tempfile.TemporaryDirectory(prefix="adm-device-") as folder:
            path = pathlib.Path(folder) / "screen.png"
            simctl(env, "io", device["id"], "screenshot", "--type=png", str(path))
            raw = path.read_bytes()
    if len(raw) > MAX_SCREEN:
        raise ValueError("The screenshot is too large")
    width, height = screen_size(raw)
    return {"png": base64.b64encode(raw).decode(), "width": width, "height": height}


def operate(project, action, identifier, fields, env, agent=False, authorize=None):
    if action not in ACTIONS or not isinstance(fields, dict) or set(fields) != set(ACTIONS[action]) \
            or fields.get("style", "light") not in ("light", "dark"):
        raise ValueError("Choose a supported device action with exact fields")
    if action == "install" and agent:
        raise ValueError("The owner installs simulator apps in Device Lab")
    row = allowed(project, identifier, agent, authorize)
    device = find(env, identifier)
    if device["platform"] == "android" and action in IOS_ONLY:
        raise ValueError("This action is only for iPhone simulators. Start and stop emulators under Emulators.")
    if action != "boot" and not device["booted"]:
        raise ValueError("Start the simulator first")
    if agent or action != "screenshot":  # The owner's live view would fill the log.
        host.audit(project, "device_" + action, device=identifier, by="agent" if agent else "owner")
    if action == "screenshot":
        result = capture(env, device)
        allowed(project, identifier, agent, authorize)  # The owner may have taken over meanwhile.
        return result
    if action in ("launch", "terminate"):
        app = app_id(row, device["platform"])
        if device["platform"] == "ios":
            simctl(env, action, identifier, app)
        elif action == "terminate":
            adb(env, device["serial"], "shell", "am", "force-stop", app)
        else:
            found = adb(env, device["serial"], "shell", "cmd", "package", "resolve-activity", "--brief", "-c", "android.intent.category.LAUNCHER", app,
                        problem=FAILED["launch"]).decode(errors="replace").split()
            if not found or not re.fullmatch(re.escape(app) + r"/[A-Za-z0-9_.$]+", found[-1]):
                raise ValueError(FAILED["launch"])
            adb(env, device["serial"], "shell", "am", "start", "-n", shlex.quote(found[-1]), problem=FAILED["launch"])
    elif action == "install":
        simctl(env, "install", identifier, simulator_app(fields["path"], app_id(row, "ios")), timeout=300)
    elif action == "appearance":
        simctl(env, "ui", identifier, "appearance", fields["style"])
    elif action == "boot":
        if not device["booted"]:
            simctl(env, "boot", identifier, timeout=60)
            boot = next((d["boot"] for d in discover(env) if d["id"] == identifier), None)
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                put_setting(db, STARTED, {**setting(db, STARTED, {}), identifier: boot})
    else:
        with database() as db:
            if not ours(db, device):
                raise ValueError("ADM did not start this simulator, so it will not shut it down. Close it in the Simulator app.")
        simctl(env, "shutdown", identifier, timeout=60)
    return {"performed": action, "device": identifier}
