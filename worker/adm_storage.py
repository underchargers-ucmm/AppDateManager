"""Disk space: what a job leaves behind is removed after it. Everything else is only listed, and goes when the owner approves that exact list.

A job may remove what is in its own folder, emulators and simulators that carry its number, and builds that ADM made for it.
"""
import contextlib
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import time

import adm_host as host
import adm_ios
import adm_resources as resources
from adm_store import ROOT, database, setting

BUILDS = ("apk", "aab", "ipa", adm_ios.KIND)
GONE = "-deleted"  # The record stays, because it says which version numbers are used.
KEEP_BUILDS = 2
PICTURES = (".png", ".jpg", ".jpeg", ".webp")
FULL_BACKUP = re.compile(r"ADM-backup-\d+\.\d+\.\d+-\d{8}-\d{4,6}")


def size(path):
    with contextlib.suppress(OSError, ValueError, IndexError, subprocess.SubprocessError):
        return int(subprocess.run(["du", "-sk", str(path)], capture_output=True, timeout=60).stdout.split()[0]) * 1024
    return 0


def erase(path):
    if path.is_symlink() or not path.is_dir():
        path.unlink(missing_ok=True)
        return
    for here, names, _ in os.walk(path):  # Some tools make read-only folders, such as the Go and Gradle caches.
        for name in (".", *names):
            with contextlib.suppress(OSError):
                if not os.path.islink(os.path.join(here, name)):
                    os.chmod(os.path.join(here, name), 0o700)
    shutil.rmtree(path)


def forget_build(db, artifact):
    db.execute("UPDATE artifacts SET kind=kind||? WHERE id=?", (GONE, artifact))


# ---- after a job ----


def tidy(saved):
    """Returns what was kept on purpose, and why."""
    kept = []
    for work in (folder, devices, builds):
        try:
            kept += work(saved)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            kept.append(f"ADM could not remove everything: {str(error)[:200]}")
    return kept


def unsaved(repo):
    """Commits of a worktree are in the project itself. A separate clone can hold the only copy."""
    import adm_full
    if (repo / ".git").is_file():
        done = adm_full.git(repo, "status", "--porcelain", "--untracked-files=normal")
        loose = adm_full.git(repo, "rev-list", "--count", "HEAD", "--not", "--branches", "--remotes")  # Commits without a branch.
        return done.returncode != 0 or bool(done.stdout.strip()) or loose.stdout.strip() != b"0"
    return bool(adm_full.changes(repo))


def checkouts(entry):
    repos = []
    if entry.is_dir() and not entry.is_symlink():
        for here, names, files in os.walk(entry):
            if ".git" in names or ".git" in files:
                repos.append(pathlib.Path(here))
            names[:] = [name for name in names if name not in (".git", "node_modules")]
    return repos


def folder(saved):
    place = pathlib.Path(saved["folder"])
    if not place.is_dir():
        return []
    if place.is_symlink() or place.parent != pathlib.Path.home() / "ADM-Jobs" or not place.name.endswith("-" + saved["id"]):
        raise ValueError("The job's folder is not where ADM made it.")
    kept, owners = [], set()
    for entry in sorted(place.iterdir()):
        if entry.name == "report.md":
            continue
        if entry.name == "failures" and entry.is_dir() and not entry.is_symlink():
            for item in [item for item in entry.rglob("*") if item.is_symlink() or item.is_file()]:
                if item.is_symlink() or item.suffix.lower() not in PICTURES:
                    item.unlink()
            continue
        repos = checkouts(entry)
        lost = [repo for repo in repos if unsaved(repo)]
        if lost:
            kept.append(f"{entry}: it has changes that are saved nowhere else.")
            continue
        for repo in repos:
            if (repo / ".git").is_file():
                owners.add(pathlib.Path((repo / ".git").read_text().removeprefix("gitdir:").strip()))
        erase(entry)
    import adm_full
    for link in owners:  # .../.git/worktrees/<name>
        if link.parent.name == "worktrees" and link.parents[2].is_dir():
            adm_full.git(link.parents[2], "worktree", "prune")
    return kept


def devices(saved):
    """Only what carries this job's own number, which nothing else has."""
    mark = f"ADM-job-{saved['id']}"
    for entry in (pathlib.Path.home() / ".android/avd").glob(mark + "*"):
        if entry.suffix in (".avd", ".ini"):
            erase(entry)
    xcrun = shutil.which("xcrun", path=host.environment()["PATH"])
    if xcrun:
        run = lambda *words: subprocess.run([xcrun, "simctl", *words], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        listed = run("list", "-j", "devices")
        for entry in (item for group in json.loads(listed.stdout or b"{}").get("devices", {}).values() for item in group):
            if entry["name"].startswith(mark):
                run("shutdown", entry["udid"])
                run("delete", entry["udid"])
    return []


def queue(db, saved):
    """The jobs in ADM's build queue that this job asked for."""
    return [row for row in db.execute("SELECT id,kind,state,request FROM jobs WHERE request LIKE ?", (f'%"{saved["id"]}"%',))
            if json.loads(row["request"]).get("_authorization", {}).get("actor", {}).get("job") == saved["id"]]


def builds(saved):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        released, kept = in_use(db), []
        for row in queue(db, saved):
            if row["kind"] not in resources.HEAVY:
                continue  # Test evidence stays.
            before = len(kept)
            for item in db.execute("SELECT id,path,sha256 FROM artifacts WHERE job=? AND kind NOT LIKE '%-deleted'", (row["id"],)).fetchall():
                path = pathlib.Path(item["path"])
                if item["id"] in released["ids"] or item["sha256"] in released["text"] or not path.is_relative_to(ROOT / "artifacts"):
                    kept.append(f"Build {item['id']}: it is released or in use.")
                    continue
                forget_build(db, item["id"])
                erase(path)
            if len(kept) == before:
                erase(ROOT / "artifacts" / str(row["id"]))
    return kept


# ---- everything else: only with the owner's approval ----


def in_use(db):
    """Builds that were released, installed as a baseline, or belong to work that is not over."""
    ids = {row["id"] for row in db.execute("""SELECT a.id FROM artifacts a WHERE a.job IN (SELECT job FROM releases)
                                              OR a.job IN (SELECT id FROM jobs WHERE state IN ('queued','running','publishing'))""")}
    for row in db.execute("SELECT request FROM jobs WHERE kind='distribute' OR state IN ('queued','running','publishing')"):
        ids.add(json.loads(row["request"]).get("artifact"))
    for row in db.execute("SELECT request FROM development_approvals WHERE state='pending'"):
        ids.add(json.loads(row["request"]).get("artifact"))
    return {"ids": ids, "text": " ".join(row["metadata"] for row in db.execute("SELECT metadata FROM baselines"))}


def older(paths):
    """All but the newest."""
    return sorted((path for path in paths if not path.is_symlink()), key=lambda path: path.stat().st_mtime)[:-1]


def surplus():
    """What may go: older backups of ADM, and all but the newest two builds per app. It deletes nothing."""
    home, maintain = pathlib.Path.home(), ROOT / "self-maintain"
    with database() as db:
        if setting(db, "self_update_pending", None):
            raise ValueError("An ADM update is running. Look again when it is done.")
        used = in_use(db)
        rows = [dict(row) for row in db.execute(f"SELECT id,project,kind,path,sha256 FROM artifacts WHERE kind IN ({','.join('?' * len(BUILDS))}) ORDER BY id DESC", BUILDS)]
        names = {row["id"]: json.loads(row["config"])["name"] for row in db.execute("SELECT id,config FROM projects")}
    journal = {}
    with contextlib.suppress(OSError, ValueError):
        journal = json.loads((maintain / "journal.json").read_text())
    unfinished = journal.get("db_backup") if journal.get("state") not in (None, "committed") else None
    items = [("Older full backup of ADM", path, None) for path in older([path for path in home.glob("ADM-backup-*") if FULL_BACKUP.fullmatch(path.name) and (path / "records.json").is_file()])]
    items += [("Older copy of the ADM app", path, None) for path in older((maintain / "backups").glob("*/"))]
    items += [("Older ADM database backup", path, None) for path in older((ROOT / "database-backups").glob("jobs-*.sqlite")) if path.name != unfinished]
    items += [("Older ADM build", path, None) for path in older((maintain / "artifacts").glob("*.zip"))]
    import adm_chats
    items += [("Work folder of an ended chat, all committed", path, None) for path in sorted((home / "ADM-Jobs").glob("chat-*"))
              if path.is_dir() and not path.is_symlink() and adm_chats.over(path.name) and not any(map(unsaved, checkouts(path)))]
    seen = {}
    for row in rows:
        path = pathlib.Path(row["path"])
        if not path.exists():
            continue
        seen[row["project"], row["kind"]] = place = seen.get((row["project"], row["kind"]), 0) + 1
        if place > KEEP_BUILDS and row["id"] not in used["ids"] and row["sha256"] not in used["text"] and path.is_relative_to(ROOT / "artifacts"):
            items.append((f"{names.get(row['project'], 'Removed project')}: older build ({row['kind']})", path, row["id"]))
    found = [{"why": why, "path": str(path), "bytes": size(path), "artifact": artifact} for why, path, artifact in items]
    return {"items": found, "bytes": sum(item["bytes"] for item in found), "digest": hashlib.sha256(json.dumps(found, sort_keys=True).encode()).hexdigest()}


def remove(digest, confirmed):
    """Local only. The list must be exactly the one that the owner saw."""
    if confirmed is not True:
        raise ValueError("Review and confirm the list in ADM.")
    now = surplus()
    if not now["items"] or now["digest"] != digest:
        raise ValueError("The list changed. Look at it again, then confirm.")
    freed, problems = drop(now["items"], "owner")
    return {**surplus(), "freed": freed, "problems": problems}


def drop(items, by):
    freed, problems = 0, []
    for item in items:
        path = pathlib.Path(item["path"])
        try:
            if path.resolve() != path:
                raise ValueError("it is behind a link")
            erase(path)
            if item["artifact"]:
                with database() as db:
                    db.execute("BEGIN IMMEDIATE")
                    forget_build(db, item["artifact"])
            freed += item["bytes"]
            host.audit(by, "space_removed", path=item["path"], bytes=item["bytes"], at=time.time())
        except (OSError, ValueError) as error:
            problems.append(f"{item['path']}: {error}")
    return freed, problems
