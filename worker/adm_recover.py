"""Standalone recovery for interrupted ADM self-updates. Standard library only.

The supervisor copies this file into the ADM state directory and loads a watchdog LaunchAgent before it touches
/Applications. If the supervisor dies, the Mac restarts or the swap is interrupted, the watchdog (or ADM itself)
runs this script, which restores the previous bundle and, when the schema changed, the pre-update database."""
import contextlib
import fcntl
import json
import os
import pathlib
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import time

ROOT = pathlib.Path(os.environ.get("ADM_DATA_DIR", pathlib.Path.home() / "Library/Application Support/com.underchargers.appdatemanager")).expanduser().resolve()
WATCHDOG = "com.underchargers.appdatemanager.recovery"
DONE = ("committed", "recovered")
# Phases after which the installed bundle may already be the new one.
SWAPPED = ("restricting", "swapping", "swapped", "started")


def folder():
    path = ROOT / "self-maintain"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def journal():
    with contextlib.suppress(FileNotFoundError, ValueError):
        return json.loads((folder() / "journal.json").read_text())
    return None


def write_journal(entry):
    staged = folder() / "journal.json.tmp"
    with staged.open("w") as stream:
        json.dump(entry, stream, indent=1)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(staged, folder() / "journal.json")
    fd = os.open(folder(), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def version(app):
    with contextlib.suppress(OSError, ValueError, plistlib.InvalidFileException):
        with (pathlib.Path(app) / "Contents/Info.plist").open("rb") as stream:
            return plistlib.load(stream).get("CFBundleShortVersionString")
    return None


def valid(app, expected):
    return version(app) == expected and (pathlib.Path(app) / "Contents/Resources/worker/adm_worker.py").is_file()


def copy(source, target):
    staged = target.with_name(target.name + ".adm-restore")
    shutil.rmtree(staged, ignore_errors=True)
    if sys.platform == "darwin":
        subprocess.run(["/usr/bin/ditto", str(source), str(staged)], check=True, capture_output=True)
    else:
        shutil.copytree(source, staged, symlinks=True)
    os.rename(staged, target)


def restore_bundle(entry):
    app, previous = pathlib.Path(entry["app"]), entry["previous"]
    if previous is None or valid(app, previous):
        return
    candidates = [pathlib.Path(p) for p in (entry.get("old"), entry.get("staged")) if p]
    candidates.append(pathlib.Path(entry["backup"]))
    source = next((c for c in candidates if valid(c, previous)), None)
    if source is None:
        raise RuntimeError("No retained copy of ADM " + previous + " is available")
    failed = app.with_name(".AppDateManager.app.adm-failed")
    shutil.rmtree(failed, ignore_errors=True)
    if app.exists():
        os.rename(app, failed)
    if source == pathlib.Path(entry["backup"]):
        copy(source, app)
    else:
        os.rename(source, app)
    shutil.rmtree(failed, ignore_errors=True)


def restore_database(entry):
    """Older workers refuse newer schemas; put the verified pre-update snapshot back and keep the newer file."""
    path = ROOT / "jobs.sqlite"
    backup = entry.get("db_backup")
    with contextlib.closing(sqlite3.connect(path, timeout=15)) as db:
        current = db.execute("PRAGMA user_version").fetchone()[0]
    if current == entry["schema_before"] or not backup:
        return False
    source = ROOT / "database-backups" / backup
    if not source.is_file():
        raise RuntimeError("The pre-update database backup is missing")
    stamp = int(time.time())
    for suffix in ("", "-wal", "-shm"):
        candidate = path.with_name(path.name + suffix)
        if candidate.exists():
            os.rename(candidate, path.with_name(f"jobs.sqlite.rolled-back-{stamp}{suffix}"))
    shutil.copy2(source, path.with_suffix(".sqlite.restore"))
    os.rename(path.with_suffix(".sqlite.restore"), path)
    return True


def release_queue():
    with contextlib.closing(sqlite3.connect(ROOT / "jobs.sqlite", timeout=15)) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM settings WHERE key='self_update_pending'").fetchone()
        pending = json.loads(row[0]) if row else None
        if pending and pending.get("source") == "self_maintenance":
            db.execute("DELETE FROM settings WHERE key='self_update_pending'")
            db.execute("INSERT INTO settings VALUES('paused',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (json.dumps(pending.get("was_paused", False)),))
        db.commit()


def worker_python(entry):
    return entry.get("python") or sys.executable


def bundle_call(entry, action, data=None):
    script = pathlib.Path(entry["app"]) / "Contents/Resources/worker/adm_worker.py"
    result = subprocess.run([worker_python(entry), str(script), "call"], text=True, capture_output=True, timeout=120,
                            input=json.dumps({"action": action, "data": data or {}}),
                            env={**os.environ, "ADM_DATA_DIR": str(ROOT)})
    response = json.loads(result.stdout or '{"error":"no response"}')
    if "error" in response:
        raise RuntimeError(f"{action}: {response['error']}")
    return response["ok"]


def restart_services(entry):
    if entry.get("login_agent") and sys.platform == "darwin":
        bundle_call(entry, "launch_agent", {"enabled": True})
    bundle_call(entry, "wake")
    if sys.platform != "darwin":
        return
    uid = os.getuid()
    for label in entry.get("tunnel_agents", []):
        subprocess.run(["/bin/launchctl", "kickstart", "-k", f"gui/{uid}/{label}"], capture_output=True, timeout=20)
    if entry.get("tunnel"):
        prefix = {"homebrew-arm": "/opt/homebrew", "homebrew-intel": "/usr/local"}.get(entry["tunnel"])
        if prefix:
            subprocess.run([prefix + "/bin/brew", "services", "restart", "openai/tools/tunnel-client"],
                           capture_output=True, timeout=60)
    subprocess.run(["/usr/bin/open", "-g", entry["app"]], capture_output=True, timeout=30)


def wait_for_worker(expected, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with contextlib.suppress(sqlite3.Error, ValueError, TypeError):
            with contextlib.closing(sqlite3.connect(ROOT / "jobs.sqlite", timeout=5)) as db:
                row = db.execute("SELECT value FROM settings WHERE key='worker'").fetchone()
                if row and json.loads(row[0]).get("bundle_version") == expected and lock_held(ROOT / "worker.lock"):
                    return True
        time.sleep(.3)
    return False


def lock_held(path):
    try:
        with path.open("r") as lock:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        return False
    return False


def remove_watchdog():
    plist = pathlib.Path.home() / "Library/LaunchAgents" / (WATCHDOG + ".plist")
    if sys.platform == "darwin":
        subprocess.run(["/bin/launchctl", "bootout", f"gui/{os.getuid()}/{WATCHDOG}"], capture_output=True, timeout=20)
    plist.unlink(missing_ok=True)


def needed(entry):
    return bool(entry) and entry.get("state") not in DONE


def recover(reason="requested", held=False):
    """Idempotent. held=True when the caller (the supervisor) already owns the run lock."""
    entry = journal()
    if not needed(entry):
        return entry
    if held:
        return _recover(entry, reason)
    # A live supervisor owns the run lock; never race it.
    with (folder() / "run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return entry
        entry = journal()
        if not needed(entry):
            return entry
        return _recover(entry, reason)


def _recover(entry, reason):
    entry.setdefault("recovery", []).append({"at": time.time(), "reason": reason, "from_phase": entry["phase"]})
    write_journal(entry)
    try:
        # Stop whichever worker is running before touching the bundle or database.
        with contextlib.suppress(Exception):
            bundle_call(entry, "worker_stop")
        if entry["phase"] in SWAPPED:
            restore_bundle(entry)
        database_restored = restore_database(entry) if entry["phase"] in SWAPPED else False
        release_queue()
        restart_services(entry)
        healthy = wait_for_worker(entry["previous"]) if entry.get("previous") else True
        entry.update(state="recovered", recovered=time.time(), database_restored=database_restored,
                     worker_healthy=healthy, installed=version(entry["app"]))
    except Exception as error:  # noqa: BLE001 - keep the journal open so the watchdog retries
        entry.update(state="recovery_failed", recovery_error=str(error))
        write_journal(entry)
        return entry
    write_journal(entry)
    remove_watchdog()
    status = folder() / "status.json"
    with contextlib.suppress(FileNotFoundError, ValueError):
        current = json.loads(status.read_text())
        current.update(state="rolled_back" if entry["phase"] in SWAPPED else "failed", recovered=True,
                       finished=time.time())
        status.write_text(json.dumps(current, indent=1))
    return entry


if __name__ == "__main__":
    os.umask(0o077)
    recover(sys.argv[1] if len(sys.argv) > 1 else "watchdog")
