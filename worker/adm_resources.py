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

from adm_store import ROOT, database, integer, project_row, put_setting, setting

GIB = 1024 ** 3
HEAVY = ("build", "auto")
KEEP = 10
BUILD_GIB = 15  # The owner's rule: with less free space, no new build starts.
WAITING = "Waiting for "
HOME = pathlib.Path.home()


def minimum(project):
    return max(BUILD_GIB, project.get("min_free_gib", 0))


NOT_A_BUILD = r"(?!.*\s(?:test-without-building|-version|-list|-showsdks|-showBuildSettings|-showdestinations|-runFirstLaunch)\b)"
PROCESSES = (("Xcode", re.compile(r"(?:^|/)xcodebuild\b" + NOT_A_BUILD)),
             ("Gradle", re.compile(r"org\.gradle\.(?:wrapper\.GradleWrapperMain|launcher\.GradleMain)\b(?!.*--(?:status|stop|version)\b)")),
             ("Rust", re.compile(r"(?:^|/)(?:rustc |cargo (?:build|test|check|clippy|run|install)\b)")),
             ("CocoaPods", re.compile(r"(?:^|/|\s)pod (?:install|update)\b")), ("Swift", re.compile(r"(?:^|/)swift-build\b")))
# Only where a shell would start a program, so searching for the word "xcodebuild" is not a build.
STARTS = r"(?:^|[;&|(\n])\s*(?:(?:exec|time|command|env|sudo|yarn|pnpm|bunx|nice(?: -n \d+)?|caffeinate(?: -\S+)*|npx(?: -\S+)*|npm (?:run|exec)(?: --)?|\w+=\S+)\s+)*(?:[\w.~/$-]*/)?"
COMMAND = re.compile(STARTS + r"(?:xcodebuild\b" + NOT_A_BUILD.replace(".*", "[^;&|\n]*") + r"|gradlew?\b[^;&|\n]*\s:?[\w:-]*(?:assemble|bundle|build|connected|install|test)\w*"
                     r"|cargo (?:build|test|check|clippy|run|install)\b|tauri build\b|expo run:|react-native (?:run|build)-|eas build\b[^;&|\n]*--local|pod (?:install|update)\b|swift build\b)")
TOO_OLD = 3  # Hours. Something that runs longer is a server or a hung build, and must not hold the queue.


def heavy_command(command):
    return bool(COMMAND.search(command))


def processes():
    if sys.platform == "win32":
        import adm_windows
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):  # shortcut: without the running time, so a hung build holds the queue until it is ended.
            return "\n".join(f"{pid} 00:01 {command}" for pid, (_, command) in adm_windows.processes().items())
        return ""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        return subprocess.run(["/bin/ps", "-axo", "pid=,etime=,args="], capture_output=True, timeout=5).stdout.decode(errors="replace")
    return ""


def outside_build():
    """The name of a build running on this computer, whoever started it."""
    for line in processes().splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3:
            clock = re.findall(r"\d+", parts[1])
            if "-" in parts[1] or len(clock) == 3 and int(clock[0]) >= TOO_OLD:
                continue
            program = parts[2].split(" ", 1)[0]
            name = next((name for name, pattern in PROCESSES if pattern.search(parts[2]) and (name in ("Gradle", "CocoaPods") or pattern.match(
                program[program.rfind("/") + 1:] + parts[2][len(program):]))), None)
            if name:
                return name
    return None


def occupied(db):
    """Who has the build slot, or None."""
    import adm_host
    if db.execute(f"SELECT 1 FROM jobs WHERE state='running' AND kind IN {HEAVY}").fetchone():
        return "a queued build"
    if any(job.get("large") and job["state"] == "running" for job in adm_host.jobs(100)):
        return "another large command"
    name = outside_build()
    return f"{'an' if name == 'Xcode' else 'a'} {name} build outside ADM" if name else None


def blocked(db):
    """Why a large command cannot run right now, for callers that do not wait."""
    reason = turn(db)
    return reason and "This looks like a large build. " + reason.replace("It starts by itself.", "").replace("It starts when space is available.", "").strip() + \
        " Start it with host_job_start: it waits for its turn."


def turn(db, needs=0):
    """Why a large command should wait, or None. The caller holds the write lock that claim() also takes, so two cannot start together."""
    reason = occupied(db)
    if reason:
        return f"{WAITING}{reason}. ADM runs one large build at a time. It starts by itself."
    free, needs = shutil.disk_usage(ROOT).free / GIB, max(needs, BUILD_GIB)
    return f"{WAITING}disk space: {free:.1f} GiB free, needs {needs} GiB, {needs - free:.1f} GiB short. It starts when space is available." if free < needs else None


def shortage(db, job):
    """Why this queued job should wait, or None. The project's own minimum decides; estimates never block."""
    if job["kind"] not in HEAVY:
        return None
    try:
        return turn(db, minimum(json.loads(job["snapshot"])))
    except OSError:
        return None  # Preflight reports the real volume error with the job.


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
        if sys.platform == "win32":
            import adm_windows
            total, available = adm_windows.memory()
        elif sys.platform == "darwin":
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


def forecast(free, needs, peak):
    """What a build of this project meets now. Only the owner's minimum decides whether it starts; the rest is a warning."""
    left = None if peak is None else round(free - peak, 1)
    return {"starts_now": free >= needs, "short_gib": round(max(0, needs - free), 1), "free_at_its_peak_gib": left,
            **({"warning": f"Earlier builds took up to {peak} GiB, so about {max(0, left)} GiB would be left. Free space first: clean_up lists what may go."} if left is not None and left < 2 else {})}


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
                needs, peak = minimum(project_row(db, project)), round(max((h["peak"] for h in history), default=0) / GIB, 1) if history else None
                estimates.append({"project": project, "minimum_free_gib": needs, "builds": len(history), "peak_disk_gib": peak,
                                  **({"forecast": forecast(disk["free_gib"], needs, peak)} if disk else {}),
                                  "typical_minutes": round(sorted(h["seconds"] for h in history)[len(history) // 2] / 60, 1) if history else None})
    visible = [row for row in rows if projects is None or row["project"] in projects]
    load = os.getloadavg()[0]
    import adm_host
    commands = adm_host.jobs(100)
    return {"disk": disk, "memory": memory(), "cpu": {"cores": os.cpu_count(), "load_1m": round(load, 2)},
            "running": [row for row in visible if row["state"] != "queued"],
            "waiting": [row for row in visible if row["state"] == "queued" and row["detail"].startswith(WAITING)],
            "queued": len(rows), "other_projects_active": len(rows) - len(visible),
            "waiting_commands": [{k: job.get(k) for k in ("id", "project", "name", "detail")} for job in commands
                                 if job["state"] == "waiting" and (projects is None or job["project"] in projects)],
            "host_jobs_running": sum(1 for job in commands if job["state"] == "running"), "estimates": estimates}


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
        ("Appium helper build", "regenerable", ROOT / "appium-helper"),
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
