"""Scoped Development Terminal: commands that need no approval because the owner fixed their boundaries once.

The operating system enforces the folders, commands and network (adm_sandbox.policy). There is no Keychain, no
credentials, no other project and no ADM state inside. Anything wider belongs to the owner-approved host terminal.
"""
import contextlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import time

import adm_files as files
import adm_host as host
import adm_sandbox as sandbox
import adm_shell
from adm_store import ROOT, database, integer, project_row, put_setting, setting

KEY = "scoped_terminal:"
DEFAULT = {"enabled": False, "folders": [], "read_only": [], "commands": [], "network": "off", "revision": 0}
SHELL = "/bin/bash"
COMMAND = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
MAX_JOBS, MAX_FOLDERS = 4, 8


def config(db, project):
    return {**DEFAULT, **setting(db, KEY + project, {})}


def folder(value):
    """A project folder the owner may delegate: never a home folder, ADM, credentials or a system location."""
    path = pathlib.Path(value).expanduser().resolve() if isinstance(value, str) and value.strip() else None
    if path is None or not path.is_dir():
        raise ValueError("Choose an existing folder.")
    home = pathlib.Path.home().resolve()
    volume = path.is_relative_to("/Volumes") and len(path.parts) > 3
    private = (home / "Library", ROOT, *(home / name for name in (*host.PRIVATE_DIRS, *sandbox.TRUSTED_HOME, ".Trash")))
    if not (path.is_relative_to(home) and not host.within(home, path) or volume):
        raise ValueError("Choose a project folder inside your home folder or an external volume.")
    if any(host.within(path, place) or host.within(place, path) for place in private):
        raise ValueError("This folder contains private settings, credentials or ADM data.")
    return str(path)


def remote(value):
    """One spelling for a repository, however its address was written."""
    found = re.fullmatch(r"(?:https?://(?:[^@/]+@)?|ssh://(?:[^@/]+@)?|[^@/]+@)([^/:]+)[/:](.+?)(?:\.git)?/?", value.strip())
    return f"{found[1]}/{found[2]}".lower() if found else str(pathlib.Path(value).expanduser().resolve())


def repository(place, homes=()):
    """The repository a folder is a checkout of, or None. A local project's repository is the folder itself, whatever its remote is."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        top, origin = (subprocess.run(["git", "-C", place, *args], capture_output=True, timeout=10, text=True).stdout.strip()
                       for args in (("rev-parse", "--show-toplevel"), ("config", "--get", "remote.origin.url")))
        return None if not top else remote(top) if remote(top) in homes else remote(origin or top)


def configure(project, fields, revision, confirmed, *, _db=None, _proposed=False):
    """The owner sets this locally, or approves an agent's exact proposal, which can only name this project's checkouts."""
    if confirmed is not True or not isinstance(fields, dict) or not set(fields) <= set(DEFAULT) - {"revision"}:
        raise ValueError("Review and confirm the terminal boundaries locally.")
    value = {**DEFAULT, **fields}
    if type(value["enabled"]) is not bool or value["network"] not in sandbox.NETWORKS:
        raise ValueError("Choose supported terminal boundaries.")
    for name in ("folders", "read_only"):
        if not isinstance(value[name], list) or len(value[name]) > MAX_FOLDERS:
            raise ValueError(f"Choose up to {MAX_FOLDERS} folders.")
        value[name] = sorted({folder(item) for item in value[name]})
    if (not isinstance(value["commands"], list) or len(value["commands"]) > 60
            or any(not isinstance(item, str) or not COMMAND.fullmatch(item) for item in value["commands"])):
        raise ValueError("List command names such as npm or git, without paths or arguments.")
    value["commands"] = sorted(set(value["commands"]))
    with contextlib.nullcontext(_db) if _db else database() as db:
        if not _db:
            db.execute("BEGIN IMMEDIATE")
        homes = {row["id"]: (remote(json.loads(row["config"])["repo"]), json.loads(row["config"])["name"]) for row in db.execute("SELECT id,config FROM projects")}
        for place in {*value["folders"], *value["read_only"]}:
            found = repository(place, [home for home, _ in homes.values()])
            owner = next((name for ident, (home, name) in homes.items() if found == home and homes[project][0] != home), None)
            if owner:
                raise ValueError(f"{place} belongs to {owner}. Choose a folder of this project.")
            if _proposed and found != homes[project][0]:
                raise ValueError(f"{place} is not a checkout of this project's repository. Only the owner can add it.")
        if config(db, project)["revision"] != revision:
            raise ValueError("The terminal boundaries changed. Reload them before saving.")
        for row in db.execute("SELECT id FROM projects WHERE id<>?", (project,)).fetchall():
            other = config(db, row["id"])
            for mine in map(pathlib.Path, value["folders"]):
                if any(host.within(mine, theirs) or host.within(theirs, mine) for theirs in other["folders"]):
                    raise ValueError(f"{project_row(db, row['id'])['name']} already uses this folder. Projects cannot share one.")
        put_setting(db, KEY + project, {**value, "revision": revision + 1, "changed": time.time()})
    return None if _db else status(project)


def status(project):
    with database() as db:
        project_row(db, project)
        return {**config(db, project), "workspace_ready": files.status(project)["ready"], "isolation": sandbox.status()}


def boundaries(project):
    """What an agent needs to know to stay inside them."""
    with database() as db:
        saved = config(db, project)
    ready = files.status(project)["ready"]
    return {"enabled": saved["enabled"], "folders": ([str(files.directory(project))] if ready else []) + saved["folders"],
            "read_only": saved["read_only"], "commands": saved["commands"] or "any installed tool", "network": saved["network"],
            "not_available": ["Keychain and stored credentials", "other projects", "ADM state", "Git push", "simulators and devices"]}


def prepare(project, command, cwd):
    """Build the confined argv, environment and working folder. Nothing here inspects the command text for safety."""
    host.check_command(command)
    with database() as db:
        row, saved = project_row(db, project), config(db, project)
        if setting(db, "self_update_pending", None):
            raise ValueError("Finish the ADM update before using the terminal")
    if not saved["enabled"]:
        raise ValueError("The owner has not enabled the scoped terminal for this project. Use AI Workspace → Approvals on the Mac.")
    sandbox.require("scoped")
    import adm_cloud
    import adm_regression
    adm_regression.require_terminal_unlocked(project)
    adm_cloud.require_terminal_coordination_disabled(project)
    folders = [pathlib.Path(folder(item)) for item in saved["folders"]]  # Re-check: a folder can be replaced by a link.
    if [str(item) for item in folders] != saved["folders"]:
        raise ValueError("A delegated folder moved. Review the terminal boundaries locally.")
    if files.status(project)["ready"]:
        folders.insert(0, files.verified_workspace(project)[0])
    if not folders:
        raise ValueError("Prepare the project workspace or delegate a folder first.")
    place = pathlib.Path(cwd).expanduser() if cwd else folders[0]
    place = (place if place.is_absolute() else folders[0] / place).resolve()
    if not place.is_dir() or not any(place.is_relative_to(item) for item in folders):
        raise ValueError("Choose a working folder inside the delegated folders.")
    home = ROOT / "terminal-home" / project / "scoped"
    if home.resolve() != home:
        raise ValueError("Invalid terminal home")
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    from adm_worker import project_environment
    env, tools = adm_shell.isolated_environment(row, project_environment(row), home)
    executables = None
    if saved["commands"]:
        found = [shutil.which(name, path=env["PATH"]) for name in ("env", *saved["commands"])]
        missing = [name for name, path in zip(saved["commands"], found[1:]) if not path]
        if missing:
            raise ValueError("Install or remove these delegated commands: " + ", ".join(missing))
        if "git" in saved["commands"]:  # Git starts these itself to fetch over HTTPS.
            core = pathlib.Path(os.path.realpath(shutil.which("git", path=env["PATH"]))).parents[1] / "libexec/git-core"
            found += [str(core / name) for name in ("git", "git-remote-http", "git-remote-https")]
        executables = sorted({SHELL, "/bin/sh", *(p for path in found for p in (path, os.path.realpath(path)))})
    profile = sandbox.policy(folders[0], home, tools, folders=folders[1:], read_only=saved["read_only"],
                             executables=executables, network=saved["network"])
    # Core dumps off and 2 GiB per file, set inside the boundary and inherited by every child.
    argv = [sandbox.SANDBOX, "-p", profile, SHELL, "--noprofile", "--norc", "-c",
            'ulimit -c 0; ulimit -f 4194304; eval "$1"', "adm", command]
    return argv, env, str(place)


def running(project):
    return [job for job in host.jobs(200) if job["project"] == project and job.get("scoped") and job["state"] in host.LIVE]


def start(project, command, cwd=None, name="", timeout=3600, needs_gib=0):
    argv, env, place = prepare(project, command, cwd)
    if len(running(project)) >= MAX_JOBS:
        raise ValueError(f"{MAX_JOBS} scoped commands are already running in this project.")
    return host.start_job(project, command, place, name, timeout=timeout, needs_gib=needs_gib, scoped=(argv, env))


def run(project, command, cwd=None, timeout=120):
    """Same durable job, waited for. A slow command keeps running and can be read later."""
    job = start(project, command, cwd, timeout=max(integer(timeout, 1, 900, "Timeout seconds"), 1))
    deadline = time.monotonic() + timeout + 5
    while job["state"] in host.LIVE and time.monotonic() < deadline:
        time.sleep(.1)
        job = host.job(job["id"])
    return job


def read(project, identifier, offset=0, limit=host.OUTPUT):
    job = host.job(identifier, offset, limit)
    if job["project"] != project or not job.get("scoped"):
        raise ValueError("Unknown scoped command in this project")
    return job


def cancel(project, identifier):
    read(project, identifier, limit=1)
    return host.cancel_job(project, identifier)
