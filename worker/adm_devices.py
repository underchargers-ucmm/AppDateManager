"""Test devices assigned to a project: iPhone simulators, Android emulators and Android phones.

Fixed commands only; an agent never supplies one. adm_touch adds the live screen.
"""
import base64
import contextlib
import json
import pathlib
import plistlib
import re
import shlex
import shutil
import subprocess
import tempfile
import time

import adm_platform
import adm_host as host
from adm_android import tool
from adm_device_lab import AVD, PACKAGE, parse_devices, screen_size
from adm_store import database, project_row, put_setting, setting

KEY = "devices:"
STARTED = "devices_started"  # {udid: boot time}. A later boot by someone else no longer matches.
ACTIONS = {"boot": (), "shutdown": (), "launch": (), "terminate": (), "screenshot": (), "appearance": ("style",), "install": ("path",)}
RUNTIME = re.compile(r"com\.apple\.CoreSimulator\.SimRuntime\.iOS-(\d+-\d+)(?:-.+)?")
BUNDLE = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
IOS_ONLY = ("appearance",)
PORTS = range(5554, 5586, 2)  # ADB looks for emulators only here.
WAIT = 50  # Seconds that a start waits for Android. A caller may give up after a minute; the emulator starts anyway.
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
        raise ValueError("Install the Android SDK on this computer to use test devices" if adm_platform.WINDOWS else "Install Xcode or the Android SDK on this Mac to use test devices")
    for runtime, devices in (json.loads(simctl(env, "list", "-j", "devices", "available"))["devices"] if xcrun else {}).items():
        version = RUNTIME.fullmatch(runtime)
        rows += [{"id": d["udid"], "platform": "ios", "kind": "simulator", "name": d["name"], "runtime": "iOS " + version[1].replace("-", "."),
                  "booted": d["state"] == "Booted", "state": d["state"], "boot": d.get("lastBootedAt"), "serial": d["udid"]} for d in devices if version]
    running = set()
    for device in parse_devices(output([android, "devices", "-l"], env, "ADB did not answer", 15).decode(errors="replace")) if android else []:
        if device["state"] != "device":
            continue
        serial, name = device["serial"], None
        if serial.startswith("emulator-"):
            name = (adb(env, serial, "emu", "avd", "name").decode(errors="replace").splitlines() or [""])[0].strip()
            if not AVD.fullmatch(name):
                continue  # Still starting.
        release = adb(env, serial, "shell", "getprop", "ro.build.version.release").decode(errors="replace").strip()
        running.add(name)
        rows.append({"id": "avd:" + name if name else serial, "platform": "android", "kind": "emulator" if name else "phone", "name": name or serial,
                     "runtime": "Android " + release[:20], "booted": True, "state": "Booted", "boot": None, "serial": serial})
    rows += [{"id": "avd:" + name, "platform": "android", "kind": "emulator", "name": name, "runtime": "Android", "booted": False, "state": "Shutdown", "boot": None, "serial": None}
             for name in avds(env) if name not in running]
    return rows


def avds(env):
    program = tool(env, "emulator", required=False)
    if not program:
        return []
    return [line for line in output([program, "-list-avds"], env, "The Android emulator did not answer", 20).decode(errors="replace").splitlines() if AVD.fullmatch(line)]


def iphones(env):
    """iPhones that Xcode knows. ADM installs verified builds on the one in the project's iOS settings (install_ios_app); it cannot touch their screen."""
    xcrun = shutil.which("xcrun", path=env.get("PATH"))
    if not xcrun:
        return []
    with tempfile.TemporaryDirectory(prefix="adm-iphones-") as folder:
        path = pathlib.Path(folder) / "devices.json"
        try:
            output([xcrun, "devicectl", "list", "devices", "--timeout", "10", "--json-output", str(path)], env, "Xcode could not list iPhones", 25)
            found = json.loads(path.read_text())["result"]["devices"]
        except (OSError, ValueError, KeyError):
            return []
    return [{"id": row.get("hardwareProperties", {}).get("udid") or row.get("identifier"), "platform": "ios", "kind": "iphone", "name": row.get("deviceProperties", {}).get("name"),
             "runtime": "iOS " + str(row.get("deviceProperties", {}).get("osVersionNumber")), "connected": row.get("connectionProperties", {}).get("tunnelState") == "connected",
             "screen_control": False} for row in found if row.get("hardwareProperties", {}).get("platform") == "iOS"
            and row["hardwareProperties"].get("reality") != "simulated"]  # Xcode 27 lists the simulators here too.


def ours(db, device):
    started = setting(db, STARTED, {})
    if device["platform"] == "android":
        return device["booted"] and device["kind"] == "emulator" and process(started.get(device["id"]), device["name"])
    return device["booted"] and device["id"] in started and started[device["id"]] == device["boot"]


def process(pid, name):
    """True while this number is still the emulator that ADM started. A number alone could be a newer program's."""
    if type(pid) is not int:
        return False
    if adm_platform.WINDOWS:
        shown = adm_platform.adm_windows.processes().get(pid, (0, ""))[1].split()
    else:
        shown = subprocess.run(["/bin/ps", "-o", "args=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout.split()
    return "-avd" in shown and shown[shown.index("-avd") + 1:][:1] == [name]


def owner_of(db, identifier, but=None):
    """The project that has this device, in the live screens or in the older Device Lab."""
    for row in db.execute("SELECT id FROM projects ORDER BY rowid").fetchall():
        pair = (setting(db, "device_lab:" + row["id"], None) or {}).values()
        has = {*setting(db, KEY + row["id"], {}).get("devices", ()), *setting(db, "physical_devices:" + row["id"], ()), *("avd:" + role["avd"] if role["avd"] else role["serial"] for role in pair)}
        if row["id"] != but and identifier in has:
            return row["id"]
    return None


def survey(project, env):
    """Every device with the project that has it, for an agent that looks for a free one."""
    rows = discover(env)
    with database() as db:
        names = {row["id"]: project_row(db, row["id"])["name"] for row in db.execute("SELECT id FROM projects").fetchall()}
        saved = setting(db, KEY + project, {})
        result = [{**{key: value for key, value in row.items() if key not in ("boot", "serial")}, "assigned_to": names.get(owner_of(db, row["id"])), "started_by_adm": ours(db, row)} for row in rows]
    return {"devices": result, "iphones": iphones(env), "assigned_here": saved.get("devices", []), "owner_took_control": bool(saved.get("taken"))}


def change(project, identifier, on, env, by):
    """An agent assigns a free device, or gives one of this project back. What the owner took over stays as it is."""
    if on and identifier not in {row["id"] for row in discover(env)}:
        raise ValueError("Choose an exact id from discover.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        saved = setting(db, KEY + project, {})
        if saved.get("taken"):
            raise ValueError("The owner has control of this project's devices. Ask the owner to hand them over in Testing.")
        if on and (other := owner_of(db, identifier, but=project)):
            raise ValueError(f"This device belongs to {project_row(db, other)['name']}. Choose a free one; the owner can move it in Testing.")
        if not on and identifier not in saved.get("devices", ()):
            raise ValueError("This device is not assigned to this project.")
        devices = {*saved.get("devices", ()), identifier} if on else set(saved["devices"]) - {identifier}
        put_setting(db, KEY + project, {**saved, "devices": sorted(devices), "agents": saved.get("agents", False)})
    host.audit(project, "device_assign" if on else "device_unassign", device=identifier, by=by)
    return survey(project, env)


def status(project, env):
    import adm_always
    import adm_policy as policy
    devices = discover(env)
    with database() as db:
        project_row(db, project)
        saved = setting(db, KEY + project, {})
        rows = [{**{k: v for k, v in d.items() if k not in ("boot", "serial")}, "assigned": d["id"] in saved.get("devices", ()), "started_by_adm": ours(db, d)}
                for d in devices]
        standing = policy.all_on(db) or adm_always.on(db, project)  # Agents then need no hand-over, until the owner takes control.
    return {"devices": rows, "agents": bool(saved.get("agents") or standing and not saved.get("taken"))}


def assign(project, identifiers, env):
    known = {d["id"] for d in discover(env)}
    with database() as db:
        kept = set(setting(db, KEY + project, {}).get("devices", ()))  # One that is switched off stays assigned.
    if not isinstance(identifiers, list) or any(not isinstance(i, str) for i in identifiers) or not set(identifiers) <= known | kept:
        raise ValueError("Choose exact devices from the current list")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        for identifier in identifiers:
            if other := owner_of(db, identifier, but=project):
                raise ValueError(f"A selected device is assigned to {project_row(db, other)['name']}. Remove it there first.")
        put_setting(db, KEY + project, {"devices": sorted(set(identifiers)), "agents": False, "taken": setting(db, KEY + project, {}).get("taken", False)})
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
    if agent == "always" and not saved.get("taken"):  # Always allow, or Trusted Agent Mode. A device that another project has stays with it.
        with database() as db:
            if other := owner_of(db, identifier, but=project):
                raise ValueError(f"This device belongs to {project_row(db, other)['name']}.")
        return row
    if identifier not in saved.get("devices", ()):
        raise ValueError("Assign this device to the project in Testing first")
    if agent and not saved.get("agents"):
        raise ValueError("The owner has control of the devices. Ask the owner to hand them over in Testing.")
    return row


def find(env, identifier):
    device = next((d for d in discover(env) if d["id"] == identifier), None)
    if device is None:
        raise ValueError("This device is off or no longer connected. Check it in Testing.")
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


def apk(env, value, package):
    """The file when it is this project's own app. Android keeps the app's data and sign-ins when the signature is the same, and refuses otherwise."""
    path = pathlib.Path(value).expanduser() if isinstance(value, str) and value.strip() else None
    if not path or path.suffix != ".apk" or not path.is_file():
        raise ValueError("Choose the .apk file that was built for this project")
    shown = output([tool(env, "apkanalyzer"), "manifest", "application-id", str(path)], env, "Android could not read this .apk", 60).decode(errors="replace").strip()
    if shown != package:
        raise ValueError(f"This .apk is {shown[:120]}, not this project's app {package}")
    return str(path.resolve())


def attached(env):
    return {row["serial"]: row["state"] for row in parse_devices(output([tool(env, "adb"), "devices"], env, "ADB did not answer", 15).decode(errors="replace"))}


def start_emulator(env, name):
    """Start an emulator in its own window, with its data as it is. The Device Lab gives some a fixed port."""
    busy = set(attached(env))
    with database() as db:
        pairs = [role for row in db.execute("SELECT value FROM settings WHERE key LIKE 'device_lab:%'") for role in json.loads(row["value"]).values() if role["avd"]]
    serial = next((role["serial"] for role in pairs if role["avd"] == name), None)
    serial = serial or next((f"emulator-{port}" for port in PORTS if f"emulator-{port}" not in busy | {role["serial"] for role in pairs}), None)
    if not serial or serial in busy:
        raise ValueError("Its port is in use by another emulator. Shut that one down first.")
    started = subprocess.Popen([tool(env, "emulator"), "-avd", name, "-port", serial.split("-")[1]], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        put_setting(db, STARTED, {**setting(db, STARTED, {}), "avd:" + name: started.pid})
    until = time.monotonic() + WAIT
    while time.monotonic() < until:
        if started.poll() is not None:
            raise ValueError("The emulator ended while starting. It may already run elsewhere, or the Mac has too little memory or space.")
        try:
            if output([tool(env, "adb"), "-s", serial, "shell", "getprop", "sys.boot_completed"], env, "", 10).strip() == b"1":
                return True
        except ValueError:
            # On a busy Mac adb can connect before Android has read its key, and then stays "unauthorized" for good. Android still decides.
            with contextlib.suppress(ValueError):
                if attached(env).get(serial) == "unauthorized":
                    output([tool(env, "adb"), "-s", serial, "reconnect"], env, "ADB did not answer", 15)
        time.sleep(1)
    return False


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
    if action == "install" and agent and agent != "always":
        raise ValueError("Installing needs Trusted Agent Mode or Always allow. Otherwise the owner installs apps in Testing.")
    row = allowed(project, identifier, agent, authorize)
    device = find(env, identifier)
    if device["platform"] == "android" and action in IOS_ONLY:
        raise ValueError("This action is only for iPhone simulators.")
    if action in ("boot", "shutdown") and device["kind"] == "phone":
        raise ValueError("ADM does not start or shut down a real phone.")
    if action != "boot" and not device["booted"]:
        raise ValueError("Start the device first, with boot")
    ready = True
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
        if device["platform"] == "ios":
            simctl(env, "install", identifier, simulator_app(fields["path"], app_id(row, "ios")), timeout=300)
        else:
            adb(env, device["serial"], "install", "-r", apk(env, fields["path"], app_id(row, "android")), timeout=300,
                problem="Android did not accept this app. An app with another signature is already there; ADM does not remove it, because its data would go too.")
    elif action == "appearance":
        simctl(env, "ui", identifier, "appearance", fields["style"])
    elif action == "boot":
        if device["platform"] == "android" and not device["booted"]:
            ready = start_emulator(env, device["name"])
        elif not device["booted"]:
            simctl(env, "boot", identifier, timeout=60)
            boot = next((d["boot"] for d in discover(env) if d["id"] == identifier), None)
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                put_setting(db, STARTED, {**setting(db, STARTED, {}), identifier: boot})
            try:  # "boot" answers at once. Until iOS is really up, the next step would only hear that the device does not respond.
                simctl(env, "bootstatus", identifier, timeout=WAIT)
            except ValueError:
                ready = False
    else:
        with database() as db:
            if not ours(db, device):
                raise ValueError("ADM did not start this device, so it will not shut it down. Close it in its own window.")
        if device["platform"] == "ios":
            simctl(env, "shutdown", identifier, timeout=60)
        else:
            adb(env, device["serial"], "emu", "kill")
    return {"performed": action, "device": identifier, **({} if ready else {"ready": False, "next": "The device is still starting. Wait a moment, then try the next step."})}
