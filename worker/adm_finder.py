"""The Files page: the project's real folders on this Mac, for the owner in ADM's window. No AI tool leads here.

Works only inside the project's folders. Files with passwords and keys are listed and never opened. Deleting means the Trash.
"""
import hashlib
import os
import pathlib
import re
import shlex
import subprocess

import adm_platform
import adm_files
import adm_full
import adm_host as host
import adm_logins
import adm_regression
from adm_store import database, project_row, put_setting, setting

LIMIT = 2000
ENVIRONMENT = re.compile(r"^\.env(?!.*\.(example|sample|template)$)", re.I)
ADDRESS = re.compile(r"(https://|git@)[\w.@:/~+-]+")


def key(project):
    return "project_folder:" + project


def places(project):
    with database() as db:
        chosen = [setting(db, key(project), None), adm_full.checkout(db, project), *map(str, adm_full.folders(db, project))]
    return [pathlib.Path(path).as_posix() for path in dict.fromkeys(chosen) if path and os.path.isdir(path)]  # The window works with / also on Windows.


def inside(project, value, *, exists=True):
    """Judged after links are followed, so a link does not lead out of the project."""
    path = host.resolve(value, must_exist=exists)
    if not any(host.within(path.resolve(), pathlib.Path(place)) for place in places(project)):
        raise ValueError("Choose something inside the project's folders.")
    return path


def private(path):
    try:
        host.resolve(str(path))
    except ValueError:
        return True
    return any(ENVIRONMENT.match(item.name) or item.suffix.lower() in (".p8", ".gpg") for item in (path, path.resolve()))  # A link may have another name.


def visible(path):
    if private(path):
        raise ValueError("This file can hold passwords or keys, so ADM does not show or change it here.")
    return path


def status(project):
    with database() as db:
        current = project_row(db, project)
    return {"places": places(project), "address": current["repo"] if ADDRESS.fullmatch(current["repo"]) else None, "home": host.HOME.as_posix()}


def browse(project, value):
    folder = inside(project, value)
    if not folder.is_dir():
        raise ValueError("Choose a folder.")
    rows = []
    with os.scandir(folder) as found:
        for entry in found:
            if entry.name in (".git", ".DS_Store"):
                continue
            info = entry.stat(follow_symlinks=False)
            rows.append({"name": entry.name, "path": pathlib.Path(entry.path).as_posix(), "folder": entry.is_dir(), "size": info.st_size, "modified": info.st_mtime,
                         "private": private(pathlib.Path(entry.path))})
    rows.sort(key=lambda row: (not row["folder"], row["name"].lower()))
    return {"path": folder.as_posix(), "rows": rows[:LIMIT], "more": max(0, len(rows) - LIMIT)}


def read(project, value):
    path = visible(inside(project, value))
    if not path.is_file() or path.stat().st_size > adm_files.MAX_BYTES:
        raise ValueError("ADM opens text files of up to 512 KB. Use Show in Finder for this one.")
    content = path.read_bytes()
    return {"path": path.as_posix(), "content": adm_files.readable(content), "sha256": hashlib.sha256(content).hexdigest()}


def unprotected(project, path):
    """Where a change is allowed by the features the owner protects. A folder counts for everything in it."""
    relative = next(path.relative_to(place).as_posix() for place in places(project) if host.within(path, pathlib.Path(place)))
    with database() as db:
        data = adm_regression.snapshot(db, project)
    held = next((rule for rule in adm_regression.protected_rules(data) if rule.startswith(relative + "/")), None)
    return adm_regression.allow_write(project, held or relative)


def new(project, value):
    path = visible(host.resolve(value))
    inside(project, str(path.parent))
    if path.exists() or path.is_symlink():
        raise ValueError("Something with this name is already there.")
    if ".git" in path.parts:
        raise ValueError("Git's own files are not changed here.")
    return path


def write(project, value, content, expected):
    path = visible(inside(project, value)) if expected else new(project, value)
    if ".git" in path.parts:
        raise ValueError("Git's own files are not changed here.")
    if not isinstance(content, str) or len(content.encode()) > adm_files.MAX_BYTES:
        raise ValueError("ADM saves text files of up to 512 KB.")
    with unprotected(project, path):
        return {"sha256": host.write(project, str(path), content, mode="overwrite" if expected else "create", expected_sha256=expected, mkdirs=False)["sha256"]}


def change(project, operation, value, name=None):
    if operation == "folder":
        host.operate(project, "mkdir", str(new(project, value)))
        return True
    path = inside(project, value)
    if path.as_posix() in places(project) or ".git" in path.parts:
        raise ValueError("The project's own folder stays where it is.")
    with unprotected(project, path):
        if operation == "trash":
            host.operate(project, "delete", str(path))
        elif operation == "rename":
            if not isinstance(name, str) or not name.strip() or "/" in name or adm_platform.WINDOWS and "\\" in name:
                raise ValueError("Enter a name without a slash.")
            visible(path)
            host.operate(project, "move", str(path), str(new(project, str(path.parent / name.strip()))))
        else:
            raise ValueError("Unsupported file operation")
    return True


def reveal(project, value):
    if adm_platform.WINDOWS:
        subprocess.run(f'explorer.exe /select,"{inside(project, value)}"', timeout=15)  # Explorer reports a failure even when it works.
        return True
    subprocess.run(["/usr/bin/open", "-R", str(inside(project, value))], check=True, timeout=15)
    return True


def choose(project, value):
    """The owner says where this project is on the Mac. That alone allows nothing to an AI."""
    path = pathlib.Path(adm_full.folder(value))
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        put_setting(db, key(project), str(path))
    return status(project)


def download(project, parent):
    with database() as db:
        current = project_row(db, project)
    if not ADDRESS.fullmatch(current["repo"]):
        raise ValueError("This project has no address to download from.")
    folder = host.resolve(parent or str(host.HOME / "Projects"))
    target = folder / re.sub(r"[^\w.-]+", "-", current["repo"].removesuffix(".git").rsplit("/", 1)[-1]).strip("-.")
    if target.exists():
        raise ValueError(f"{target} already exists. Choose it as the project's folder, or download to another place.")
    host.refuse_persistence(target)
    folder.mkdir(parents=True, exist_ok=True)
    branch = f"--branch {shlex.quote(current['branch'])} " if current["branch"] else ""
    job = host.start_job(project, f"git clone --progress {branch}-- {shlex.quote(current['repo'])} {shlex.quote(str(target))}", str(folder),
                         "Download " + current["name"], env=adm_logins.environment(project, "git clone"), timeout=3600)
    with database() as db:
        put_setting(db, key(project), str(target))
    return {"job": job["id"], "path": str(target)}


def downloaded(job):
    row = host.job(job)
    return {"state": row["state"], "exit_code": row.get("exit_code"), "output": row["output"][-600:]}


def run(data):
    project, operation, path = data["project"], data["operation"], data.get("path")
    if operation == "status":
        return status(project)
    if operation == "list":
        return browse(project, path)
    if operation == "read":
        return read(project, path)
    if operation == "write":
        return write(project, path, data["content"], data.get("sha256"))
    if operation == "reveal":
        return reveal(project, path)
    if operation == "choose":
        return choose(project, path)
    if operation == "download":
        return download(project, path)
    if operation == "downloaded":
        return downloaded(data["job"])
    return change(project, operation, path, data.get("name"))
