"""Projects from the outside: find, check before enrolling, edit, archive and remove. Claude and ChatGPT use this through manage_project."""
import json
import pathlib
import shutil
import tempfile
import time

import adm_host as host
import adm_sources as sources
import adm_store as store
from adm_store import ROOT, database, project_row, put_setting, setting

ARCHIVED = "archived_projects"
SKIP = {"node_modules", "Pods", "build", "dist", "target", ".gradle", ".Trash", "Library"}
# What an agent may change. Release targets, signing, credentials files and the source itself stay in ADM.
EDITABLE = ("name", "branch", "directory", "adapter", "platforms", "env", "required_env", "commands", "artifacts", "node_version", "auto", "timeout", "retries", "source_refresh")
GUARDED = {"commands", "env", "auto"}  # A build with these can reach the project's saved credentials.
LIVE = "('queued','running','publishing')"


def archived():
    with database() as db:
        return setting(db, ARCHIVED, {})


def identity(value):
    return value.lower().removesuffix(".git") if value.startswith("https://") else value


def enrolled():
    with database() as db:
        return {identity(json.loads(row["config"])["repo"]): row["id"] for row in db.execute("SELECT id,config FROM projects")}


def authorized(definition):
    """An agent may register a source from this Mac only out of a folder that the owner opened for it."""
    import adm_trusted
    place = str(definition.get("repo", "")).strip()
    if place.startswith("https://"):
        return
    path = pathlib.Path(place).expanduser()
    if not path.is_absolute() or not (path.exists() and (path.resolve() in adm_trusted.folders("projects") or adm_trusted.inside(path.resolve(), adm_trusted.folders("projects")))):
        raise ValueError("This source is in no folder that the owner opened for projects. The owner adds the folder in ADM, Settings, AI access, Trusted Agent Mode.")


def discover():
    """Sources in the folders that the owner opened, three levels deep."""
    import adm_trusted
    known, found, places = enrolled(), [], adm_trusted.folders("projects")

    def look(path, depth):
        if len(found) >= 200:
            return
        kind = "local_git" if (path / ".git").is_dir() else "local_folder" if sources.structure(path) else None
        if kind:
            found.append({"repo": str(path), "source_type": kind, "adapter": sources.structure(path), "name": path.name, "project": known.get(str(path))})
            return
        for item in sorted(path.iterdir()):
            if item.is_symlink() or item.name in SKIP:
                continue
            if item.is_file() and item.suffix in (".zip", ".bundle"):
                found.append({"repo": str(item), "source_type": "zip_archive" if item.suffix == ".zip" else "git_bundle", "adapter": None, "name": item.stem, "project": known.get(str(item))})
            elif item.is_dir() and depth:
                try:
                    look(item, depth - 1)
                except PermissionError:
                    continue
    for place in places:
        if place.is_dir():
            look(place, 3)
    return {"folders": [str(place) for place in places], "sources": found, "next": "Check one with validate, then use register_project." if places else
            "The owner has opened no folder for projects yet: ADM, Settings, AI access, Trusted Agent Mode. A GitHub address needs none."}


def validate(definition):
    """The whole import of an enrollment, in a temporary folder. Nothing is saved."""
    project = store.normalize(definition)
    result = {"valid": True, "name": project["name"], "source_type": sources.kind(project), "branch": project["branch"], "directory": project["directory"], "adapter": project["adapter"]}
    if sources.managed(project):
        path = sources.location(project["repo"], sources.kind(project))
        project["repo"] = str(path)
        with tempfile.TemporaryDirectory() as folder:
            repo = pathlib.Path(folder).resolve() / "check"
            repo.mkdir()
            sources.git(repo, "init", "--bare", "--quiet", "--template=")
            candidate = sources.import_revision(repo, project, path, definition.get("source_checksum"))
        project["branch"] = candidate["branch"]
        result.update(branch=candidate["branch"], branches=sorted(candidate["branches"]), revision=candidate["sha"], detected_adapter=candidate["detected_adapter"])
    else:
        result["note"] = "ADM reads a GitHub repository at its first fetch, so its branch and folder are not checked yet."
    with database() as db:
        store.reject_duplicate(db, project)
    if other := enrolled().get(identity(project["repo"])):
        result["same_source_as"] = other
    return result


def edit(project, changes, revision, by):
    if not isinstance(changes, dict) or not changes or not set(changes) <= set(EDITABLE):
        raise ValueError("Change only: " + ", ".join(EDITABLE) + ". The owner changes the source, signing and release targets in ADM.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        before = project_row(db, project)
        if revision != before["revision"]:
            raise ValueError("The project changed. Read it again with get_project.")
        if GUARDED & set(changes) and any(db.execute(f"SELECT 1 FROM {table} WHERE project=?", (project,)).fetchone() for table in ("credentials", "key_assignments")):
            raise ValueError("This project has saved credentials, so the owner changes its commands, environment and automatic builds in ADM.")
        config = json.loads(db.execute("SELECT config FROM projects WHERE id=?", (project,)).fetchone()["config"])
        store.reject_duplicate(db, store.normalize({**config, **changes}, project))
        store.save_project(db, {**config, **changes, "id": project, "revision": revision})
    host.audit(project, "project_edit", by=by, fields=", ".join(sorted(changes)))
    with database() as db:
        after = project_row(db, project)
    return {"project": project, "revision": after["revision"], "current": {key: after.get(key) for key in EDITABLE if key in after}, "changed": sorted(key for key in changes if before.get(key) != after.get(key))}


def busy(db, project):
    if db.execute(f"SELECT 1 FROM jobs WHERE project=? AND state IN {LIVE}", (project,)).fetchone():
        raise ValueError("A build or another job of this project is still in the queue. Cancel it or wait.")
    if any(job["project"] == project and job["state"] in host.LIVE for job in host.jobs(200)):
        raise ValueError("A command of this project is still running.")


def archive(project, on, by):
    """An archived project keeps everything. It leaves the lists, takes no new job and is not polled."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        if on:
            busy(db, project)
        saved = setting(db, ARCHIVED, {})
        saved = {**saved, project: {"at": time.time(), "by": by}} if on else {key: value for key, value in saved.items() if key != project}
        put_setting(db, ARCHIVED, saved)
    host.audit(project, "project_archive" if on else "project_unarchive", by=by)
    return {"project": project, "archived": on}


def places(project):
    return [path for path in (ROOT / "sources" / project, ROOT / "workspaces" / project, ROOT / "development" / project) if path.is_dir()]


def removable(db, project, by):
    """What stands in the way. Releases and credentials are never removed along with a project."""
    import adm_storage
    name = project_row(db, project)["name"]
    if by != "owner" and project not in setting(db, "mcp_registered", {}):
        raise ValueError(f"{name} was added by the owner, so only the owner removes it, in ADM. You can archive it.")
    busy(db, project)
    for table, what in (("releases", "releases"), ("baselines", "an installed app version"), ("credentials", "saved credentials"), ("key_assignments", "assigned keys")):
        if db.execute(f"SELECT 1 FROM {table} WHERE project=?", (project,)).fetchone():
            raise ValueError(f"{name} has {what}, so it can only be archived.")
    for repo in [repo for place in places(project) if place.parent.name == "development" for repo in adm_storage.checkouts(place)]:
        if adm_storage.unsaved(repo):
            raise ValueError(f"{repo} has work that is saved nowhere else. Save it first.")
    return name


def forget(value, project):
    """The value of a setting without this project. Settings name projects as keys, in lists or as a value."""
    if value == project:
        return None
    if isinstance(value, dict):
        return {key: forget(item, project) for key, item in value.items() if key != project}
    if isinstance(value, list):
        return [forget(item, project) for item in value if item != project]
    return value


def remove(project, by):
    """Takes the project out of ADM. Its own source on this Mac or on GitHub is not touched. ADM's copy goes to the Trash with its records."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        name = removable(db, project, by)
        rows = {table: [dict(row) for row in db.execute(f"SELECT * FROM {table} WHERE {'id' if table == 'projects' else 'project'}=?", (project,))]
                for table in ("projects", "jobs", "artifacts", "development_approvals")}
        rows["settings"] = [dict(row) for row in db.execute("SELECT key,value FROM settings WHERE instr(key,?)>0", (project,))]
        kept = host.HOME / ".Trash" / f"ADM project {project[:8]} {time.strftime('%Y%m%d-%H%M%S')}"
        kept.mkdir(parents=True, mode=0o700)
        (kept / "records.json").write_text(json.dumps(rows, indent=1))
        (kept / "records.json").chmod(0o600)
        db.execute("DELETE FROM logs WHERE job IN (SELECT id FROM jobs WHERE project=?)", (project,))
        for table in ("artifacts", "development_approvals", "jobs"):
            db.execute(f"DELETE FROM {table} WHERE project=?", (project,))
        db.execute("DELETE FROM settings WHERE instr(key,?)>0", (project,))
        for row in db.execute("SELECT key,value FROM settings WHERE instr(value,?)>0", (project,)).fetchall():
            if row["key"] not in ("permission_requests", "admin_settings_reviews"):  # The record of what was decided stays.
                before = json.loads(row["value"])
                if (after := forget(before, project)) != before:
                    put_setting(db, row["key"], after)
        db.execute("DELETE FROM projects WHERE id=?", (project,))
    moved = []
    for place in [*places(project), *(path for path in (ROOT / "artifacts" / str(row["id"]) for row in rows["jobs"]) if path.is_dir())]:
        target = kept / f"{place.parent.name}-{place.name}"
        shutil.move(place, target)
        moved.append(str(target))
    host.audit(project, "project_remove", by=by, name=name, trash=str(kept))
    return {"removed": project, "name": name, "trash": str(kept), "moved": moved, "jobs": len(rows["jobs"]), "next": "The source itself was not touched. To have the project back, register it again."}
