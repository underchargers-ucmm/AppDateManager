"""Android preflight and local two-device profile mapping, without device mutations."""
import json
import pathlib
import re
import subprocess

from adm_android import tool
from adm_store import database, project_row, setting, put_setting

ROLES = ("client", "tasker")
AVD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
SERIAL = re.compile(r"emulator-[0-9]{4,5}")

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
        if len(fields) >= 2 and re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", fields[0]) and fields[1] in {"device", "offline", "unauthorized", "recovery", "bootloader", "sideload"}:
            rows.append({"serial": fields[0], "state": fields[1], "virtual": bool(SERIAL.fullmatch(fields[0]))})
    return rows

def validate_pair(pair):
    if not isinstance(pair, dict) or set(pair) != set(ROLES):
        raise ValueError("Provide exactly two test profiles")
    for role in ROLES:
        row = pair[role]
        if not isinstance(row, dict) or set(row) != {"avd", "serial"}:
            raise ValueError("Only AVD and serial are accepted; never enter credentials")
        if not isinstance(row["avd"], str) or not AVD.fullmatch(row["avd"]) or not isinstance(row["serial"], str) or not SERIAL.fullmatch(row["serial"]):
            raise ValueError("Select a valid AVD and emulator serial")
        port = int(row["serial"].split("-")[1])
        if port % 2 or not 5554 <= port <= 5682:
            raise ValueError("Choose an even emulator port from 5554 to 5682")
    if any(pair["client"][key] == pair["tasker"][key] for key in ("avd", "serial")):
        raise ValueError("Client and Tasker must have distinct AVDs and serials")
    return pair

def save_pair(project, pair, env):
    pair = validate_pair(pair)
    available = (probe(env, "emulator", "-list-avds") or "").splitlines()
    if any(row["avd"] not in available for row in pair.values()):
        raise ValueError("Create both Google Play AVDs locally first")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        if setting(db, "self_update_pending", None) or db.execute("SELECT 1 FROM jobs WHERE state IN ('running','publishing')").fetchone():
            raise ValueError("Wait for active jobs or ADM update to finish")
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
    with database() as db:
        p = project_row(db, project)
        pair = setting(db, "device_lab:" + project, None)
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
    return {"pair": pair, "devices": parse_devices(probe(env, "adb", "devices")),
            "avds": [x.strip() for x in (probe(env, "emulator", "-list-avds") or "").splitlines() if AVD.fullmatch(x.strip())],
            "verification": verification_rows(p["android"], head, bool(validated), receipt, tools)}
