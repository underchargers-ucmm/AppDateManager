#!/usr/bin/env python3
"""What the owner runs in his own Terminal before an ADM update: a backup, and the worker tests beside a real emulator.

Usage: ~/.adm-mcp/bin/python scripts/before-install.py            back up, then test
       ~/.adm-mcp/bin/python scripts/before-install.py backup     back up only
       ~/.adm-mcp/bin/python scripts/before-install.py compare    after the update: compare ADM's records with the newest backup
Installs nothing. ADM's approved terminal cannot do this: it has no access to ADM's data, and macOS does not nest its isolation.
"""
import hashlib
import json
import os
import pathlib
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
HOME = pathlib.Path.home()
DATA = HOME / "Library/Application Support/com.underchargers.appdatemanager"
APP = pathlib.Path("/Applications/AppDateManager.app")
SDK = HOME / "Library/Android/sdk"
AVD = HOME / ".android/avd"
PYTHON = HOME / ".adm-mcp"  # The only one that has what ADM's tests need.
results = []


def check(name, passed, /, **facts):
    results.append({"check": name, "passed": bool(passed), **facts})
    print("PASS" if passed else "FAIL", name, facts or "", flush=True)
    return passed


def run(*argv, **extra):
    return subprocess.run([str(a) for a in argv], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", **extra)


def version(app):
    return plistlib.loads((app / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]


def records(path):
    """Fingerprints of what must survive an update. No values, so the result can be shown to anyone."""
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)
    rows = lambda query: sorted(map(repr, db.execute(query).fetchall()))
    prints = lambda query: {"count": len(rows(query)), "sha256": hashlib.sha256("\n".join(rows(query)).encode()).hexdigest()[:16]}
    found = {"projects": prints("SELECT id,config FROM projects"),
             "permissions": prints("SELECT key,value FROM settings WHERE key LIKE 'mcp_permissions:%' OR key LIKE 'development_%' OR key='owner_host_access'"),
             "device assignments": prints("SELECT key,value FROM settings WHERE key LIKE 'devices:%' OR key LIKE 'physical_devices:%' OR key LIKE 'device_lab_enabled:%'"),
             "settings": [row[0] for row in db.execute("SELECT key FROM settings ORDER BY key")]}  # Names only. Some values change every minute.
    for table in ("credentials", "key_entries", "key_assignments"):
        found[table] = prints(f"SELECT * FROM {table}")
    db.close()
    return found


def backup():
    place = HOME / f"ADM-backup-{version(APP)}-{time.strftime('%Y%m%d-%H%M%S')}"
    place.mkdir(mode=0o700)
    copied = run("/usr/bin/ditto", APP, place / APP.name)
    signed = run("/usr/bin/codesign", "--verify", "--deep", "--strict", place / APP.name)
    check("the installed app is backed up and its signature is valid", not copied.returncode and not signed.returncode, version=version(place / APP.name))
    source = sqlite3.connect((DATA / "jobs.sqlite").as_uri() + "?mode=ro", uri=True, timeout=30)
    target = sqlite3.connect(place / "jobs.sqlite")
    source.backup(target)
    sound = target.execute("PRAGMA integrity_check").fetchone()[0]
    target.close(), source.close()
    os.chmod(place / "jobs.sqlite", 0o600)
    check("the database with all projects and settings is backed up and sound", sound == "ok", mib=round((place / "jobs.sqlite").stat().st_size / 1024 ** 2, 1))
    kept = []
    for path in (*DATA.glob("host-audit*.jsonl"), *(HOME / "Library/LaunchAgents").glob("*adm*.plist"), HOME / ".config/tunnel-client",
                 pathlib.Path("/opt/homebrew/etc/tunnel-client.yaml"), HOME / "Library/Application Support/Claude/claude_desktop_config.json"):
        if path.exists():
            (shutil.copytree if path.is_dir() else shutil.copy2)(path, place / path.name)
            kept.append(path.name)
    (place / "records.json").write_text(json.dumps(records(place / "jobs.sqlite"), indent=1))
    check("connection settings and the activity record are backed up", kept, files=len(kept))
    return place


def disks(folder):
    """Everything in an emulator that holds its data. Logs, locks and caches change at every start."""
    found = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file() and re.search(r"\.(img|qcow2|bin|pb)$|config\.ini$|encryptionkey", path.name) and "cache" not in path.name:
            with path.open("rb") as stream:
                found[str(path.relative_to(folder))] = hashlib.file_digest(stream, "sha256").hexdigest()
    return found


def tests():
    with tempfile.TemporaryDirectory(prefix="adm-before-") as folder:
        done = run(sys.executable, "-W", "ignore", "-m", "unittest", "discover", "-s", "worker/tests", cwd=ROOT,
                   env={**os.environ, "PYTHONPATH": str(ROOT / "worker"), "ADM_DATA_DIR": folder, "ADM_NATIVE_TERMINAL": "off", "PYTHONDONTWRITEBYTECODE": "1"})
    text = done.stdout + done.stderr
    (ROOT / "validation").mkdir(exist_ok=True)
    (ROOT / "validation/worker-tests.log").write_text(text)
    last = [line for line in text.strip().splitlines() if line.startswith(("Ran ", "OK", "FAILED"))]
    return done.returncode == 0, " ".join(last), re.findall(r"(?m)^(?:FAIL|ERROR): (\S+)", text)


def beside_an_emulator():
    adb = SDK / "platform-tools/adb"
    connected = lambda: re.findall(r"(?m)^(emulator-\d+)\s+device$", run(adb, "devices").stdout)
    process = name = clone = before = None
    if not (serials := connected()):
        name = min((p.stem for p in AVD.glob("*.ini") if (AVD / f"{p.stem}.avd").is_dir()), key=lambda n: sum(f.stat().st_size for f in (AVD / f"{n}.avd").rglob("*") if f.is_file()))
        folder, clone = AVD / f"{name}.avd", AVD / f".adm-safety-{name}"
        if run("/usr/bin/pgrep", "-f", f"qemu-system.* {name} ").stdout:
            return check("an existing emulator starts", False, reason=f"{name} is busy")
        print(f"Reading the data of {name}. This takes a minute.", flush=True)
        before = disks(folder)
        if clone.exists():  # An earlier run was interrupted. An identical copy protects nothing.
            if disks(clone) != before:
                return check("an existing emulator starts", False, reason=f"{clone} from an earlier run differs from {name}. Nothing was changed.")
            shutil.rmtree(clone)
        copied = run("/bin/cp", "-Rc", folder, clone)  # An APFS clone takes no space, and is a way back if anything goes wrong.
        if copied.returncode:
            shutil.rmtree(clone, ignore_errors=True)
            return check("an existing emulator starts", False, reason="its safety copy could not be made")
        port = next(p for p in range(5580, 5552, -2) if not run("/usr/sbin/lsof", "-nP", f"-iTCP:{p}", "-sTCP:LISTEN").stdout)
        process = subprocess.Popen([str(SDK / "emulator/emulator"), "-avd", name, "-port", str(port), "-read-only", "-no-snapshot", "-no-boot-anim", "-no-audio", "-no-window"],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        serials = [f"emulator-{port}"]
    try:
        deadline = time.monotonic() + 300
        while run(adb, "-s", serials[0], "shell", "getprop", "sys.boot_completed").stdout.strip() != "1" and time.monotonic() < deadline:
            time.sleep(2)
        real = run(adb, "-s", serials[0], "emu", "avd", "name").stdout.splitlines()[:1]
        if check("an existing emulator runs", serials[0] in connected() and real, name=real, started_read_only=bool(process)):
            passed, summary, failed = tests()
            check("the worker tests pass beside it", passed and serials[0] in connected(), result=summary, failed=failed)
    finally:
        if process:  # One that was already running stays on.
            run(adb, "-s", serials[0], "emu", "kill")
            try:
                process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=30)
            same = disks(AVD / f"{name}.avd") == before
            check(f"{name} is shut down and its data did not change", same and serials[0] not in connected(), files=len(before),
                  **({} if same else {"untouched_copy": str(clone)}))
            if same:
                shutil.rmtree(clone)


def compare():
    place = max(HOME.glob("ADM-backup-*/records.json"), key=lambda p: p.stat().st_mtime)
    before, after = json.loads(place.read_text()), records(DATA / "jobs.sqlite")
    lost = sorted(set(before.pop("settings")) - set(after.pop("settings")) - {"self_update_pending"})
    check("no setting was lost", not lost, lost=lost[:10])
    for name, was in before.items():
        check(f"{name} are the same as before the update", after[name] == was, before=was["count"], after=after[name]["count"])
    check("the new app is installed and its signature is valid", not run("/usr/bin/codesign", "--verify", "--deep", "--strict", APP).returncode, version=version(APP))


def main():
    if sys.platform != "darwin":
        raise SystemExit("Run this on the Mac.")
    if pathlib.Path(sys.prefix).resolve() != PYTHON.resolve():
        raise SystemExit(f"Use ADM's own Python: ~/.adm-mcp/bin/python {sys.argv[0]}")
    os.umask(0o077)
    after = sys.argv[1:] == ["compare"]
    if after:
        compare()
    else:
        place = backup()
        if sys.argv[1:] != ["backup"]:
            beside_an_emulator()
    commit = run("git", "-C", ROOT, "rev-parse", "HEAD").stdout.strip()
    (ROOT / "validation").mkdir(exist_ok=True)
    (ROOT / f"validation/{'after' if after else 'before'}-install.json").write_text(json.dumps({"commit": commit, "at": time.time(), "checks": results}, indent=1))
    print("RESULT", sum(r["passed"] for r in results), "of", len(results), "passed")
    if not after:
        print(f"Backup: {place}\nIt holds your connection settings, so keep it private.")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
