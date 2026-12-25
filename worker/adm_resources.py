"""Disk, memory and CPU facts for the local queue. Reads only; cleanup keeps its own reviewed flow."""
import contextlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time

from adm_adapters import ANDROID
from adm_store import ROOT, database, integer, project_row, put_setting, setting

GIB = 1024 ** 3
HEAVY = ("build", "auto")
KEEP = 10
WAITING = "Waiting for "
HOME = pathlib.Path.home()


def minimum(project):
    return project.get("min_free_gib", 4 if project["adapter"] in ANDROID else 1)


def large_command():
    """Is a command that declared a large build running outside the queue?"""
    import adm_host
    return any(job.get("needs_gib") and job["state"] == "running" for job in adm_host.jobs(100))


def reserve(db, needs):
    """Refuse a declared large command while another large build runs, or when its space is not there.
    The caller holds the write lock that claim() also takes, so the two cannot start together."""
    integer(needs, 0, 500, "Needed disk space (GiB)")
    if not needs:
        return
    if db.execute(f"SELECT 1 FROM jobs WHERE state='running' AND kind IN {HEAVY}").fetchone():
        raise ValueError("A queued build is running. ADM runs one large build at a time. Start this when it finishes.")
    if large_command():
        raise ValueError("Another large command is running. ADM runs one large build at a time. Start this when it finishes.")
    free = shutil.disk_usage(ROOT).free / GIB
    if free < needs:
        raise ValueError(f"Not enough disk space: {free:.1f} GiB is free, this command needs {needs} GiB.")


def shortage(job):
    """Why this queued job should wait, or None. The project's own minimum decides; estimates never block."""
    if job["kind"] not in HEAVY:
        return None
    if large_command():
        return WAITING + "another large build. ADM runs one large build at a time. It starts when that finishes."
    need = minimum(json.loads(job["snapshot"]))
    try:
        free = shutil.disk_usage(ROOT).free
    except OSError:
        return None  # Preflight reports the real volume error with the job.
    if free >= need * GIB:
        return None
    return f"{WAITING}disk space: {free / GIB:.1f} GiB free, needs {need} GiB. It starts when space is available."


@contextlib.contextmanager
def measured(project, kind, interval=5):
    """Record how far free space fell during a build. Other activity on the volume is included, so it is an estimate."""
    if kind not in HEAVY:
        yield
        return
    done, start, lowest = threading.Event(), None, None
    began = time.time()
    with contextlib.suppress(OSError):
        start = lowest = shutil.disk_usage(ROOT).free

    def watch():
        nonlocal lowest
        while not done.wait(interval):
            with contextlib.suppress(OSError):
                lowest = min(lowest, shutil.disk_usage(ROOT).free)
    watcher = threading.Thread(target=watch, daemon=True)
    if start is not None:
        watcher.start()
    try:
        yield
    finally:
        done.set()
        if start is not None:
            watcher.join(timeout=2)
            with contextlib.suppress(Exception), database() as db:  # Bookkeeping must not change a build result.
                db.execute("BEGIN IMMEDIATE")
                key = "build_usage:" + project
                put_setting(db, key, [*setting(db, key, []), {"peak": start - lowest, "seconds": time.time() - began}][-KEEP:])


def memory():
    with contextlib.suppress(OSError, ValueError, KeyError, subprocess.SubprocessError):
        if sys.platform == "darwin":
            total = int(subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, timeout=5, check=True).stdout)
            text = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, timeout=5, check=True, text=True).stdout
            size = int(re.search(r"page size of (\d+)", text)[1])
            pages = dict(re.findall(r"(?m)^Pages (free|inactive|speculative):\s+(\d+)", text))
            available = sum(map(int, pages.values())) * size
        else:
            fields = dict(re.findall(r"(?m)^(\w+):\s+(\d+) kB", pathlib.Path("/proc/meminfo").read_text()))
            total, available = int(fields["MemTotal"]) * 1024, int(fields["MemAvailable"]) * 1024
        return {"total_gib": round(total / GIB, 1), "available_gib": round(available / GIB, 1)}
    return None


def snapshot(projects=None):
    """projects limits job and estimate details to an agent's own scope; totals cover the whole Mac."""
    disk = None
    with contextlib.suppress(OSError):
        usage = shutil.disk_usage(ROOT)
        disk = {"total_gib": round(usage.total / GIB, 1), "free_gib": round(usage.free / GIB, 1)}
    with database() as db:
        rows = [dict(row) for row in db.execute("""SELECT id,project,kind,state,detail,started FROM jobs
                WHERE state IN ('queued','running','publishing') ORDER BY id""")]
        known = [row["id"] for row in db.execute("SELECT id FROM projects ORDER BY rowid")]
        estimates = []
        for project in known:
            history = setting(db, "build_usage:" + project, [])
            if projects is None or project in projects:
                estimates.append({"project": project, "minimum_free_gib": minimum(project_row(db, project)), "builds": len(history),
                                  "peak_disk_gib": round(max((h["peak"] for h in history), default=0) / GIB, 1) if history else None,
                                  "typical_minutes": round(sorted(h["seconds"] for h in history)[len(history) // 2] / 60, 1) if history else None})
    visible = [row for row in rows if projects is None or row["project"] in projects]
    load = os.getloadavg()[0]
    import adm_host
    return {"disk": disk, "memory": memory(), "cpu": {"cores": os.cpu_count(), "load_1m": round(load, 2)},
            "running": [row for row in visible if row["state"] != "queued"],
            "waiting": [row for row in visible if row["state"] == "queued" and row["detail"].startswith(WAITING)],
            "queued": len(rows), "other_projects_active": len(rows) - len(visible),
            "host_jobs_running": sum(1 for job in adm_host.jobs(100) if job["state"] == "running"), "estimates": estimates}


def places():
    library = HOME / "Library"
    return (
        ("Release and build artifacts", "protected", ROOT / "artifacts"),
        ("Database backups", "protected", ROOT / "database-backups"),
        ("Environment files", "protected", ROOT / "environment-files"),
        ("Source checkouts", "source", ROOT / "sources"),
        ("Development workspaces", "source", ROOT / "development"),
        ("Build workspaces", "active_build", ROOT / "workspaces"),
        ("Test reports", "qa_evidence", ROOT / "reports"),
        ("Interface evidence", "qa_evidence", ROOT / "ui-evidence"),
        ("ADM toolchains", "regenerable", ROOT / "toolchains"),
        ("Browser profiles", "protected", ROOT / "browser-workspace"),
        ("Browser runtimes", "regenerable", ROOT / "browser-binaries"),
        ("Gradle caches", "regenerable", HOME / ".gradle/caches"),
        ("npm cache", "regenerable", HOME / ".npm"),
        ("CocoaPods cache", "regenerable", library / "Caches/CocoaPods"),
        ("Xcode DerivedData", "regenerable", library / "Developer/Xcode/DerivedData"),
        ("Xcode archives", "protected", library / "Developer/Xcode/Archives"),
        ("Android emulators", "emulator_data", HOME / ".android/avd"),
        ("iOS simulators", "emulator_data", library / "Developer/CoreSimulator/Devices"),
    )


def storage():
    """Sizes by kind. A folder that takes too long reports None instead of a guess."""
    result, deadline = [], time.monotonic() + 40
    for name, category, path in places():
        if not path.is_dir():
            continue
        size = None
        with contextlib.suppress(OSError, ValueError, IndexError, subprocess.SubprocessError):
            output = subprocess.run(["du", "-sk", str(path)], capture_output=True, timeout=max(1, min(15, deadline - time.monotonic())))
            size = round(int(output.stdout.split()[0]) * 1024 / GIB, 4)
        result.append({"name": name, "class": category, "gib": size})
    return sorted(result, key=lambda row: -(row["gib"] or 0))
