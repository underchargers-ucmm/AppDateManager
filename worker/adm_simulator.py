"""iPhone simulators assigned to a project. Fixed simctl commands only; an agent never supplies one."""
import base64
import json
import pathlib
import re
import shutil
import subprocess
import tempfile

import adm_host as host
from adm_device_lab import screen_size
from adm_store import database, project_row, put_setting, setting

KEY = "simulators:"
STARTED = "simulators_started"  # {udid: boot time}. A later boot by someone else no longer matches.
ACTIONS = {"boot": (), "shutdown": (), "launch": (), "terminate": (), "screenshot": (), "appearance": ("style",)}
RUNTIME = re.compile(r"com\.apple\.CoreSimulator\.SimRuntime\.iOS-(\d+(?:-\d+)*)")
BUNDLE = re.compile(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
MAX_SCREEN = 16 * 1024 * 1024
FAILED = {"launch": "The app did not start. Install the app on this simulator first, then launch it.",
          "terminate": "The app is not running on this simulator."}


def simctl(env, *args, timeout=30):
    xcrun = shutil.which("xcrun", path=env.get("PATH"))
    if not xcrun:
        raise ValueError("Install Xcode on this Mac to use iPhone simulators")
    try:
        result = subprocess.run([xcrun, "simctl", *args], env=env, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError("The simulator did not respond. Check it in the Simulator app, then try again.") from None
    if result.returncode:  # The raw message can contain app output.
        raise ValueError(FAILED.get(args[0], f"Simulator command failed: {args[0]}"))
    return result.stdout


def discover(env):
    rows = []
    for runtime, devices in json.loads(simctl(env, "list", "-j", "devices", "available"))["devices"].items():
        version = RUNTIME.fullmatch(runtime)
        rows += [{"id": d["udid"], "platform": "ios", "kind": "simulator", "name": d["name"], "runtime": "iOS " + version[1].replace("-", "."),
                  "booted": d["state"] == "Booted", "state": d["state"], "boot": d.get("lastBootedAt")} for d in devices if version]
    return rows


def ours(db, device):
    started = setting(db, STARTED, {})
    return device["booted"] and device["id"] in started and started[device["id"]] == device["boot"]


def status(project, env):
    devices = discover(env)
    with database() as db:
        project_row(db, project)
        saved = setting(db, KEY + project, {})
        rows = [{**{k: v for k, v in d.items() if k != "boot"}, "assigned": d["id"] in saved.get("devices", ()), "started_by_adm": ours(db, d)}
                for d in devices]
    return {"simulators": rows, "agents": saved.get("agents", False)}


def assign(project, identifiers, env):
    known = {d["id"] for d in discover(env)}
    if not isinstance(identifiers, list) or any(not isinstance(i, str) for i in identifiers) or not set(identifiers) <= known:
        raise ValueError("Choose exact simulators from the current list")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        for row in db.execute("SELECT id FROM projects WHERE id<>?", (project,)).fetchall():
            if set(setting(db, KEY + row["id"], {}).get("devices", ())) & set(identifiers):
                raise ValueError(f"A selected simulator is assigned to {project_row(db, row['id'])['name']}. Remove it there first.")
        put_setting(db, KEY + project, {"devices": sorted(set(identifiers)), "agents": False})
    return status(project, env)


def set_agents(project, allowed):
    """The owner hands control to agents or takes it back. Taking it back also stops agent screenshots."""
    if type(allowed) is not bool:
        raise ValueError("Choose whether agents may control the simulators")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        saved = setting(db, KEY + project, {})
        if not saved.get("devices"):
            raise ValueError("Assign a simulator first")
        put_setting(db, KEY + project, {**saved, "agents": allowed})
    return {"agents": allowed}


def allowed(project, identifier, agent, authorize):
    with database() as db:
        row = project_row(db, project)
        if authorize:
            authorize(db)
        saved = setting(db, KEY + project, {})
    if identifier not in saved.get("devices", ()):
        raise ValueError("Assign this simulator to the project in Device Lab first")
    if agent and not saved.get("agents"):
        raise ValueError("The owner has control of the simulators. Ask the owner to hand them over in Device Lab.")
    return row


def capture(env, identifier):
    with tempfile.TemporaryDirectory(prefix="adm-simulator-") as folder:
        path = pathlib.Path(folder) / "screen.png"
        simctl(env, "io", identifier, "screenshot", "--type=png", str(path))
        if path.stat().st_size > MAX_SCREEN:
            raise ValueError("The simulator screenshot is too large")
        raw = path.read_bytes()
    width, height = screen_size(raw)
    return {"png": base64.b64encode(raw).decode(), "width": width, "height": height}


def operate(project, action, identifier, fields, env, agent=False, authorize=None):
    if action not in ACTIONS or not isinstance(fields, dict) or set(fields) != set(ACTIONS[action]) \
            or fields.get("style", "light") not in ("light", "dark"):
        raise ValueError("Choose a supported simulator action with exact fields")
    row = allowed(project, identifier, agent, authorize)
    device = next((d for d in discover(env) if d["id"] == identifier), None)
    if device is None:
        raise ValueError("This simulator no longer exists. Review the assignment in Device Lab.")
    if action != "boot" and not device["booted"]:
        raise ValueError("Start the simulator first")
    if agent or action != "screenshot":  # The owner's live view would fill the log.
        host.audit(project, "simulator_" + action, device=identifier, by="agent" if agent else "owner")
    if action == "screenshot":
        result = capture(env, identifier)
        allowed(project, identifier, agent, authorize)  # The owner may have taken over meanwhile.
        return result
    if action in ("launch", "terminate"):
        bundle = row["env"].get("IOS_BUNDLE_IDENTIFIER", "")
        if not BUNDLE.fullmatch(bundle):
            raise ValueError("Set IOS_BUNDLE_IDENTIFIER in the project settings")
        simctl(env, action, identifier, bundle)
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
