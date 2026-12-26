"""Always allow: one switch per project. The owner turns it on once in the ADM app, for normal development work from every Claude chat.

It has no end, needs no task, and belongs to nothing that can expire: no approval, session, access revision or version. Only the owner's switch turns it
off. It holds for the Claude app alone, by its macOS signature, also while the tunnel to ChatGPT runs beside it.
What still needs the owner is collected in one request with its reason (ask_owner).
"""
import contextvars
import pathlib
import re
import shlex
import subprocess
import time

import adm_host as host
from adm_store import database, project_row, put_setting, setting

KEY = "always_allow"
NOW = contextvars.ContextVar("adm_always", default=None)  # The project of the call that runs, when the switch covers that call.
ASKED = contextvars.ContextVar("adm_asked", default=False)  # Inside ask_owner, after his yes.
MAIN = {"main", "master", "production"}
# Next to what a task never does (adm_autopilot.NEVER). Text decides here, so a script can hide it.
LIVE = ((re.compile(r"\b(psql|pg_restore|pg_dump|mysql|mongosh?|redis-cli)\b(?=[^;&|\n]*(://|\s-h\s*|--host[= ]))(?![^;&|\n]*(://([^@/\s]*@)?|\s-h\s*|--host[= ])[\"']?(localhost|127\.0\.0\.1|\[::1\]))"), "Opens a database on another computer."),
        (re.compile(r"\b(prisma\s+(migrate\s+deploy|db\s+push)|sequelize\S*\s+db:migrate|drizzle-kit\s+(push|migrate))\b"), "Changes the database that the project is set to, which may be live."))


def projects():
    with database() as db:
        return set(setting(db, KEY, {}))


def on(db, project):
    return project in setting(db, KEY, {})


def configure(chosen, value, confirmed):
    """Local only. chosen is a list of projects, or None for all."""
    if confirmed is not True or type(value) is not bool or chosen is not None and (not isinstance(chosen, list) or any(not isinstance(item, str) for item in chosen)):
        raise ValueError("Confirm the change in ADM.")
    if value:
        host.require()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if chosen is None:
            chosen = [row["id"] for row in db.execute("SELECT id FROM projects")]
        saved = setting(db, KEY, {})
        for project in chosen:
            project_row(db, project)
            if value:
                saved.setdefault(project, {"since": time.time()})
            else:
                saved.pop(project, None)
        put_setting(db, KEY, saved)
    for project in chosen:
        host.audit(project, "always_allow", on=value, by="owner")
        if not value:
            stop(project)
    return status()


def stop(project):
    for job in host.jobs(200):
        if job.get("always") == project and job["state"] in host.LIVE:
            try:
                host.cancel_job(project, job["id"])
            except (ValueError, OSError):
                pass


def status():
    import json
    with database() as db:
        saved = setting(db, KEY, {})
        rows = [{"id": row["id"], "name": json.loads(row["config"])["name"], "on": row["id"] in saved, "since": saved.get(row["id"], {}).get("since")}
                for row in db.execute("SELECT id,config FROM projects")]
    return {"projects": sorted(rows, key=lambda row: row["name"].lower()), "host_access": host.status().get("enabled") is True}


def operations():
    """Everything of normal development. Releases, ADM itself and other AIs stay with the ordinary rules."""
    import adm_autopilot
    import adm_permissions as permissions
    return set(permissions.OPERATIONS) - adm_autopilot.OWNERS - permissions.CONSEQUENTIAL - {"read_project_keys", "update_project_environment"}


# ---- what still needs him ----


def pushes(command):
    """What a git push needs the owner for, or None. A push must say where it goes."""
    import adm_autopilot
    effects = []
    for found in adm_autopilot.PUSH.finditer(command):
        try:
            words = shlex.split(found[0])
        except ValueError:
            words = ["push", "$"]
        words = words[words.index("push") + 1:]
        plain = [word for word in words if not word.startswith("-")]
        if any(word in ("--all", "--mirror", "--tags", "--follow-tags") for word in words):
            effects.append("Pushes all branches or tags to GitHub, also main.")
            continue
        targets = [word.rsplit(":", 1)[-1].removeprefix("+").removeprefix("refs/heads/") for word in plain[1:]]
        if not targets or any(not re.fullmatch(r"[\w./-]+", target) or target in ("HEAD", "@") or target.startswith("refs/") for target in targets):
            raise ValueError("Name the remote and the branch, such as: git push origin adm/fix. ADM asks the owner only for main.")
        if MAIN & set(targets):
            effects.append("Pushes to main on GitHub.")
    return " ".join(dict.fromkeys(effects)) or None


def effect(command):
    import adm_autopilot
    found = [f"This is {name}." for pattern, name in adm_autopilot.NEVER if pattern.search(command)]
    found += [text for pattern, text in LIVE if pattern.search(command)]
    return " ".join([*found, *filter(None, [pushes(command)])]) or None


def hold(what):
    """One request for everything, with a reason. A single call never opens its own."""
    raise ValueError(f"This needs the owner: {what} Do not try another way. Collect everything of this kind, then call ask_owner once with the reason. Continue other work meanwhile.")


# ---- the project's own folders ----


def git(place, *words, **more):
    import adm_full
    return adm_full.git(place, *words, **more)


def belongs(place, project):
    """The checkout or worktree around a folder when it is this project's: the same GitHub repository, or a part of its local one."""
    import adm_full
    import adm_scoped
    with database() as db:
        repo = project_row(db, project)["repo"]
    try:
        top = git(place, "rev-parse", "--show-toplevel")
        top = pathlib.Path(top.stdout.decode().strip()).resolve() if not top.returncode else None
        if top is None or top == host.HOME or not host.within(top, host.HOME):
            return None
        own = pathlib.Path(repo) if pathlib.Path(repo).is_absolute() else None
        if own:
            common = git(top, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.decode().strip()
            return top if own.resolve() == top or common and pathlib.Path(common).resolve() == own.resolve() / ".git" else None
        found = [line.split()[1] for line in git(top, "remote", "-v").stdout.decode(errors="replace").splitlines() if len(line.split()) > 1]
        return top if adm_scoped.remote(repo) in map(adm_scoped.remote, found) else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def folders(project, command, place):
    """Where this command works, as far as that is this project's: its folder, and those it goes to."""
    import adm_chats
    named = [*adm_chats.CD.findall(command), *re.findall(r"\bgit\s+-C\s+(\"[^\"]+\"|'[^']+'|[^\s;&|)]+)", command)]
    found = []
    for item in [str(place), *named]:
        path = pathlib.Path(item.strip("\"'").replace("$HOME/", "~/")).expanduser()
        path = path if path.is_absolute() else pathlib.Path(place) / path
        if path.is_dir() and (top := belongs(path, project)) and top not in found:
            found.append(top)
    return found


# ---- syncing ----


def sync(project, folder, source, branch):
    """Bring a branch from GitHub or from a bundle into a checkout. Uncommitted work stays as it is. With a conflict nothing changes."""
    import adm_full
    import adm_logins
    place = pathlib.Path(folder).expanduser()
    top = belongs(place, project) if place.is_dir() else None
    if not top:
        raise ValueError("Choose a checkout of this project.")
    if not isinstance(branch, str) or not re.fullmatch(r"[\w./-]{1,200}", branch) or branch.startswith("-"):
        raise ValueError("Name the branch.")
    bundle = pathlib.Path(source).expanduser()
    if source.endswith(".bundle"):
        if not bundle.is_file():
            raise ValueError("The bundle is not there.")
        source = str(bundle.resolve())
    elif not re.fullmatch(r"[\w.-]{1,100}", source) or source.startswith("-"):
        raise ValueError("source is the name of a remote, such as origin, or the path of a bundle.")
    stopped = lambda why, files=(): {"synced": False, "why": why, "files": sorted(files)[:50], "next": "Nothing was changed. Tell the owner, and continue with other work."}
    run = lambda *words, env=None: adm_full.git(top, *words, env=env, timeout=600)
    fetched = run("fetch", "--no-tags", source, branch, env=adm_logins.environment(project, "git fetch"))
    if fetched.returncode:
        return stopped("Git could not fetch it: " + host.redact(fetched.stderr.decode(errors="replace").strip())[-400:])
    text = lambda *words: run(*words).stdout.decode(errors="replace").strip()
    before, new = text("rev-parse", "HEAD"), text("rev-parse", "FETCH_HEAD")
    if any((pathlib.Path(text("rev-parse", "--absolute-git-dir")) / name).exists() for name in ("MERGE_HEAD", "rebase-merge", "rebase-apply", "CHERRY_PICK_HEAD")):
        return stopped("An unfinished merge or rebase is open in this folder.")
    if not run("merge-base", "--is-ancestor", new, before).returncode:
        return {"synced": True, "commit": before, "changed": 0, "why": "Already up to date."}
    lines = lambda *words: {item for item in run(*words).stdout.decode(errors="replace").split("\0") if item}
    merged = run("merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", before, new)
    if merged.returncode:
        parts = merged.stdout.decode(errors="replace").split("\0")[1:]
        return stopped("The two versions changed the same lines." if merged.returncode == 1 else "Git could not compare the two versions.", [item for item in parts if item])
    coming = lines("diff", "--name-only", "--no-renames", "-z", before, merged.stdout.decode().split("\0")[0].strip())
    mine = lines("diff", "--name-only", "--no-renames", "-z", "HEAD") | lines("ls-files", "--others", "-z")
    clash = {item for item in mine for other in coming if item == other or item.startswith(other + "/") or other.startswith(item + "/")}
    if clash:
        return stopped("Your uncommitted work is in files that this sync would change.", clash)
    adm_full.keep_unsaved(project, [top])
    done = run("merge", "--no-edit", "--no-autostash", new)
    if done.returncode:  # Git refuses before it changes anything. A merge that stopped halfway is taken back.
        run("merge", "--abort")
        return stopped("Git refused: " + host.redact((done.stderr + done.stdout).decode(errors="replace").strip())[-400:])
    host.audit(project, "sync", folder=str(top), branch=branch, before=before, after=text("rev-parse", "HEAD"))
    return {"synced": True, "commit": text("rev-parse", "HEAD"), "before": before, "changed": len(coming), "uncommitted_files_kept": len(mine)}


# ---- the one request ----


def request_effect(project, commands, deletes):
    """What he reads before his yes. Everything that would fail anyway is refused before he is asked."""
    import adm_full
    if not isinstance(commands, list) or not isinstance(deletes, list) or not 1 <= len(commands) + len(deletes) <= 20 or any(not isinstance(item, str) or not item.strip() for item in [*commands, *deletes]):
        raise ValueError("Give 1 to 20 commands and paths to delete.")
    found = []
    for command in commands:
        host.check_command(command)
        what = " ".join(filter(None, [effect(command), adm_full.review(project, command, guarded=False)]))
        if not what:
            raise ValueError(f"This needs no approval, so run it with host_run: {command[:200]}")
        found.append(what)
    return " ".join(f"{number}. {what}" for number, what in enumerate([*found, *map(adm_full.loss, deletes)], 1))


def carry_out(project, commands, deletes, cwd):
    """After his yes, in order. The first failure ends it, so nothing builds on a step that did not work."""
    import adm_full
    results, token = [], ASKED.set(True)
    try:
        for command in commands:
            done = adm_full.run(project, command, cwd, 900)
            results.append({"command": command, "exit_code": done["exit_code"], "output": done["output"][-4000:]})
            if done["exit_code"]:
                return {"done": False, "results": results, "next": "This command failed, so the rest did not run."}
        for path in deletes:
            adm_full.loss(path)
            results.append({"deleted": path, **host.operate(project, "delete", path, None, False, False, "zip")})
    finally:
        ASKED.reset(token)
    return {"done": True, "results": results}
