"""Standalone installed-app QA. Local consent binds an exact device and package."""
import base64
import hashlib
import re
import subprocess
import time

from adm_android import tool
from adm_device_lab import DEVICE, PACKAGE, parse_devices, screen_size, SAFE_TEXT
from adm_store import database, integer, project_row, put_setting, setting

KEY = "standalone_qa:"
ACTIONS = {"status": (), "screenshot": (), "tap": ("x", "y", "screen_sha256"),
           "swipe": ("x", "y", "x2", "y2", "duration_ms", "screen_sha256"),
           "back": (), "text": ("text",)}
MAX_SCREEN = 16 * 1024 * 1024
ACTIONS.update({"appium_hierarchy": (), "appium_tap": ("index", "hierarchy_sha256", "screen_sha256")})


def adb(env, args, limit=MAX_SCREEN):
    try:
        result = subprocess.run([tool(env, "adb"), *args], env=env, capture_output=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("ADB did not respond; reconnect the selected test device") from None
    if result.returncode or len(result.stdout) > limit:
        raise ValueError("ADB operation failed or exceeded the output limit")
    return result.stdout


def target(serial, package):
    if not isinstance(serial, str) or not DEVICE.fullmatch(serial) or serial.startswith("-"):
        raise ValueError("Select an exact ADB device serial")
    if not isinstance(package, str) or not PACKAGE.fullmatch(package) or len(package) > 200:
        raise ValueError("Select an exact Android application package")


def connected(env, serial):
    rows = parse_devices(adb(env, ["devices"], 65536).decode(errors="replace"))
    if not any(row["serial"] == serial and row["state"] == "device" for row in rows):
        raise ValueError("Selected device is offline or unauthorized")


def foreground(env, base, package):
    state = adb(env, base + ["shell", "dumpsys", "activity", "activities"], 2_097_152).decode(errors="replace")
    rows = [line for line in state.splitlines() if "topResumedActivity" in line or "mResumedActivity" in line]
    packages = {match for line in rows for match in re.findall(r"([A-Za-z0-9_.]+)/[A-Za-z0-9_.$]+", line)}
    if packages != {package}:
        raise ValueError("Open the approved app manually; system dialogs and other apps are out of scope")
    windows = adb(env, base + ["shell", "dumpsys", "window", "windows"], 2_097_152).decode(errors="replace")
    focus_rows = [line for line in windows.splitlines() if "mCurrentFocus=" in line]
    if not focus_rows:
        # Some Android builds expose focus only in the unrestricted window dump.
        windows = adb(env, base + ["shell", "dumpsys", "window"], 2_097_152).decode(errors="replace")
        focus_rows = [line for line in windows.splitlines() if "mCurrentFocus=" in line]
    if not focus_rows or any(
        set(re.findall(r"([A-Za-z0-9_.]+)/[A-Za-z0-9_.$]+", line)) != {package}
        for line in focus_rows
    ):
        raise ValueError("Approved app must own the focused window; close overlays manually")


def idle(db):
    if setting(db, "self_update_pending", None) or db.execute(
        "SELECT 1 FROM jobs WHERE state IN ('queued','running','publishing') LIMIT 1").fetchone():
        raise ValueError("Finish active ADM jobs before using standalone QA")


def local_targets(project, env, serial=None):
    """Local-only discovery. No installed-package inventory is returned over MCP."""
    with database() as db:
        project_row(db, project)
    devices = parse_devices(adb(env, ["devices"], 65536).decode(errors="replace"))
    result = {"devices": [row for row in devices if row["state"] == "device"], "packages": []}
    if serial is not None:
        if not isinstance(serial, str) or not DEVICE.fullmatch(serial) or serial.startswith("-"):
            raise ValueError("Select an exact connected device")
        if not any(row["serial"] == serial for row in result["devices"]):
            raise ValueError("Selected device is not connected")
        listing = adb(env, ["-s", serial, "shell", "pm", "list", "packages", "-3"], 1_048_576)
        result["packages"] = sorted({line[8:] for line in listing.decode(errors="replace").splitlines()
                                     if line.startswith("package:") and PACKAGE.fullmatch(line[8:])})
    return result


def approve(project, serial, package, minutes, confirmed, env, appium_session=None):
    if confirmed is not True:
        raise ValueError("Local operator must explicitly approve the exact target")
    target(serial, package)
    integer(minutes, 1, 60, "Session minutes")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        idle(db)
        connected(env, serial)
        base = ["-s", serial]
        # Require a user-installed package; no system app control.
        listing = adb(env, base + ["shell", "pm", "list", "packages", "-3"], 1_048_576)
        if "package:" + package not in listing.decode(errors="replace").splitlines():
            raise ValueError("Select an installed third-party application")
        foreground(env, base, package)
        receipt = {"serial": serial, "package": package, "expires": time.time() + minutes * 60}
        if appium_session is not None:
            import adm_standalone_appium as appium
            appium.verify(appium_session, serial, package)
            foreground(env, base, package)
            receipt["appium_session"] = appium_session
        put_setting(db, KEY + project, receipt)
        return {key: value for key, value in receipt.items() if key != "appium_session"}


def revoke(project):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        put_setting(db, KEY + project, None)
    return True


def capture(env, base, package):
    foreground(env, base, package)
    raw = adb(env, base + ["exec-out", "screencap", "-p"])
    size = screen_size(raw)
    foreground(env, base, package)
    return raw, size


def validate(action, fields):
    if action not in ACTIONS or not isinstance(fields, dict) or set(fields) != set(ACTIONS[action]):
        raise ValueError("Choose a supported standalone QA action with exact fields")
    if action in ("tap", "swipe"):
        for key in ("x", "y", "x2", "y2") if action == "swipe" else ("x", "y"):
            integer(fields[key], 0, 8191, "Screen coordinate")
        if not isinstance(fields["screen_sha256"], str) or not re.fullmatch(r"[a-f0-9]{64}", fields["screen_sha256"]):
            raise ValueError("Use the current captured screen SHA-256")
    if action == "appium_tap":
        integer(fields["index"], 0, 249, "Element index")
        for key in ("hierarchy_sha256", "screen_sha256"):
            if not isinstance(fields[key], str) or not re.fullmatch(r"[a-f0-9]{64}", fields[key]):
                raise ValueError("Use current hierarchy and screen SHA-256")
    if action == "swipe":
        integer(fields["duration_ms"], 100, 3000, "Swipe duration")
    if action == "text" and (not isinstance(fields["text"], str) or not SAFE_TEXT.fullmatch(fields["text"])):
        raise ValueError("Use short synthetic test text only")


def operate(project, action, fields, env, authorize=None):
    validate(action, fields)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        if authorize:
            authorize(db)
        session = setting(db, KEY + project, None)
        if not session or session["expires"] <= time.time():
            raise ValueError("Standalone QA consent is missing or expired; approve locally")
        idle(db)
        serial, package = session["serial"], session["package"]
        target(serial, package)
        base = ["-s", serial]
        connected(env, serial)
        foreground(env, base, package)
        if action == "status":
            return {"package": package, "expires": session["expires"], "foreground": True,
                    "appium_bound": bool(session.get("appium_session"))}
        if action in ("appium_hierarchy", "appium_tap"):
            import adm_standalone_appium as appium
            sid = session.get("appium_session")
            if not sid:
                raise ValueError("Locally approve the exact Appium Inspector session first")
            result = appium.hierarchy(sid, serial, package)
            foreground(env, base, package)
            if session["expires"] <= time.time():
                raise ValueError("Standalone QA consent expired")
            if action == "appium_hierarchy":
                return result
            x, y = appium.tap_point(result, fields["index"], fields["hierarchy_sha256"])
            raw, (width, height) = capture(env, base, package)
            if hashlib.sha256(raw).hexdigest() != fields["screen_sha256"]:
                raise ValueError("Screen changed; capture again before interacting")
            if not (0 <= x < width and 0 <= y < height):
                raise ValueError("Element outside the approved screen")
            foreground(env, base, package)
            if session["expires"] <= time.time():
                raise ValueError("Standalone QA consent expired")
            adb(env, base + ["shell", "input", "tap", str(x), str(y)], 65536)
            return {"performed": action, "package": package, "element_index": fields["index"]}
        if action in ("screenshot", "tap", "swipe"):
            raw, (width, height) = capture(env, base, package)
            digest = hashlib.sha256(raw).hexdigest()
            if session["expires"] <= time.time():
                raise ValueError("Standalone QA consent expired")
            if action == "screenshot":
                return {"png": base64.b64encode(raw).decode("ascii"), "sha256": digest,
                        "width": width, "height": height}
            if digest != fields["screen_sha256"]:
                raise ValueError("Screen changed; capture again before interacting")
            points = [(fields["x"], fields["y"])]
            if action == "swipe":
                points.append((fields["x2"], fields["y2"]))
            if any(not (0 <= x < width and 0 <= y < height) for x, y in points):
                raise ValueError("Coordinates are outside the approved screen")
            args = [action, str(fields["x"]), str(fields["y"])]
            if action == "swipe":
                args += [str(fields["x2"]), str(fields["y2"]), str(fields["duration_ms"])]
        elif action == "back":
            args = ["keyevent", "4"]
        else:
            args = ["text", fields["text"].replace(" ", "%s")]
        foreground(env, base, package)
        if session["expires"] <= time.time():
            raise ValueError("Standalone QA consent expired")
        adb(env, base + ["shell", "input", *args], 65536)
        return {"performed": action, "package": package}
