"""Android preflight, dedicated device assignments and queued local test automation."""
import adm_diagnostics as diag
import adm_runtime
import base64
import binascii
import hashlib
import ipaddress
import json
import math
import os
import pathlib
import re
import struct
import subprocess
import time
import uuid
import zlib
import xml.etree.ElementTree as ET

from adm_android import tool, inspect, java_certificates, check_certs
import adm_keys as keychain
from adm_store import ROOT, database, project_row, setting, put_setting, digest_file, encode, contained, integer
from adm_process import Cancelled, Failed

ROLES = ("client", "tasker")
AVD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
SERIAL = re.compile(r"emulator-[0-9]{4,5}")
DEVICE = re.compile(r"[A-Za-z0-9_.:\[\]-]{1,120}")

def probe(env, name, *args):
    binary = tool(env, name, required=False)
    if not binary:
        return None
    try:
        result = subprocess.run([binary, *args], env=env, capture_output=True, text=True, timeout=8)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout + result.stderr if result.returncode == 0 else None

def parse_devices(output):
    rows = []
    for line in (output or "").splitlines():
        fields = line.split()
        if len(fields) >= 2 and DEVICE.fullmatch(fields[0]) and fields[1] in {"device", "offline", "unauthorized", "recovery", "bootloader", "sideload"}:
            virtual = bool(SERIAL.fullmatch(fields[0]))
            transport = "emulator" if virtual else ("wireless" if ":" in fields[0] or "_adb-tls-connect" in fields[0] else "usb")
            rows.append({"serial": fields[0], "state": fields[1], "virtual": virtual, "transport": transport})
    return rows

def validate_pair(pair):
    if not isinstance(pair, dict) or set(pair) != set(ROLES):
        raise ValueError("Provide exactly two test profiles")
    for role in ROLES:
        row = pair[role]
        if not isinstance(row, dict) or set(row) != {"avd", "serial"}:
            raise ValueError("Only AVD and serial are accepted; never enter credentials")
        if not isinstance(row["avd"], str) or not isinstance(row["serial"], str) or not DEVICE.fullmatch(row["serial"]):
            raise ValueError("Select a valid dedicated test device")
        if SERIAL.fullmatch(row["serial"]):
            if not AVD.fullmatch(row["avd"]):
                raise ValueError("Select the AVD matching the emulator serial")
            port = int(row["serial"].split("-")[1])
            if port % 2 or not 5554 <= port <= 5682:
                raise ValueError("Choose an even emulator port from 5554 to 5682")
        elif row["avd"] or row["serial"].startswith("emulator-"):
            raise ValueError("Physical test devices must leave AVD blank and use their actual serial")
    if pair["client"]["serial"] == pair["tasker"]["serial"] or (pair["client"]["avd"] and pair["client"]["avd"] == pair["tasker"]["avd"]):
        raise ValueError("Client and Tasker must have distinct devices")
    return pair

def save_pair(project, pair, env, provision_job=None):
    pair = validate_pair(pair)
    available = (probe(env, "emulator", "-list-avds") or "").splitlines()
    if any(row["avd"] and row["avd"] not in available for row in pair.values()):
        raise ValueError("Create the configured AVDs locally first")
    detected = {row["serial"]: row["state"] for row in parse_devices(probe(env, "adb", "devices"))}
    if any(not row["avd"] and detected.get(row["serial"]) != "device" for row in pair.values()):
        raise ValueError("Connect and authorize the dedicated physical test phone first")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        if setting(db, "self_update_pending", None) or db.execute("""SELECT 1 FROM jobs WHERE id<>? AND (state IN ('running','publishing')
                OR (kind IN ('device_lab','provision_emulators') AND project=? AND state='queued'))""", (provision_job or 0, project)).fetchone():
            raise ValueError("Finish active and queued Device Lab jobs before changing assignments")
        for row in db.execute("SELECT key,value FROM settings WHERE key LIKE 'device_lab:%' AND key<>?", ("device_lab:" + project,)):
            other = json.loads(row["value"])
            if {x["serial"] for x in pair.values()} & {x["serial"] for x in other.values()} or {x["avd"] for x in pair.values() if x["avd"]} & {x["avd"] for x in other.values() if x["avd"]}:
                raise ValueError("A test device is already assigned to another project")
        other_devices = {item for row in db.execute("SELECT value FROM settings WHERE key LIKE 'physical_devices:%' AND key<>?", ("physical_devices:" + project,))
                         for item in json.loads(row["value"])}
        if other_devices & {row["serial"] for row in pair.values()}:
            raise ValueError("A physical test device is already assigned to another project")
        if any(setting(db, "display:" + project + ":" + role, None) for role in ROLES):
            raise ValueError("Restore display before changing assignments")
        if any(setting(db, "device_lab_network:" + project + ":" + role, None) for role in ROLES):
            raise ValueError("Restore the original emulator network before changing assignments")
        if setting(db, "device_lab:" + project, None) != pair:
            put_setting(db, "device_lab_enabled:" + project, False)
            put_setting(db, "device_lab_identities:" + project, {})
            accounts = setting(db, "test_accounts:" + project, None)
            if accounts:
                accounts["assignments"] = {}
                put_setting(db, "test_accounts:" + project, accounts)
        if setting(db, "device_lab:" + project, None) != pair:
            put_setting(db, "device_lab_gps_seed:" + project, {})
            put_setting(db, "device_lab_gps_seed_b:" + project, {})
        put_setting(db, "device_lab:" + project, pair)
    return pair

def verification_rows(config, head, validated, receipt, tools):
    def row(name, status, detail):
        return {"name": name, "status": status, "detail": detail}
    match = bool(receipt and head and receipt.get("sha") == head)
    pkg = config["package"]
    pins = bool(config["sha1"] and config["sha256"])
    meta = receipt["metadata"] if match else {}
    identity = bool(pkg and meta.get("package") == pkg)
    signer = bool(pins and all(meta.get(key) == config[key] for key in ("sha1", "sha256")))
    version = meta.get("version_code")
    return [
        row("Validated source SHA", "passed" if head and validated else "pending", head or "Fetch the configured branch first"),
        row("Production backend", "external", "Requires independent backend connection and integration evidence; ADM does not infer this from a build."),
        row("Android package", "passed" if identity else "configured" if pkg else "blocked", pkg or "Set the application identifier in Projects → Android"),
        row("Signing certificate", "passed" if signer else "configured" if pins else "blocked", "Recorded certificate matches both pins" if signer else "Pin both release certificate SHA-1 and SHA-256, then verify the signed APK"),
        row("Version code", "passed" if identity and signer and type(version) is int and version > 0 and version >= config["version_floor"] else "pending", f"Recorded code: {version}; configured floor: {config['version_floor']}" if version else f"Await verified APK/AAB receipt; configured floor: {config['version_floor']}"),
        row("Local SDK and JDK", "passed" if all(tools.values()) else "blocked", "; ".join(f"{k}: {'OK' if v else 'missing or failed'}" for k,v in tools.items()) + ". Project-specific compatibility still requires a build.")
    ]

def inventory(project, env):
    import adm_permissions
    with database() as db:
        routine = adm_permissions.full_development(db, project)
        p = project_row(db, project)
        pair = setting(db, "device_lab:" + project, None)
        physical = setting(db, "physical_devices:" + project, [])
        enabled = setting(db, "device_lab_enabled:" + project, False) is True
        identities = setting(db, "device_lab_identities:" + project, {})
        seeds = setting(db, "device_lab_gps_seed:" + project, {})
        gps_seed = {role: seed for role, seed in seeds.items() if role in ROLES and pair and pair[role]["avd"] and seed["row"] == pair[role]}
        secondary = setting(db, "device_lab_gps_seed_b:" + project, {})
        gps_seed_b = {role: seed for role, seed in secondary.items() if role in ROLES and pair and pair[role]["avd"] and seed["row"] == pair[role]}
        overrides = [role for role in ROLES if setting(db,"display:"+project+":"+role,None)]
        recovery = [role for role in ROLES if setting(db, "device_lab_network:" + project + ":" + role, None)]
        artifacts = [dict(row) for row in db.execute("""SELECT a.id,a.sha256,j.sha,a.metadata FROM artifacts a
            JOIN jobs j ON j.id=a.job WHERE a.project=? AND a.kind='apk' AND j.state='success' AND j.sha IS NOT NULL ORDER BY a.id DESC LIMIT 30""", (project,))]
        artifacts = [{"id": row["id"], "sha": row["sha"], "sha256": row["sha256"], "version_code": json.loads(row["metadata"]).get("version_code")} for row in artifacts]
        runs = [dict(row) for row in db.execute("SELECT id,sha,state,detail FROM jobs WHERE project=? AND kind='device_lab' ORDER BY id DESC LIMIT 30", (project,))]
        head = p["remote_sha"]
        validated = db.execute("SELECT 1 FROM jobs WHERE project=? AND sha=? AND state='success' AND kind IN ('tests','build','auto') LIMIT 1", (project,head)).fetchone()
        record = db.execute("SELECT a.metadata,j.sha FROM artifacts a JOIN jobs j ON j.id=a.job WHERE a.project=? AND a.kind IN ('apk','aab') AND j.state='success' AND j.sha=? ORDER BY a.id DESC LIMIT 1", (project,head)).fetchone()
        receipt = {"metadata": json.loads(record["metadata"]), "sha": record["sha"]} if record else None
    sdk = env.get("ANDROID_HOME") or env.get("ANDROID_SDK_ROOT")
    tools = {"SDK platforms": bool(sdk and any(x.is_file() for x in pathlib.Path(sdk).glob("platforms/android-*/android.jar"))),
             "java": probe(env, "java", "-version") is not None,
             "javac": probe(env, "javac", "-version") is not None,
             "adb": probe(env, "adb", "version") is not None,
             "apksigner": probe(env, "apksigner", "version") is not None,
             "apkanalyzer": bool(tool(env, "apkanalyzer", required=False))}
    import adm_avd
    return {"routine_access": routine, "profiles":diag.PROFILES,"networks":NETWORKS,"overrides":overrides,"images": adm_avd.images(env), "pair": pair, "enabled": enabled, "identities": identities, "gps_seed": gps_seed, "gps_seed_b": gps_seed_b, "network_recovery": recovery, "artifacts": artifacts, "runs": runs, "devices": parse_devices(probe(env, "adb", "devices", "-l")), "physical_devices": physical,
            "avds": [x.strip() for x in (probe(env, "emulator", "-list-avds") or "").splitlines() if AVD.fullmatch(x.strip())],
            "verification": verification_rows(p["android"], head, bool(validated), receipt, tools)}


def confirm_identity(project, role, confirmed):
    """Local operator attestation only. Never read Google accounts or credentials."""
    if role not in ROLES or type(confirmed) is not bool:
        raise ValueError("Choose a test identity and explicit confirmation")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        pair = validate_pair(setting(db, "device_lab:" + project, None))
        if setting(db, "self_update_pending", None) or db.execute(
            "SELECT 1 FROM jobs WHERE project=? AND kind='device_lab' AND state IN ('queued','running')", (project,)
        ).fetchone():
            raise ValueError("Finish Device Lab jobs or ADM update before confirming identities")
        identities = setting(db, "device_lab_identities:" + project, {})
        if confirmed:
            identities[role] = {"confirmed_at": time.time(), "serial": pair[role]["serial"]}
        else:
            identities.pop(role, None)
        put_setting(db, "device_lab_identities:" + project, identities)
    return identities

def signing_preflight(project, env):
    """Verify the local key entry and optional private-key access without exporting secrets."""
    config = project["android"]
    def reply(code, detail, key_password="not_checked", status="blocked"):
        return {"status": status, "code": code, "detail": detail, "key_password": key_password}
    if not config["package"] or not config["sha1"] or not config["sha256"]:
        return reply("identity_missing", "Set the verified production package and both trusted certificate pins first.")
    if not config["keystore"] or not config["alias"] or not pathlib.Path(config["keystore"]).is_file():
        return reply("keystore_missing", "Select the existing local release keystore and its alias.")
    binary = tool(env, "keytool", required=False)
    if not binary:
        return reply("keytool_missing", "Install the project JDK with keytool.")
    try:
        password = keychain.resolve(project["id"], "ADM_STORE_PASSWORD")
    except (ValueError, OSError):
        return reply("store_credential_unavailable", "Keystore password is missing or unavailable in the local Keychain.")
    if not password:
        return reply("store_credential_empty", "Save the original keystore password in ADM Credentials.")
    common = [binary, "-J-Duser.language=en", "-J-Duser.country=US"]
    options = ["-keystore", config["keystore"], "-alias", config["alias"], "-storepass:env", "ADM_STORE_PASSWORD"]
    private_env = {**env, "ADM_STORE_PASSWORD": password}
    try:
        result = subprocess.run(common + ["-list", "-v"] + options, env=private_env,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
        if result.returncode:
            # Never include raw subprocess text in a remote response.
            error = (result.stdout + result.stderr).lower()
            if "password was incorrect" in error or "keystore was tampered with" in error or "password verification failed" in error:
                return reply("store_password_rejected", "The original keystore password was rejected. Update ADM_STORE_PASSWORD locally.")
            if "alias" in error and "does not exist" in error:
                return reply("alias_not_found", "The configured alias does not exist in this keystore.")
            return reply("keytool_list_failed", "Keytool could not read this keystore. Review the local file and JDK.")
        if "PrivateKeyEntry" not in result.stdout:
            return reply("not_private_key", "The selected alias is not a private-key entry.")
        try:
            check_certs(java_certificates(result.stdout), config)
        except ValueError:
            return reply("certificate_mismatch", "The certificate does not match both trusted pins. Review the selected identity locally.")
        try:
            key_password = keychain.resolve(project["id"], "ADM_KEY_PASSWORD")
        except (ValueError, OSError):
            return reply("key_credential_unavailable", "Certificate pins match, but ADM_KEY_PASSWORD is unavailable.", "missing")
        if not key_password:
            return reply("key_credential_empty", "Certificate pins match, but the key password is empty.", "missing")
        # A certificate request signs a public CSR without modifying the keystore.
        # Discard the CSR and all process output. No key or password leaves the Mac.
        proof = subprocess.run(common + ["-certreq"] + options + ["-keypass:env", "ADM_KEY_PASSWORD"],
                               env={**private_env, "ADM_KEY_PASSWORD": key_password},
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        if proof.returncode:
            return reply("key_access_failed", "Certificate pins match, but private-key access failed. Check ADM_KEY_PASSWORD and JDK.", "failed")
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return reply("keytool_unavailable", "Local keytool verification could not finish. Check JDK and Keychain access.")
    return reply("verified", "Existing private-key entry, certificate pins and local signing access verified. Signed APK validation is still required.", "passed", "passed")


# This is a bounded, typed action vocabulary, not a shell or an arbitrary
# device command proxy. Device state mutations share the existing worker queue.
OPERATIONS = {
    "boot": (), "stop": (), "install": (), "inspect_installed": (), "launch": (), "relaunch": (), "screenshot": (),
    "assert_app_foreground": (), "find": ("selector",), "tap_view": ("selector",),
    "wait_view": ("selector", "seconds"), "wait_absent": ("selector", "seconds"), "tap": ("x", "y"),
    "tap_verified": ("x","y","screen_sha256"),
    "swipe": ("x", "y", "x2", "y2", "duration_ms"), "text": ("text",),
    "back": (), "wait": ("seconds",), "gps": ("latitude", "longitude"),
    "gps_seed": ("latitude", "longitude"), "gps_seed_b": ("latitude", "longitude"),
    "gps_seed_apply": ("slot",), "gps_seed_clear": (),
    "permission": ("permission", "granted"), "offline": (), "online": (),
    "crashes": (), "maestro": (), "restart": (), "hierarchy": (),
    "key": ("key",), "rotate": ("orientation",), "gps_route": ("points",),
    "network": ("profile",), "gallery_list": (), "gallery_add": ("fixture",), "gallery_remove": ("name",),
    "logcat": ("limit", "level"),
    "local_mirror": ("seconds",),
    "remote_preview": ("seconds",),
    "continuous_video": ("seconds",),
}
NO_ARTIFACT = {"boot", "stop", "restart", "wait", "online", "gallery_list", "gallery_add", "gallery_remove", "rotate", "gps_seed_clear"}
EMULATOR_ONLY = {"boot", "stop", "restart", "gps", "gps_route", "gps_seed", "gps_seed_b", "gps_seed_apply", "gps_seed_clear", "offline", "online", "network",
                 "gallery_list", "gallery_add", "gallery_remove", "rotate", "local_mirror", "remote_preview", "continuous_video"}
NETWORKS = diag.NETWORKS
OPERATIONS.update(diag.FIELDS)
EMULATOR_ONLY.update(diag.FIELDS)
NO_ARTIFACT.update({"display_layout","display_insets","display_state","display_reset","display_custom","display_profile","font_scale","network_state"})
KEYS = {"back": "4", "home": "3", "enter": "66", "tab": "61"}
FIXTURES = {"checkerboard", "color-bars"}
LEVELS = "VDIWEF"
MEDIA_DIR = "/sdcard/Pictures/ADM-Test"
MEDIA_NAME = re.compile(r"adm-(?:checkerboard|color-bars)-[a-f0-9]{12}\.png")
PERMISSIONS = {
    "camera": ("android.permission.CAMERA",),
    "microphone": ("android.permission.RECORD_AUDIO",),
    "location": ("android.permission.ACCESS_COARSE_LOCATION", "android.permission.ACCESS_FINE_LOCATION"),
    "notifications": ("android.permission.POST_NOTIFICATIONS",),
}
SYSTEM_DIALOGS = {"com.android.permissioncontroller", "com.google.android.permissioncontroller"}
SAFE_TEXT = re.compile(r"[A-Za-z0-9 @._,+-]{1,120}")
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:[.][A-Za-z][A-Za-z0-9_]*)+")
BOUNDS = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")

def coordinates(point):
    for key, limit in (("latitude", 90), ("longitude", 180)):
        value = point[key]
        if type(value) not in (float, int) or not math.isfinite(value) or not -limit <= value <= limit:
            raise ValueError("Use valid simulated coordinates")


def validate_steps(steps, local_mirror=False):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 60:
        raise ValueError("Provide 1–60 Device Lab steps")
    for step in steps:
        if not isinstance(step, dict) or step.get("role") not in ROLES or step.get("action") not in OPERATIONS:
            raise ValueError("Choose a supported action and assigned role")
        action = step["action"]
        if action == "continuous_video":
            if len(steps)>2 or any(not isinstance(s,dict) or s.get("action")!="continuous_video" or s.get("seconds")!=step.get("seconds") or s.get("role") not in ROLES for s in steps) or len({s["role"] for s in steps})!=len(steps):
                raise ValueError("Select one or both distinct roles for a single continuous video session")
            integer(step.get("seconds"),10,120,"Video seconds")
        if action == "remote_preview":
            if len(steps) != 1:
                raise ValueError("Remote preview requires a separate bounded run")
            integer(step.get("seconds"), 10, 120, "Preview seconds")
        if action == "local_mirror":
            if local_mirror is not True or len(steps) != 1:
                raise ValueError("Continuous video requires a separate locally approved desktop preview")
            integer(step.get("seconds"), 10, 120, "Preview seconds")
        if set(step) != {"role", "action", *OPERATIONS[action]}:
            raise ValueError("Unexpected or missing fields in Device Lab step")
        diag.validate(step)
        if action=="runtime_start" and step is not steps[-1]:
            raise ValueError("Continuous monitoring must be the last step. Stop it to restore networking")
        if action in {"find", "tap_view", "wait_view", "wait_absent"}:
            if not isinstance(step["selector"], str) or not 1 <= len(step["selector"]) <= 160 or any(ord(c) < 32 for c in step["selector"]):
                raise ValueError("Use a short exact accessibility label, text or resource ID")
        if action == "tap_verified" and (not isinstance(step["screen_sha256"],str) or not re.fullmatch(r"[a-f0-9]{64}",step["screen_sha256"])):
            raise ValueError("Use the captured screen SHA-256")
        if action in {"tap", "tap_verified", "swipe"}:
            for key in ("x", "y", "x2", "y2") if action == "swipe" else ("x", "y"):
                integer(step[key], 0, 8192, "Screen coordinate")
            if action == "swipe":
                integer(step["duration_ms"], 100, 3000, "Swipe duration")
        if action in {"wait", "wait_view", "wait_absent"}:
            integer(step["seconds"], 1, 30, "Wait seconds")
        if action in {"gps", "gps_seed", "gps_seed_b"}:
            coordinates(step)
        if action == "gps_seed_apply" and step["slot"] not in ("a", "b"):
            raise ValueError("Select GPS slot a or b")
        if action == "gps_route":
            points = step["points"]
            if not isinstance(points, list) or not 1 <= len(points) <= 30:
                raise ValueError("Provide 1–30 simulated route points")
            for point in points:
                if not isinstance(point, dict) or set(point) != {"latitude", "longitude", "seconds"}:
                    raise ValueError("Provide location and delay for each route point")
                coordinates(point)
                integer(point["seconds"], 0, 10, "Route point delay")
            if sum(point["seconds"] for point in points) > 120:
                raise ValueError("A simulated route may take at most 120 seconds")
        options = {"key": ("key", KEYS), "rotate": ("orientation", (*diag.ROTATION, "auto")),
                   "network": ("profile", NETWORKS), "gallery_add": ("fixture", FIXTURES),
                   "logcat": ("level", LEVELS)}
        if action in options:
            field, choices = options[action]
            if not isinstance(step[field], str) or step[field] not in list(choices):
                raise ValueError("Select a supported " + field)
        if action == "gallery_remove" and (not isinstance(step["name"], str) or not MEDIA_NAME.fullmatch(step["name"])):
            raise ValueError("Choose a named ADM synthetic fixture")
        if action == "logcat":
            integer(step["limit"], 1, 200, "Logcat limit")
        if action == "permission" and (step["permission"] not in PERMISSIONS or type(step["granted"]) is not bool):
            raise ValueError("Choose a supported runtime permission and grant/revoke")
        if action == "text" and (not isinstance(step["text"], str) or not SAFE_TEXT.fullmatch(step["text"])):
            raise ValueError("Use simple synthetic text; never enter passwords, tokens or shell syntax")
    if sum(s["seconds"] for s in steps if s["action"]=="runtime_watch") > 120 or sum(
            s["action"] in ("speed_test","upload_test","ping_test","backend_test") for s in steps) > 6:
        raise ValueError("Limit runs to 120 seconds of monitoring and six probes")
    return steps

def set_enabled(project, enabled):
    if type(enabled) is not bool:
        raise ValueError("Explicit local test-device authorization required")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        if setting(db, "self_update_pending", None):
            raise ValueError("ADM update is holding the queue")
        if enabled and not setting(db, "physical_devices:" + project, []):
            validate_pair(setting(db, "device_lab:" + project, None))
        elif not enabled and any(setting(db, "display:"+project+":"+role, None) for role in ROLES):
            raise ValueError("Restore display before disabling Device Lab")
        elif not enabled and any(setting(db, "device_lab_network:" + project + ":" + role, None) for role in ROLES):
            raise ValueError("Restore test networking before disabling Device Lab")
        if db.execute("SELECT 1 FROM jobs WHERE project=? AND kind='device_lab' AND state IN ('running','queued')", (project,)).fetchone():
            raise ValueError("Cancel or finish Device Lab jobs first")
        put_setting(db, "device_lab_enabled:" + project, enabled)
    return enabled

def prepare_request(db, project, data, local_mirror=False):
    if setting(db, "device_lab_enabled:" + project["id"], False) is not True or data.get("approved") is not True:
        raise ValueError("Enable dedicated test-device control in the desktop Device Lab and approve this run")
    if project["adapter"] not in ("expo", "react-native", "android", "flutter"):
        raise ValueError("Device Lab requires an Android-capable project")
    physical = data.get("physical_devices")
    if physical is None:
        pair = validate_pair(setting(db, "device_lab:" + project["id"], None))
    else:
        assigned = set(setting(db, "physical_devices:" + project["id"], []))
        if (not isinstance(physical, list) or not 1 <= len(physical) <= len(ROLES)
                or any(not isinstance(serial, str) or serial not in assigned for serial in physical)
                or len(set(physical)) != len(physical)):
            raise ValueError("Select one or two locally assigned physical devices")
        pair = {role: {"avd": "", "serial": serial} for role, serial in zip(ROLES, physical)}
    steps = validate_steps(data.get("steps"), local_mirror=local_mirror)
    if any(s["action"] in {"remote_preview","continuous_video"} for s in steps) and not preview_approved(db, project["id"]):
        raise ValueError("Enable remote live frames locally first")
    if any(setting(db, "device_lab_network:" + project["id"] + ":" + role, None) for role in ROLES) and any(step["action"] not in {"boot", "online"} for step in steps):
        raise ValueError("Restore networking on the original emulator before starting another test")
    for step in steps:
        if step["role"] not in pair:
            raise ValueError("A test step selected a device that is missing from this run")
        if not pair[step["role"]]["avd"] and step["action"] in EMULATOR_ONLY:
            raise ValueError("Emulator management and simulated GPS/network are emulator-only")
    artifact = data.get("artifact")
    request = {"pair": pair, "steps": steps}
    if physical is not None:
        request["physical_devices"] = physical
    if local_mirror:
        request["local_mirror"] = True
    if any(step["action"] not in NO_ARTIFACT for step in steps):
        if type(artifact) is not int or artifact < 1:
            raise ValueError("Select a previously verified signed APK artifact")
        row = db.execute("""SELECT a.id,a.sha256,j.sha FROM artifacts a JOIN jobs j ON j.id=a.job
            WHERE a.id=? AND a.project=? AND a.kind='apk' AND j.state='success' AND j.sha IS NOT NULL""",
            (artifact, project["id"])).fetchone()
        if row is None:
            raise ValueError("Verified APK not found for this project")
        request.update(artifact=artifact, artifact_sha256=row["sha256"], sha=row["sha"])
    elif artifact is not None:
        raise ValueError("No artifact is needed for emulator-only management")
    return request

def read_report(project, job):
    with database() as db:
        row = db.execute("SELECT id,sha,state,detail FROM jobs WHERE id=? AND project=? AND kind='device_lab'", (job, project)).fetchone()
        if row is None:
            raise ValueError("Device Lab job not found in this project")
        active = [adm_runtime.live(db,project,job,role) for role in ROLES] if (
            row["state"]=="running" and setting(db,"device_lab_enabled:"+project,False) is True) else []
        files = [dict(x) for x in db.execute("SELECT id,kind,path,sha256 FROM artifacts WHERE job=? AND project=? AND kind IN ('lab-report','lab-screen','lab-crash','lab-maestro','lab-logcat') ORDER BY id", (job, project))]
    result = {"job": dict(row), "report": None, "evidence": []}
    if any(active):
        result["report"] = dict(simulated=False,cleanup=[],steps=[
            dict(number=1,action="runtime_start",role=data["role"],status="running",result=data) for data in active if data])
    for file in files:
        path = pathlib.Path(file["path"])
        if not path.is_file() or not path.resolve().is_relative_to(ROOT / "artifacts" / str(job)) or digest_file(path) != file["sha256"]:
            continue
        if file["kind"] == "lab-report":
            result["report"] = json.loads(path.read_text())
        else:
            item = {"id": file["id"], "kind": file["kind"], "name": path.name, "sha256": file["sha256"]}
            if file["kind"] in ("lab-crash", "lab-maestro", "lab-logcat") and path.stat().st_size <= 65536:
                item["summary"] = json.loads(path.read_text())
            result["evidence"].append(item)
    return result

def preview_approved(db, project):
    return setting(db,"device_lab_enabled:"+project,False) is True and setting(db,"device_lab_live_frames:"+project,False) is True


def preview_consent(project, enabled, approved):
    if type(enabled) is not bool or approved is not True:
        raise ValueError("Approve remote live frame access locally")
    with database() as db:
        project_row(db,project)
        if enabled and setting(db,"device_lab_enabled:"+project,False) is not True:
            raise ValueError("Enable dedicated devices first")
        put_setting(db,"device_lab_live_frames:"+project,enabled)
    return {"enabled":enabled}


def live_frame_path(job):
    integer(job,1,2**53-1,"Job")
    return ROOT/"live-frames"/(str(job)+".json")


def read_live_frame(project, job):
    with database() as db:
        if not preview_approved(db,project):
            raise ValueError("Remote live frames are disabled")
        row=db.execute("SELECT state,request FROM jobs WHERE project=? AND id=? AND kind='device_lab'",(project,job)).fetchone()
        if not row or row["state"]!="running":
            raise ValueError("Live preview is not running")
        request=json.loads(row["request"])
        if len(request.get("steps",[]))!=1 or request["steps"][0].get("action")!="remote_preview":
            raise ValueError("Not a live preview job")
    path=live_frame_path(job)
    try:
        if path.resolve()!=path or path.stat().st_size>12*1024*1024:
            raise ValueError("Invalid live frame")
        with path.open("rb") as stream:
            data=json.loads(stream.read(12*1024*1024+1))
    except (OSError,json.JSONDecodeError):
        raise ValueError("No current frame; retry while the approved preview is running") from None
    if time.time()-data["captured_at"]>5 or data["project"]!=project or data["job"]!=job:
        raise ValueError("Live frame is stale")
    raw=base64.b64decode(data["png"],validate=True)
    screen_size(raw)
    return data


def read_screen(project, job, artifact):
    with database() as db:
        if setting(db, "device_lab_enabled:" + project, False) is not True:
            raise ValueError("Local device evidence sharing is disabled")
        row = db.execute("""SELECT a.path,a.sha256 FROM artifacts a JOIN jobs j ON j.id=a.job
            WHERE a.id=? AND a.project=? AND a.job=? AND a.kind='lab-screen' AND j.kind='device_lab'""",
            (artifact, project, job)).fetchone()
    if row is None:
        raise ValueError("Screenshot not found for this project and run")
    path = pathlib.Path(row["path"])
    if not path.is_file() or not path.resolve().is_relative_to(ROOT / "artifacts" / str(job)) or path.stat().st_size > 8_388_608 or digest_file(path) != row["sha256"]:
        raise ValueError("Screenshot missing, oversized or changed")
    return base64.b64encode(path.read_bytes()).decode("ascii")

def avd_matches(name, output):
    return output.strip().splitlines() == [name, "OK"]

def screen_size(png):
    if len(png) < 24 or png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
        raise ValueError("Device did not return a PNG screenshot")
    width, height = struct.unpack(">II", png[16:24])
    if not 0 < width <= 8192 or not 0 < height <= 8192:
        raise ValueError("Unsupported screenshot dimensions")
    return width, height

class ViewMissing(ValueError):
    """Exact view is absent in the authorized hierarchy."""


def matched_view(xml, selector, packages):
    root = ET.fromstring(xml)
    matches = []
    for node in root.iter("node"):
        if node.get("package") not in packages or not any(node.get(key) == selector for key in ("text", "resource-id", "content-desc")):
            continue
        bounds = BOUNDS.fullmatch(node.get("bounds", ""))
        if bounds:
            x, y, x2, y2 = map(int, bounds.groups())
            if 0 <= x < x2 <= 8192 and 0 <= y < y2 <= 8192:
                matches.append({"bounds": [x, y, x2, y2], "enabled": node.get("enabled") == "true", "clickable": node.get("clickable") == "true"})
    if not matches:
        raise ViewMissing("Exact view is missing")
    if len(matches) != 1:
        raise ValueError("Exact view is ambiguous")
    return matches[0]

def crash_summary(log, package):
    # Never return free-form exception messages, intents, IDs, coordinates or logcat
    # from other apps. Keep only exception types and Java stack-frame names.
    events = []
    active = False
    for line in log.splitlines():
        if "FATAL EXCEPTION:" in line:
            active = False
        process = re.search(r"Process: ([A-Za-z0-9_.:]+), PID: \d+", line)
        if process:
            active = process[1] == package or process[1].startswith(package + ":")
            if active:
                events.append({"exception": None, "frames": []})
        if active and events:
            exc = re.search(r"(?:^|[\s:])([A-Za-z0-9_.$]+(?:Exception|Error))(?=[:\s]|$)", line)
            if exc and not events[-1]["exception"]:
                events[-1]["exception"] = exc[1]
            frame = re.search(r"\bat ([A-Za-z0-9_.$<>]+)\(", line)
            if frame and len(events[-1]["frames"]) < 20:
                events[-1]["frames"].append(frame[1])
    return events[-20:]


def fixture_png(name):
    colors = [(255, 255, 255), (255, 210, 0), (20, 180, 220), (45, 180, 35),
              (200, 65, 200), (220, 50, 40), (30, 70, 210), (25, 25, 25)]
    size = 320
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data))
    rows = []
    for y in range(size):
        row = bytearray(b"\x00")
        for x in range(size):
            index = x // 40 if name == "color-bars" else 7 * ((x // 40 + y // 40) % 2)
            row.extend(colors[index])
        rows.append(row)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


def hierarchy_nodes(xml, packages):
    result = []
    for node in ET.fromstring(xml).iter("node"):
        package = node.get("package")
        bounds = BOUNDS.fullmatch(node.get("bounds", ""))
        if package not in packages or not bounds:
            continue
        resource = node.get("resource-id", "")
        cls = node.get("class", "")
        result.append({"class": cls if re.fullmatch(r"[A-Za-z0-9_.$]+", cls) else "",
                       "resource_id": resource if re.fullmatch(re.escape(package) + r":id/[A-Za-z0-9_]+", resource) else "",
                       "bounds": list(map(int, bounds.groups())),
                       "clickable": node.get("clickable") == "true", "enabled": node.get("enabled") == "true"})
        if len(result) == 200:
            break
    return result


def logcat_events(log, pid, limit):
    result = []
    pattern = re.compile(r"^(\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\s+" + re.escape(pid)
                         + r"\s+\d+\s+([VDIWEF])\s+([^:]{1,100}):\s*(.*)$")
    for line in log.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        timestamp, level, tag, body = match.groups()
        event = re.search(r"\b([A-Za-z][A-Za-z0-9_.$]*(?:Exception|Error))\b", body)
        result.append({"timestamp": timestamp, "level": level,
                       "tag": tag.strip() if re.fullmatch(r"[A-Za-z0-9_.-]{1,75}", tag.strip()) else "",
                       "exception": event[1] if event else None})
    return result[-limit:]


def network_status(output):
    values = []
    for name, unit in (("upload speed", "bits/s"), ("download speed", "bits/s"),
                       ("minimum latency", "ms"), ("maximum latency", "ms")):
        match = re.search(r"(?im)^\s*" + name + r":\s*(\d+(?:\.\d+)?)\s*" + unit, output)
        if not match:
            raise ValueError("Cannot verify the emulator network baseline for safe restoration")
        value = float(match[1])
        values.append(format(value / 1000 if unit == "bits/s" else value, "g"))
    return ":".join(values[:2]), ":".join(values[2:])



def restore_network(project, role, row, env):
    key = "device_lab_network:" + project + ":" + role
    with database() as db:
        saved = setting(db, key, None)
    if not saved:
        return False
    if saved["row"] != row or not row["avd"]:
        raise ValueError("Original emulator assignment is required for network recovery")
    base = [tool(env, "adb"), "-s", row["serial"]]

    def raw(args):
        result = subprocess.run(base + args, env=env, timeout=5, capture_output=True, text=True)
        if result.returncode:
            raise ValueError("Network restoration failed; retry Restore network on the assigned emulator")
        return result.stdout.strip()

    if not avd_matches(row["avd"], raw(["emu", "avd", "name"])):
        raise ValueError("Network restoration requires the original AVD")
    if "gsm" in saved:
        if raw(["emu","gsm","signal",*map(str,saved["gsm"])]) != "OK":
            raise ValueError("Emulator rejected GSM recovery")
        restored = False
        for _ in range(5):
            time.sleep(1)
            if diag.gsm(raw(["shell","dumpsys","telephony.registry"])) == saved["gsm"]:
                restored = True
                break
    elif "throttle" in saved:
        speed, delay = saved["throttle"]
        for field, value in (("speed", speed), ("delay", delay)):
            if raw(["emu", "network", field, value]) != "OK":
                raise ValueError("Emulator did not acknowledge network restoration")
        restored = network_status(raw(["emu", "network", "status"])) == (speed, delay)
    else:
        for transport in ("wifi", "data"):
            raw(["shell", "svc", transport, "enable" if saved[transport] == "1" else "disable"])
        restored = False
        for _ in range(5):
            if raw(["shell", "settings", "get", "global", "wifi_on"]) == saved["wifi"] and raw(
                ["shell", "settings", "get", "global", "mobile_data"]) == saved["data"]:
                restored = True
                break
            time.sleep(1)
    if not restored:
        raise ValueError("Network state restoration not confirmed")
    with database() as db:
        put_setting(db, key, None)
    return True


class LabRun:
    def __init__(self, runner, project, job, request, work, record, checkout=None):
        self.runner, self.project, self.job, self.request, self.work, self.record = runner, project, job, request, work, record
        self.checkout = checkout
        self.pair = request["pair"]
        self.adb = tool(runner.env, "adb")
        self.apk = None
        self.package = project["android"]["package"]
        self.verified = set()
        self.network = set()
        self.display_receipts = {}
        self.report = {"sha": request.get("sha"), "artifact_sha256": request.get("artifact_sha256"), "steps": [], "simulated": False, "cleanup": []}

    def text(self, argv, label, limit=1_048_576):
        return self.runner.text(self.work, argv, label, quiet=True, limit=limit)

    def device(self, role):
        row = self.pair[role]
        return [self.adb, "-s", row["serial"]]

    def require_device(self, role):
        row = self.pair[role]
        base = self.device(role)
        try:
            online = self.text(base + ["get-state"], "Check selected device") == "device"
        except Failed:
            online = False
        if not online:
            if row["avd"]:
                raise ValueError("Assigned emulator is offline or unauthorized")
            self.verified.discard(role)
            serial = row["serial"]
            # Recover only the selected assigned wireless endpoint. USB devices
            # must be reattached and unlocked by the local operator.
            host, separator, port = serial.rpartition(":")
            if separator and port.isdecimal():
                try:
                    wireless(self.runner.env, "connect", host.strip("[]"), int(port))
                    online = self.text(base + ["get-state"], "Recheck assigned wireless device") == "device"
                except (Failed, ValueError, OSError, subprocess.TimeoutExpired):
                    online = False
            if not online:
                raise ValueError("Assigned phone is offline or unauthorized. Reconnect it, approve USB or wireless debugging, then retry the failed scenario.")
        if row["avd"] and not avd_matches(row["avd"], self.text(base + ["emu", "avd", "name"], "Verify AVD identity")):
            raise ValueError("Assigned serial is not running the selected AVD")
        if self.text(base + ["shell", "getprop", "sys.boot_completed"], "Check Android boot") != "1":
            raise ValueError("Assigned Android device is not fully booted")
        return base

    def boot(self, role):
        row = self.pair[role]
        devices = parse_devices(self.text([self.adb, "devices"], "Detect devices"))
        occupied = next((d for d in devices if d["serial"] == row["serial"]), None)
        started = None
        if not occupied:
            available = self.text([tool(self.runner.env, "emulator"), "-list-avds"], "List available AVDs").splitlines()
            if row["avd"] not in available:
                raise ValueError("Configured AVD is missing")
            import adm_avd
            args = [tool(self.runner.env, "emulator"), "-avd", row["avd"], "-port", row["serial"].split("-")[1]]
            started = subprocess.Popen(args + adm_avd.camera_args(self.project["id"], role, row), env=self.runner.env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        deadline = time.monotonic() + 180
        try:
            while time.monotonic() < deadline:
                self.runner.check()
                if started and started.poll() is not None:
                    raise ValueError("Emulator exited during startup; check Android Studio and local resources")
                try:
                    base = self.require_device(role)
                    break
                except Failed:
                    pass
                except ValueError as error:
                    if "not running the selected" in str(error):
                        raise
                time.sleep(2)
            else:
                raise ValueError("Emulator boot timed out")
        except BaseException:
            if started and started.poll() is None:
                started.terminate()
            raise
        result = {"ready": True, "started": bool(started)}
        seed = self.saved_gps_seed(role)
        if seed is not None:
            self.inject_gps(base, seed)
            result["gps_seed_restored"] = True
        return result

    def saved_gps_seed(self, role, slot="a"):
        if slot not in ("a", "b"):
            raise ValueError("Select GPS slot a or b")
        row = self.pair[role]
        if not row["avd"]:
            return None
        with database() as db:
            project = self.project["id"]
            if setting(db, "device_lab_enabled:" + project, False) is not True or setting(db, "device_lab:" + project, None) != self.pair:
                return None
            key = ("device_lab_gps_seed:" if slot == "a" else "device_lab_gps_seed_b:") + project
            seed = setting(db, key, {}).get(role)
        if seed and seed["row"] == row:
            coordinates(seed)
            return seed
        return None

    def save_gps_seed(self, role, point, slot="a"):
        if slot not in ("a", "b"):
            raise ValueError("Select GPS slot a or b")
        if not self.pair[role]["avd"]:
            raise ValueError("GPS seeds are for dedicated emulators only")
        if point is not None:
            coordinates(point)
        project = self.project["id"]
        key = ("device_lab_gps_seed:" if slot == "a" else "device_lab_gps_seed_b:") + project
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if setting(db, "device_lab_enabled:" + project, False) is not True or setting(db, "device_lab:" + project, None) != self.pair:
                raise ValueError("Device Lab approval or assignments changed")
            seeds = setting(db, key, {})
            if point is None:
                seeds.pop(role, None)
                if slot == "a":
                    secondary_key = "device_lab_gps_seed_b:" + project
                    secondary = setting(db, secondary_key, {})
                    secondary.pop(role, None)
                    put_setting(db, secondary_key, secondary)
            else:
                seeds[role] = {"row": self.pair[role], "latitude": point["latitude"], "longitude": point["longitude"]}
            put_setting(db, key, seeds)

    def inject_gps(self, base, point):
        result = self.text(base + ["emu", "geo", "fix", str(point["longitude"]), str(point["latitude"])],
                           "Inject simulated emulator location")
        if result != "OK":
            raise ValueError("Emulator did not acknowledge simulated GPS")
        self.report["simulated"] = True

    def require_apk(self):
        if self.apk:
            return
        with database() as db:
            row = db.execute("""SELECT a.path,a.sha256,j.sha FROM artifacts a JOIN jobs j ON j.id=a.job
                WHERE a.id=? AND a.project=? AND a.kind='apk' AND j.state='success'""", (self.request["artifact"], self.project["id"])).fetchone()
        if row is None or row["sha"] != self.request["sha"] or row["sha256"] != self.request["artifact_sha256"]:
            raise ValueError("Approved APK receipt changed")
        path = pathlib.Path(row["path"])
        if not path.is_file() or path.resolve() != path or not path.is_relative_to(ROOT / "artifacts") or digest_file(path) != row["sha256"]:
            raise ValueError("APK is missing or its recorded checksum changed")
        info, _ = inspect(self.runner, self.work, path, self.project["android"])
        if info["version_code"] < self.project["android"]["version_floor"]:
            raise ValueError("APK version is below configured floor")
        self.apk = path

    def require_installed(self, role, base):
        self.require_apk()
        if role in self.verified:
            return
        paths = self.text(base + ["shell", "pm", "path", self.package], "Locate installed test package").splitlines()
        if len(paths) != 1 or not paths[0].startswith("package:") or not paths[0].endswith(".apk"):
            raise ValueError("Install the exact recorded standalone APK on this test device")
        dest = self.work / (role + "-installed.apk")
        try:
            self.runner.run(self.work, base + ["pull", paths[0][8:], str(dest)], "Verify installed APK bytes", quiet=True)
            if digest_file(dest) != self.request["artifact_sha256"]:
                raise ValueError("Installed APK differs from the pinned artifact")
        finally:
            dest.unlink(missing_ok=True)
        self.verified.add(role)

    def foreground(self, base):
        state = self.text(base + ["shell", "dumpsys", "activity", "activities"], "Verify foreground app")
        state = diag.primary_display(state, r"^Display #(\d+)\b")
        rows = [line for line in state.splitlines() if "topResumedActivity" in line or "mResumedActivity" in line]
        packages = {match for line in rows for match in re.findall(r"([A-Za-z0-9_.]+)/[A-Za-z0-9_.$]+", line)}
        if packages == {self.package}:
            return packages
        if len(packages) == 1 and packages <= SYSTEM_DIALOGS and re.search(r"\b" + re.escape(self.package) + r"/", state):
            return packages
        raise ValueError("Bring the configured app or its Android permission dialog to foreground; external sign-in is manual")

    def png(self, base):
        self.foreground(base)
        raw = self.runner.run(self.work, base + ["exec-out", "screencap", "-p"], "Capture test device screen", capture=True, quiet=True)
        screen_size(raw)
        return raw

    def hierarchy(self, base):
        packages = self.foreground(base)
        remote = "/sdcard/adm-" + uuid.uuid4().hex + ".xml"
        try:
            self.runner.run(self.work, base + ["shell", "uiautomator", "dump", remote], "Inspect exact accessibility view", quiet=True)
            raw = self.runner.run(self.work, base + ["exec-out", "cat", remote], "Read test view hierarchy", capture=True, quiet=True, limit=2_097_152)
            return raw, packages
        finally:
            # Don't persist hierarchy text or expose other views.
            try:
                subprocess.run(base + ["shell", "rm", "-f", remote], env=self.runner.env, timeout=5, capture_output=True)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def locate(self, base, selector):
        raw, packages = self.hierarchy(base)
        return matched_view(raw, selector, packages)

    def wait_for_view(self, base, selector, seconds, absent=False):
        deadline = time.monotonic() + seconds
        while True:
            self.runner.check()
            try:
                view = self.locate(base, selector)
                if not absent and view["enabled"]:
                    return {"present": True, "view": view}
            except ViewMissing:
                if absent:
                    return {"present": False}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ValueError("Timed out waiting for the expected view state")
            self.wait(min(0.5, remaining))

    def network_key(self, role):
        return "device_lab_network:" + self.project["id"] + ":" + role

    def offline(self, role, base):
        key = self.network_key(role)
        with database() as db:
            if setting(db, key, None) is not None:
                raise ValueError("Restore the previous network test first")
        wifi = self.text(base + ["shell", "settings", "get", "global", "wifi_on"], "Read original Wi-Fi state")
        data = self.text(base + ["shell", "settings", "get", "global", "mobile_data"], "Read original mobile-data state")
        if wifi not in ("0", "1") or data not in ("0", "1"):
            raise ValueError("Cannot safely restore this emulator network state")
        with database() as db:
            put_setting(db, key, {"row": self.pair[role], "wifi": wifi, "data": data})
        self.network.add(role)
        for transport in ("wifi", "data"):
            self.runner.run(self.work, base + ["shell", "svc", transport, "disable"], "Simulate offline test", quiet=True)
        self.report["simulated"] = True
        for _ in range(5):
            if self.text(base + ["shell", "settings", "get", "global", "wifi_on"], "Check Wi-Fi disabled") == "0" and self.text(base + ["shell", "settings", "get", "global", "mobile_data"], "Check mobile data disabled") == "0":
                return
            self.runner.check()
            time.sleep(1)
        raise ValueError("Offline test state not confirmed")

    def online(self, role):
        restore_network(self.project["id"], role, self.pair[role], self.runner.env)
        self.network.discard(role)

    def throttle(self, role, base, profile, custom=None):
        key = self.network_key(role)
        original = network_status(self.text(base + ["emu", "network", "status"], "Read original emulator network profile"))
        with database() as db:
            if setting(db, key, None) is not None:
                raise ValueError("Restore the previous network test first")
            put_setting(db, key, {"row": self.pair[role], "throttle": original})
        self.network.add(role)
        for field, value in zip(("speed", "delay"), custom or NETWORKS[profile]):
            if self.text(base + ["emu", "network", field, value], "Apply emulator network condition") != "OK":
                raise ValueError("Emulator did not acknowledge network condition")
        self.report["simulated"] = True
        actual = self.network_state(base)
        if custom and ((custom[0]!="full" and actual[0]!=custom[0]) or actual[1]!=custom[1]):
            raise ValueError("Custom network readback mismatch")
        return {"profile": profile, "applied_kbps_ms": actual}

    def network_state(self, base):
        return network_status(self.text(base + ["emu","network","status"], "Verify network"))

    def configure_display(self, role, step, shell):
        current = diag.display(shell)
        action = step["action"]
        if action == "display_insets":
            return diag.layout(shell)
        if action == "display_state":
            return {**current, "layout": diag.layout(shell)}
        key = "display:"+self.project["id"]+":"+role
        row = self.pair[role]
        with database() as db:
            saved = setting(db,key,None)
            if saved and saved["row"] != row:
                raise ValueError("Restore on the original assigned emulator")
            if not saved:
                if action == "display_reset":
                    return current
                saved = {"row":row,"state":current}
                put_setting(db,key,saved)
        if action == "display_layout" and "fixed_rotation" not in saved.get("layout", {}):
            if "layout" not in saved:
                saved["layout"] = diag.layout(shell)
            try:
                policy = diag.orientation_policy(shell)
            except Failed:
                policy = None  # Older images only support user-rotation.
            if policy is not None:
                saved["layout"].setdefault("ignore_request", policy)
            try:
                fixed = shell(["wm", "fixed-to-user-rotation"])
            except Failed:
                fixed = None
            if fixed in ("default", "enabled", "disabled", "enabled_if_no_auto_rotation"):
                saved["layout"]["fixed_rotation"] = fixed
            with database() as db:
                put_setting(db, key, saved)
        if action=="display_layout":
            desired = diag.layout(shell)
            desired["auto"] = "1" if step["orientation"]=="auto" else "0"
            if step["orientation"] != "auto":
                width, height = map(int, current["effective_size"].split("x"))
                angle = int(diag.ROTATION[step["orientation"]])
                desired["angle"] = str(angle ^ int(width > height))
            if "ignore_request" in saved["layout"]:
                desired["ignore_request"] = saved["layout"]["ignore_request"] if desired["auto"] == "1" else "true"
            if "fixed_rotation" in saved["layout"]:
                desired["fixed_rotation"] = saved["layout"]["fixed_rotation"] if desired["auto"] == "1" else "enabled"
            if step["cutout"]!="keep":
                desired["cutout"] = step["cutout"]
            self.report["simulated"] = True
            return diag.apply_layout(shell,desired)
        target = current.copy()
        if action == "display_reset":
            target = saved["state"]
        elif action == "font_scale":
            target["font"] = str(step["percent"]/100)
        else:
            spec = diag.PROFILES[step["profile"]] if action=="display_profile" else step
            target.update(size=f"{spec['width']}x{spec['height']}",density=str(spec["dpi"]))
        self.report["simulated"] = True
        try:
            actual = diag.apply_display(shell,current,target)
            if action=="display_reset" and "layout" in saved:
                actual["layout"] = diag.apply_layout(shell,saved["layout"])
        except (ValueError, Failed) as error:
            raise ValueError("Display change failed. Restore display on the original AVD") from error
        if action == "display_reset":
            with database() as db:
                put_setting(db,key,None)
        return {"before":current,"actual":actual,"profile":step.get("profile")}

    def watch(self, role, seconds):
        end = time.monotonic()+seconds
        events, seen = [], set()
        previous = None
        samples = changes = missing = 0
        while samples == 0 or time.monotonic() < end:
            base = self.require_device(role)
            pid = self.text(base+["shell","pidof",self.package,"||","true"],"Sample app PID")
            samples += 1
            if re.fullmatch(r"[1-9][0-9]{0,8}",pid):
                changes += int(previous is not None and previous != pid)
                previous = pid
                log = self.text(base+["logcat","-d","-b","main","-b","crash","-v","threadtime",
                                      "--pid="+pid,"-t","200","*:W"],"Sample warnings")
                if self.text(base+["shell","pidof",self.package,"||","true"],"Confirm sampled PID")==pid:
                    for event in diag.signals(log,pid):
                        key = (pid,*event.values())
                        if key not in seen:
                            seen.add(key)
                            events.append(event)
            else:
                missing += 1
            self.wait(min(2,max(0,end-time.monotonic())))
        # System processes record crashes and ANRs after the app PID has gone.
        system = self.text(base+["logcat","-d","-b","events","-v","threadtime","-t","500",
                                 "am_anr:I","am_crash:I","am_proc_died:I","*:S"],"Check package lifecycle")
        lifecycle = diag.lifecycle(system,self.package)
        return dict(samples=samples, missing=missing, process_changes=changes, lifecycle=lifecycle,
                    events=events[-100:], unique=len(events), includes_buffered=True)

    def gallery(self, base):
        files = self.text(base + ["shell", "ls", "-1", MEDIA_DIR], "List ADM gallery fixtures") if self.text(
            base + ["shell", "test", "-d", MEDIA_DIR, "&&", "echo", "exists", "||", "echo", "missing"],
            "Check ADM media folder") == "exists" else ""
        return sorted(name for name in files.splitlines() if MEDIA_NAME.fullmatch(name))

    def scan_media(self, base, name):
        self.runner.run(self.work, base + ["shell", "am", "broadcast", "-a", "android.intent.action.MEDIA_SCANNER_SCAN_FILE",
                                          "-d", "file://" + MEDIA_DIR + "/" + name], "Request Android media indexing", quiet=True)

    def remove_fixture(self, base, name):
        if name not in self.gallery(base):
            return {"removed": False}
        self.runner.run(self.work, base + ["shell", "rm", "-f", MEDIA_DIR + "/" + name], "Remove approved ADM fixture", quiet=True)
        self.scan_media(base, name)
        if name in self.gallery(base):
            raise ValueError("Synthetic gallery fixture was not removed")
        return {"removed": True}

    def add_fixture(self, base, fixture):
        path = self.work / ("adm-" + fixture + "-" + uuid.uuid4().hex[:12] + ".png")
        path.write_bytes(fixture_png(fixture))
        remote = MEDIA_DIR + "/" + path.name
        try:
            self.runner.run(self.work, base + ["shell", "mkdir", "-p", MEDIA_DIR], "Create ADM media folder", quiet=True)
            self.runner.run(self.work, base + ["push", str(path), remote], "Add synthetic fixture to emulator gallery", quiet=True)
            self.scan_media(base, path.name)
            if path.name not in self.gallery(base):
                raise ValueError("Synthetic gallery fixture was not confirmed on the emulator")
            self.record(path, "lab-media", {"fixture": fixture})
            return {"fixture": path.name, "index_requested": True}
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.runner.check()
            time.sleep(min(0.2, max(0, end - time.monotonic())))

    def step(self, step, number):
        action, role = step["action"], step["role"]
        if action == "wait":
            self.wait(step["seconds"])
            return {}
        if action == "gps_seed_clear":
            self.save_gps_seed(role, None)
            return {"cleared": True}
        if action == "boot":
            return self.boot(role)
        if action == "online":
            self.online(role)
            return {"restored": True}
        base = self.require_device(role)
        if action == "rotate":
            action = "display_layout"
            step = {**step, "action": action, "cutout": "keep"}
        def shell(args):
            return self.text(base+["shell",*args],"Emulator diagnostics",limit=131072)
        if action.startswith("display_") or action=="font_scale":
            receipt = self.configure_display(role,step,shell)
            expected = step.get("orientation", "auto").removeprefix("reverse_")
            for _ in range(12):
                raw = self.text(base+["shell","dumpsys","window","displays"],"Read Android display geometry",limit=2097152)
                raw = diag.primary_display(raw, r"^[ \t]*Display: mDisplayId=(\d+)\b")
                viewport = diag.viewport(raw)
                if expected == "auto" or viewport and viewport["orientation"] == expected:
                    break
                self.wait(0.25)
            else:
                raise ValueError("Android did not confirm the requested orientation. Check app rotation restrictions or restore display.")
            receipt["viewport"] = viewport
            receipt["cutout_insets_px"] = diag.insets(raw)
            self.display_receipts[role] = receipt
            return receipt
        if action=="network_state":
            return {"up_down_kbps_min_max_ms":self.network_state(base),
                    "packet_loss_control":"unsupported on stock AVD",
                    "jitter":"emulator delay range","signal":"GSM only with reversible RSSI and BER"}
        if action in {"stop", "restart"}:
            self.online(role)
            self.runner.run(self.work, base + ["emu", "kill"], "Stop assigned emulator", quiet=True)
            self.verified.discard(role)
            for _ in range(20):
                detected = parse_devices(self.text([self.adb, "devices"], "Confirm assigned emulator stopped"))
                if not any(row["serial"] == self.pair[role]["serial"] for row in detected):
                    return self.boot(role) if action == "restart" else {"stopped": True}
                self.wait(0.5)
            raise ValueError("Emulator did not release the assigned port")
        if action == "gallery_list":
            return {"fixtures": self.gallery(base)}
        if action == "gallery_add":
            return self.add_fixture(base, step["fixture"])
        if action == "gallery_remove":
            return self.remove_fixture(base, step["name"])
        if action == "install":
            self.require_apk()
            result = self.text(base + ["install", "--streaming", "-r", str(self.apk)], "Install verified APK")
            if "Success" not in result.splitlines():
                raise ValueError("Android did not confirm installation")
            self.verified.discard(role)
            self.require_installed(role, base)
            return {"verified": True, "streaming": True, "package": self.package, "apk_sha256": self.request["artifact_sha256"],
                    "device": self.pair[role]["serial"], "verified_at": time.time()}
        self.require_installed(role, base)
        if action == "inspect_installed":
            info, _ = inspect(self.runner, self.work, self.apk, self.project["android"])
            return {**info, "apk_sha256": self.request["artifact_sha256"], "device": self.pair[role]["serial"]}
        if action == "remote_preview":
            if not self.pair[role]["avd"]:
                raise ValueError("Remote preview requires a dedicated emulator")
            path=live_frame_path(self.job["id"])
            path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            temp=path.with_suffix(".tmp")
            deadline=time.monotonic()+step["seconds"]
            count=0
            try:
                while time.monotonic()<deadline:
                    self.runner.check()
                    with database() as db:
                        if not preview_approved(db,self.project["id"]) or setting(db,"device_lab:"+self.project["id"],None)!=self.pair:
                            raise ValueError("Local preview permission or device assignment changed")
                    self.require_device(role)
                    if self.foreground(base)!={self.package}:
                        raise ValueError("Live frames require the verified app itself in foreground")
                    raw=self.png(base)
                    if self.foreground(base)!={self.package}:
                        raise ValueError("Foreground changed during capture")
                    count+=1
                    payload={"project":self.project["id"],"job":self.job["id"],"role":role,"sequence":count,
                             "captured_at":time.time(),"png":base64.b64encode(raw).decode("ascii")}
                    fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
                    with os.fdopen(fd,"w") as stream:
                        json.dump(payload,stream)
                    os.replace(temp,path)
                    time.sleep(0.5)
            finally:
                path.unlink(missing_ok=True)
                temp.unlink(missing_ok=True)
            return {"frames":count,"recorded":False}
        if action == "local_mirror":
            if not self.request.get("local_mirror") or not self.pair[role]["avd"]:
                raise ValueError("Local continuous video is dedicated-emulator only")
            self.foreground(base)
            # Use a local, explicitly installed scrcpy viewer. No video file,
            # audio, clipboard, remote socket, or injected control.
            import shutil
            binary = shutil.which("scrcpy", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")
            if not binary:
                raise ValueError("Install scrcpy locally (brew install scrcpy), then retry")
            env = {**self.runner.env, "ADB": self.adb}
            self.runner.run(self.work, [binary, "--serial", self.pair[role]["serial"],
                "--no-audio", "--no-control", "--max-size=1280", "--max-fps=30",
                "--time-limit="+str(step["seconds"]), "--window-title=ADM dedicated "+role+" emulator"],
                "Open local-only continuous emulator video", env=env, quiet=True)
            return {"local_preview": True, "recorded": False}
        if action in {"launch", "relaunch"}:
            if action == "relaunch":
                self.runner.run(self.work, base + ["shell", "am", "force-stop", self.package],
                                "Stop only the verified test application; preserve its data", quiet=True)
            result = self.text(base + ["shell", "cmd", "package", "resolve-activity", "--brief", "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", self.package], "Resolve configured launcher")
            component = result.splitlines()[-1] if result else ""
            if not re.fullmatch(re.escape(self.package) + r"/[A-Za-z0-9_.]+", component):
                raise ValueError("Configured launcher not available")
            self.runner.run(self.work, base + ["shell", "am", "start", "-W", "-n", component], "Launch test app", quiet=True)
            return {"component": component}
        if action == "gps_seed_apply":
            if not self.pair[role]["avd"]:
                raise ValueError("Simulated GPS is for dedicated emulators only")
            seed = self.saved_gps_seed(role, step["slot"])
            if seed is None:
                raise ValueError("Save this GPS preset before applying it")
            self.inject_gps(base, seed)
            return {"simulated": True, "points": 1, "slot": step["slot"]}
        if action in {"gps", "gps_route", "gps_seed", "gps_seed_b"}:
            if not self.pair[role]["avd"]:
                raise ValueError("Simulated GPS is for dedicated emulators only")
            points = step["points"] if action == "gps_route" else [step]
            for point in points:
                self.inject_gps(base, point)
                self.wait(point.get("seconds", 0))
            if action == "gps_seed":
                self.save_gps_seed(role, step)
                return {"simulated": True, "points": 1, "seed_saved": True}
            if action == "gps_seed_b":
                self.save_gps_seed(role, step, "b")
                return {"simulated": True, "points": 1, "seed_saved": True, "slot": "b"}
            return {"simulated": True, "points": len(points)}
        if action=="runtime_start":
            return adm_runtime.android(self,role,base,number,self.report["steps"][-1])
        if action=="gsm_signal":
            def signal():
                return diag.gsm(self.text(base+["shell","dumpsys","telephony.registry"],"Verify GSM signal"))
            original = signal()
            key = self.network_key(role)
            with database() as db:
                if setting(db,key,None) is not None:
                    raise ValueError("Restore networking first")
                put_setting(db,key,{"row":self.pair[role],"gsm":original})
            self.network.add(role)
            desired=[step["asu"],original[1]]
            if self.text(base+["emu","gsm","signal",*map(str,desired)],"Set GSM signal")!="OK":
                raise ValueError("Emulator rejected GSM signal")
            self.report["simulated"]=True
            for _ in range(5):
                self.wait(1)
                if signal()==desired:
                    return {"asu":desired[0],"dbm":2*desired[0]-113}
            raise ValueError("GSM signal change unconfirmed")
        if action=="intermittent":
            cycles=[]
            for _ in range(step["cycles"]):
                self.offline(role,self.require_device(role))
                start=int(time.time()*1000)
                try:
                    self.wait(step["offline_seconds"])
                finally:
                    self.online(role)
                cycles.append({"offline_ms":start,"restored_ms":int(time.time()*1000)})
                self.wait(step["online_seconds"])
            return {"cycles":cycles}
        if action=="jitter":
            low,high = step["latency"]-step["variation"],step["latency"]+step["variation"]
            return self.throttle(role,base,"jitter",("full",f"{low}:{high}"))
        if action=="ping_test":
            return diag.ping_result(shell(["ping","-c","10","-i","0.5","-w","15","1.1.1.1","||","true"]))
        if action == "network_custom":
            return self.throttle(role,base,"custom",(f"{step['up']}:{step['down']}",f"{step['minimum']}:{step['maximum']}"))
        if action == "runtime_watch":
            sampled = self.watch(role,step["seconds"])
            sampled["package"] = self.package
            return sampled
        if action in ("speed_test","backend_test","upload_test"):
            mode = "upload" if action=="upload_test" else action=="speed_test"
            return diag.probe(shell,self.project["id"],mode,
                              lambda mode,url: diag.transfer(self,base,mode,url))
        if action == "network":
            return self.throttle(role, base, step["profile"])
        if action == "logcat":
            pid = self.text(base + ["shell", "pidof", self.package], "Locate verified app log process")
            if not re.fullmatch(r"[1-9][0-9]{0,8}", pid):
                raise ValueError("Launch the application before collecting logcat")
            limit = step["limit"]
            log = self.text(base + ["logcat", "-d", "-b", "main", "-v", "threadtime", "--pid=" + pid,
                                    "-t", str(limit), "*:" + step["level"]], "Collect scoped logcat events", limit=1_048_576)
            current = self.text(base + ["shell", "pidof", self.package], "Confirm app log process did not change")
            if current != pid:
                raise ValueError("App process changed during logcat capture")
            events = logcat_events(log, pid, limit)
            path = self.work / f"{number:03}-{role}-logcat.json"
            path.write_text(encode(events))
            self.record(path, "lab-logcat", {"count": len(events)})
            return {"events": len(events), "level": step["level"]}
        if action == "offline":
            self.offline(role, base)
            return {"simulated": True}
        if action == "permission":
            op = "grant" if step["granted"] else "revoke"
            permissions = PERMISSIONS[step["permission"]]
            if op == "revoke":
                permissions = permissions[::-1]
            for permission in permissions:
                self.runner.run(self.work, base + ["shell", "pm", op, self.package, permission], "Exercise Android runtime permission", quiet=True)
            return {"permission": step["permission"], "granted": step["granted"]}
        if action == "crashes":
            log = self.text(base + ["logcat", "-b", "crash", "-d", "-t", "600"], "Inspect recent app crashes", limit=2_097_152)
            events = crash_summary(log, self.package)
            path = self.work / f"{number:03}-{role}-crashes.json"
            path.write_text(encode(events))
            self.record(path, "lab-crash", {"count": len(events)})
            if events:
                raise ValueError("Recent app crash found; inspect local crash evidence (may predate this run)")
            return {"crashes": 0}
        if action == "maestro":
            if self.checkout is None or not self.project["android"]["maestro"]:
                raise ValueError("Configure a pinned project Maestro flow first")
            flow = contained(self.checkout, self.project["android"]["maestro"])
            if not flow.exists():
                raise ValueError("Configured Maestro flow is missing")
            report = self.work / f"{number:03}-{role}-maestro.xml"
            import shutil
            output = self.work / f"{number:03}-{role}-maestro-private"
            output.mkdir(mode=0o700)
            try:
                self.runner.run(self.checkout, [tool(self.runner.env, "maestro"), "--device", self.pair[role]["serial"], "test", "--format", "JUNIT", "--output", str(report), "--test-output-dir", str(output), str(flow)], "Run configured Maestro suite on assigned device", quiet=True)
                if not report.is_file():
                    raise ValueError("Maestro did not produce a report")
                cases = list(ET.parse(report).iter("testcase"))
                if not cases or any(c.find("failure") is not None or c.find("error") is not None for c in cases):
                    raise ValueError("Maestro report did not confirm successful tests")
                skipped = sum(c.find("skipped") is not None for c in cases)
                if skipped == len(cases):
                    raise ValueError("All Maestro cases were skipped")
                summary = self.work / f"{number:03}-{role}-maestro.json"
                summary.write_text(encode({"tests": len(cases), "skipped": skipped}))
                self.record(summary, "lab-maestro", {})
                return {"tests": len(cases), "skipped": skipped}
            finally:
                report.unlink(missing_ok=True)
                shutil.rmtree(output, ignore_errors=True)
        foreground = self.foreground(base)
        if action == "assert_app_foreground":
            if foreground != {self.package}:
                raise ValueError("Expected the application itself, not its permission dialog")
            return {"foreground": True}
        if action in {"wait_view", "wait_absent"}:
            return self.wait_for_view(base, step["selector"], step["seconds"], absent=action == "wait_absent")
        if action == "screenshot":
            raw = self.png(base)
            path = self.work / f"{number:03}-{role}.png"
            path.write_bytes(raw)
            width, height = screen_size(raw)
            self.record(path, "lab-screen", {"width": width, "height": height})
            receipt = {"width": width, "height": height}
            if role in self.display_receipts:
                receipt["last_display_readback"] = self.display_receipts[role]
            return receipt
        if action == "hierarchy":
            raw, packages = self.hierarchy(base)
            return {"nodes": hierarchy_nodes(raw, packages)}
        if action in {"find", "tap_view"}:
            view = self.locate(base, step["selector"])
            if not view["enabled"]:
                raise ValueError("Expected view is disabled")
            if action == "tap_view":
                x, y, x2, y2 = view["bounds"]
                w, h = screen_size(self.png(base))
                cx, cy = (x+x2)//2, (y+y2)//2
                if not (cx < w and cy < h):
                    raise ValueError("View is outside the visible screen")
                self.runner.run(self.work, base + ["shell", "input", "tap", str(cx), str(cy)], "Tap exact view", quiet=True)
            return view
        if action in {"tap", "tap_verified", "swipe"}:
            raw = self.png(base)
            if action == "tap_verified" and hashlib.sha256(raw).hexdigest() != step["screen_sha256"]:
                raise ValueError("Captured screen changed; refresh before interacting")
            width, height = screen_size(raw)
            points = [(step["x"], step["y"])]
            if action == "swipe":
                points.append((step["x2"], step["y2"]))
            if any(not 0 <= x < width or not 0 <= y < height for x, y in points):
                raise ValueError("Input coordinates are outside the screen")
            args = [str(value) for point in points for value in point]
            if action == "swipe":
                args.append(str(step["duration_ms"]))
            self.runner.run(self.work, base + ["shell", "input", "tap" if action == "tap_verified" else action, *args], "Send scoped touch input", quiet=True)
            return {}
        if action == "text":
            # ADB invokes a remote shell: only the prevalidated safe alphabet and
            # encoded spaces are permitted. Never accept arbitrary shell arguments.
            self.runner.run(self.work, base + ["shell", "input", "text", step["text"].replace(" ", "%s")], "Enter synthetic test text", quiet=True)
            return {}
        if action in {"back", "key"}:
            key = step.get("key", "back")
            self.runner.run(self.work, base + ["shell", "input", "keyevent", KEYS[key]], "Send scoped Android key", quiet=True)
            return {"key": key}
        raise ValueError("Unsupported action")

    def run(self):
        try:
            for number, step in enumerate(self.request["steps"], 1):
                self.runner.check()
                item = {"started_ms":int(time.time()*1000), "number": number, "role": step["role"], "action": step["action"], "status": "running"}
                self.report["steps"].append(item)
                try:
                    item.update(status="passed", result=self.step(step, number))
                except Cancelled:
                    item["status"]="cancelled"
                    raise
                except Exception as error:
                    item.update(status="failed", error=self.runner.redact(str(error))[:240] if isinstance(error, (Failed, ValueError)) else type(error).__name__)
                    raise
                finally:
                    item["ended_ms"] = int(time.time()*1000)
        finally:
            failed = False
            for role in list(self.network):
                try:
                    self.online(role)
                    self.report["cleanup"].append({"role": role, "network_restored": True})
                except Exception:
                    failed = True
                    self.report["cleanup"].append({"role": role, "network_restored": False})
            path = self.work / "lab-report.json"
            path.write_text(encode(self.report))
            self.record(path, "lab-report", {})
            if failed:
                raise ValueError("Network restoration pending; use Restore network on the original AVD")
        return f"Device Lab completed {len(self.report['steps'])} steps; inspect recorded evidence"

def run_lab(runner, project, job, request, work, record, checkout=None):
    validate_steps(request["steps"], local_mirror=request.get("local_mirror", False))
    physical = request.get("physical_devices")
    if physical is None:
        validate_pair(request["pair"])
    with database() as db:
        now = project_row(db, project["id"])
        match = (setting(db, "device_lab:" + project["id"], None) == request["pair"] if physical is None
                 else set(physical) <= set(setting(db, "physical_devices:" + project["id"], [])))
        if setting(db, "device_lab_enabled:" + project["id"], False) is not True or not match or now["android"] != project["android"]:
            raise ValueError("Device Lab approval, assignments or package configuration changed")
    if request.get("artifact") and not PACKAGE.fullmatch(project["android"]["package"]):
        raise ValueError("Configure the verified Android package first")
    lab=LabRun(runner, project, job, request, work, record, checkout)
    if all(s["action"]=="continuous_video" for s in request["steps"]):
        import adm_video
        return adm_video.run(lab)
    return lab.run()


def save_physical(project, serials, env):
    if (not isinstance(serials, list) or len(serials) > 12
            or any(not isinstance(s, str) or not DEVICE.fullmatch(s) or s.startswith("emulator-") for s in serials)
            or len(serials) != len(set(serials))):
        raise ValueError("Select up to twelve detected physical devices")
    detected = {d["serial"] for d in parse_devices(probe(env, "adb", "devices", "-l"))
                if d["state"] == "device" and not d["virtual"]}
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        existing = setting(db, "physical_devices:" + project, [])
        if not set(serials) <= (detected | set(existing)):
            raise ValueError("Connect and authorize each newly assigned physical device")
        if db.execute("SELECT 1 FROM jobs WHERE project=? AND kind IN ('baseline','device_lab') AND state IN ('queued','running')", (project,)).fetchone():
            raise ValueError("Finish active device jobs before changing their assignments")
        for row in db.execute("SELECT key,value FROM settings WHERE key LIKE 'device_lab:%' OR key LIKE 'physical_devices:%'"):
            if row["key"].split(":", 1)[1] == project:
                continue
            entries = json.loads(row["value"])
            used = entries if isinstance(entries, list) else [item["serial"] for item in entries.values()]
            if set(used) & set(serials):
                raise ValueError("A test device already belongs to another project")
        put_setting(db, "physical_devices:" + project, serials)
    return serials


def wireless(env, action, host, port, code=None):
    if action not in ("pair", "connect", "disconnect") or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Choose a Wireless debugging action and a valid port")
    try:
        addr = ipaddress.ip_address(host)
    except (TypeError, ValueError):
        raise ValueError("Enter the IP address shown on the test device") from None
    if not (addr.is_private or addr.is_link_local) or addr.is_loopback or addr.is_unspecified or addr.is_multicast:
        raise ValueError("Use the test device's private wireless IP address")
    endpoint = f"[{addr}]:{port}" if addr.version == 6 else f"{addr}:{port}"
    if action == "pair" and (not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code)):
        raise ValueError("Enter the six-digit pairing code shown on the test device")
    result = subprocess.run([tool(env, "adb"), action, endpoint], input=(code + "\n") if action == "pair" else "",
                            env=env, capture_output=True, text=True, timeout=15)
    expected = {"pair": "Successfully paired", "connect": "connected to", "disconnect": "disconnected"}[action]
    if result.returncode or not any(expected in line and not line.startswith(("failed", "error")) for line in result.stdout.splitlines()):
        raise ValueError("ADB could not confirm the wireless debugging action. Check the address, port and device state.")
    return {"action": action, "endpoint": endpoint}


def history(project,role,limit):
    integer(limit,1,30,"History length")
    if role not in ROLES:
        raise ValueError("Choose an assigned role")
    with database() as db:
        if setting(db,"device_lab_enabled:"+project,False) is not True:
            raise ValueError("Enable local evidence sharing first")
        jobs = db.execute("""SELECT id,queued FROM jobs WHERE project=? AND kind='device_lab'
            AND state IN ('success','cancelled','failed') AND EXISTS (
              SELECT 1 FROM json_each(jobs.request,'$.steps') s
              WHERE json_extract(s.value,'$.role')=? AND json_extract(s.value,'$.action')
              IN ('speed_test','backend_test','ping_test','upload_test'))
            ORDER BY id DESC LIMIT ?""",(project,role,limit)).fetchall()
    runs=[]
    for job in jobs:
        report=read_report(project,job["id"])["report"] or {}
        rows=[s for s in report.get("steps",[]) if s["role"]==role and s["action"] in
              ("speed_test","backend_test","ping_test","upload_test","network","network_custom",
               "online","offline","jitter","gsm_signal")]
        if rows:
            runs.append(dict(job=job["id"],queued=job["queued"],steps=rows))
    return dict(role=role,runs=runs)
