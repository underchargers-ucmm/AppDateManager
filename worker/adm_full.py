"""The full terminal: any command in any folder for Claude and ChatGPT, without an approval for each one. Only the owner turns it on, in the ADM app.

It uses the host terminal's tools, tabs and jobs. This module adds who may use it, what still needs the owner, and what survives a restart.
Deleting works in the project's folders, temporary folders and tool caches. adm_sandbox.full_profile() enforces that, not the text of a command.
A few tools cannot run under that protection. They run without it, only as a plain command, and every one is in the activity record.
"""
import contextlib
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import time
import uuid

import adm_always as always
import adm_autopilot as autopilot
import adm_caller
import adm_chats as chats
import adm_host as host
import adm_resources as resources
import adm_sandbox as sandbox
import adm_scoped as scoped
from adm_store import ROOT, database, project_row, put_setting, setting

KEY = "full_terminal"
DEFAULT = {"enabled": False, "revision": 0, "folders": {}, "open": False}  # open: the owner has also let ChatGPT in, and both may read key files.
EMULATOR_GIB = resources.BUILD_GIB  # Less free disk than this, and emulators do not start by themselves.
SETTLE = 20
_identity, _tunnel = {}, {}

# ---- the owner's switch ----


def config(db):
    return {**DEFAULT, **setting(db, KEY, {})}


def enabled():
    with database() as db:
        return config(db)["enabled"] and host.setting(db, host.KEY, {}).get("enabled") is True


def opened():
    with database() as db:
        value = config(db)
    return value["enabled"] and value["open"] and not autopilot.mine()


def tunnel():
    """ChatGPT reaches ADM through the tunnel. Only long tasks wait for it."""
    if time.monotonic() - _tunnel.get("at", -9) > 2:
        _tunnel.update(at=time.monotonic(), running=adm_caller.tunnel_running())
    return _tunnel["running"]


def require(db):
    """A job that the owner started has the full terminal for as long as it runs."""
    if always.NOW.get():  # Checked for this call: the Claude app itself, so a tunnel beside it changes nothing.
        return host.require(db)
    host.require(db)
    if autopilot.mine():
        if tunnel():
            raise ValueError("The tunnel to ChatGPT is running, so this task is blocked. The owner can turn the tunnel off in Settings, AI access.")
    elif not config(db)["enabled"]:
        raise ValueError("The full terminal is off. Only the owner can turn it on, in ADM.")


def set_tunnel(on, confirmed):
    """Local only."""
    if confirmed is not True or type(on) is not bool:
        raise ValueError("Confirm the tunnel change in ADM.")
    host.set_tunnel(on)
    until = time.monotonic() + 15
    while not on and adm_caller.tunnel_running() and time.monotonic() < until:
        time.sleep(.5)
    _tunnel.clear()
    if not on and tunnel():
        raise ValueError("The tunnel is still running. Something else started it.")
    return status()


def caller():
    """Who is behind this process. A clear answer holds while the same program is its parent. An unknown one is looked at again at the next call."""
    if autopilot.mine():
        return "claude"  # attach() has checked that ADM itself started it.
    parent = os.getppid()
    if _identity.get("parent") != parent or _identity["name"] == "unknown":
        _identity.update(parent=parent, name=adm_caller.identify())
    return _identity["name"]


def available():
    """Claude, and ChatGPT when the owner let it in too. It connects through the tunnel. Anything unclear counts as unknown, and gets nothing."""
    if always.NOW.get():
        return True
    if autopilot.mine():
        return not tunnel()
    return enabled() and (caller() == "claude" or caller() == "tunnel" and opened())


def folders(db, project):
    """Where this project's files may be deleted: its verified agent terminal folders, and those the owner added."""
    chosen = [*scoped.config(db, project)["folders"], *config(db)["folders"].get(project, [])]
    if autopilot.mine() or always.NOW.get() == project:  # Git replaces its own files, so without the project's checkout a task could not even commit.
        chosen.append(checkout(db, project))
    return [path for path in dict.fromkeys(map(pathlib.Path, filter(None, chosen))) if path.is_dir() and path.resolve() == path]


def checkout(db, project):
    """The project's own local Git folder, or "" when ADM fetches it from a server."""
    place = pathlib.Path(project_row(db, project)["repo"])
    return str(place.resolve()) if place.is_absolute() and (place / ".git").exists() and place.resolve() != host.HOME and host.within(place, host.HOME) else ""


def own(project):
    return [path for path in (ROOT / "development" / project,) if path.is_dir()]


def status():
    with database() as db:
        value = config(db)
        projects = [{"id": row["id"], "name": json.loads(row["config"])["name"], "folders": [str(p) for p in folders(db, row["id"])],
                     "added": value["folders"].get(row["id"], [])} for row in db.execute("SELECT id,config FROM projects")]
    return {**value, "host_access": host.status().get("enabled") is True, "projects": sorted(projects, key=lambda row: row["name"].lower()),
            "tunnel": tunnel(), "touch_id": touch_id(), "free_places": [*sandbox.TEMPORARY, *sandbox.PACKAGES, *("~/" + name for name in sandbox.CACHES)],
            "unprotected_tools": sorted(TOOLS), "jobs": [row for row in host.jobs(100) if row.get("full") or row["state"] == "lost" and not row.get("scoped")][:40]}


def folder(value):
    path = scoped.folder(value)
    if host.protected_root(pathlib.Path(path)):
        raise ValueError("Choose the project's own folder, not a whole standard folder.")
    return path


def configure(on, chosen, revision, confirmed):
    """Local only. Turning it off stops everything it started."""
    if confirmed is not True or type(on) is not bool or not isinstance(chosen, dict):
        raise ValueError("Review and confirm the full terminal in ADM.")
    chosen = {project: sorted({folder(item) for item in places}) for project, places in chosen.items() if places}
    if on:
        host.require()
        if sandbox.sys.platform == "win32":
            raise ValueError(sandbox.NOT_ON_WINDOWS)
        if sandbox.sys.platform == "darwin":
            sandbox.require("open")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = config(db)
        if current["revision"] != revision:
            raise ValueError("The full terminal settings changed. Reload them before saving.")
        known = {row["id"] for row in db.execute("SELECT id FROM projects")}
        if not set(chosen) <= known:
            raise ValueError("Choose folders of an existing project.")
        put_setting(db, KEY, {"enabled": on, "revision": revision + 1, "folders": chosen, "open": on, "changed": time.time()})
    host.audit("owner", "full_terminal", enabled=on, folders=chosen)
    if not on:
        stop_all()
    return status()


def stop_all():
    for row in host.jobs(200):
        if row.get("full") and not row.get("always") and row["state"] in host.LIVE:
            with contextlib.suppress(ValueError, OSError):
                host.cancel_job("owner", row["id"])


# ---- what still needs the owner ----

TOOLS = {"xcodebuild", "swift", "docker", "emulator", "brew", "sudo", "open"}
PLACES = ("/usr/bin", "/opt/homebrew", "/usr/local", "/Applications")
APPS = {"Simulator", "Xcode", "Docker", "Android Studio", "Google Chrome"}
PLAIN = re.compile(r"[;&|<>`$(){}*?\[\]\n\\]")  # A plain command: one program and its values, nothing for a shell to do.
NEVER_ROOT = {"rm", "rmdir", "unlink", "srm", "dd", "find", "diskutil", "newfs_apfs", "sh", "bash", "zsh", "env", "python", "python3", "perl", "ruby", "node",
              "osascript", "tee", "xargs", "mv", "-s", "-i", "-u", "-e"}
# These delete or publish through another program, where file protection cannot see it.
ASK = ((re.compile(r"(^|[;&|(\n]\s*)(\S*/)?stripe\s|\bapi\.stripe\.com"), "May charge or refund money."),
       (re.compile(r"\bemulator\b.*\s-wipe-data\b"), "Erases everything on the emulator, with its signed-in accounts."),
       (re.compile(r"\bsimctl\s+(erase|delete)\b"), "Deletes simulator data, with its signed-in accounts."),
       (re.compile(r"\bavdmanager\s+delete\b"), "Deletes an emulator, with its signed-in accounts."),
       (re.compile(r"\bdocker\b.*\b(prune|rm|rmi|down\s+(-v|--volumes))\b"), "Deletes Docker data."),
       (re.compile(r"\bdocker\b.*(\s-v|--volume|--mount|--privileged)"), "Gives a Docker container direct access to folders on this Mac, without delete protection."),
       (re.compile(r"\bgit\b.*\bpush\b.*(\s-f\b|--force|--mirror|--delete|\s\+\S)"), "Replaces or deletes a branch on GitHub."),
       (re.compile(r"\b(diskutil\s+(erase|partition|apfs\s+delete)|tmutil\s+delete)"), "Deletes a disk, a volume or a backup."))
DISCARD = re.compile(r"\bgit\b[^;&|\n]*\b(reset\s[^;&|\n]*--hard|clean\s+-\w*[fdx]|checkout\s+(-f\b|--force|--\s|\.)|restore\s|switch\s+(-f\b|--force|--discard)|stash\s+(drop|clear)|worktree\s+remove)")


def program(command, env):
    """(argv, name) when the command is one of the tools that cannot run protected, in its plain form. Otherwise None."""
    command = command.replace("$HOME/", "~/")
    if PLAIN.search(command):
        return None
    try:
        words = shlex.split(command)
    except ValueError:
        return None
    if words[:1] == ["exec"]:
        words = words[1:]
    words = [str(host.HOME / word[2:]) if word.startswith("~/") else word for word in words]
    if not words or os.path.basename(words[0]) not in TOOLS:
        return None
    found = shutil.which(words[0], path=env["PATH"])
    sdk = env.get("ANDROID_HOME")
    places = (*PLACES, *([os.path.realpath(sdk)] if sdk else []))
    if not found or not any(pathlib.Path(os.path.realpath(found)).is_relative_to(place) for place in places):
        return None
    return [found, *words[1:]], os.path.basename(words[0])


def touch_id():
    with contextlib.suppress(OSError):
        return bool(re.search(r"(?m)^\s*auth\s+sufficient\s+pam_tid\.so", pathlib.Path("/etc/pam.d/sudo_local").read_text()))
    return False


def checked(argv, name):
    """Rules for the tools that run without protection."""
    if name == "open" and not (len(argv) == 3 and argv[1] == "-a" and argv[2] in APPS):
        raise ValueError("open only starts an app here: open -a " + ", ".join(sorted(APPS)))
    if name == "sudo":
        words = [os.path.basename(word) for word in argv[1:]]
        if not words or words[0] in NEVER_ROOT or words[0].startswith("-") or "=" in words[0]:
            raise ValueError("sudo runs one named program here, never a shell, a script or a delete. Ask the owner to run anything else.")
        if autopilot.mine():
            autopilot.refuse("sudo is never part of a job.")
        if not touch_id():
            raise ValueError("Touch ID for sudo is not set up on this Mac, so sudo is refused. ADM never takes a password.")
        return [argv[0], "-k", *argv[1:]]  # -k: ask every time, and ignore an earlier answer.
    return argv


def review(project, command, guarded=True):
    """None when the command may start now, or the effect that the owner must approve first. Discarding unsaved work is refused."""
    if autopilot.mine():
        autopilot.review(command)
    if DISCARD.search(command):
        with database() as db:
            places = [*folders(db, project), *own(project), *(always.folders(project, command, host.HOME) if always.NOW.get() else [])]
        for repo in filter(None, map(repository, places)):
            if changes(repo):
                raise ValueError(f"{repo} has unsaved work that this command could discard. Commit it first.")
    found = next((effect for pattern, effect in ASK if pattern.search(command)), None)
    if guarded and always.NOW.get():
        import adm_policy
        with database() as db:  # Trusted Agent Mode leaves only payments to the owner.
            covered = adm_policy.all_on(db) and adm_policy.opened(db, "host_run", "host_terminal", {"command": command})
        if not covered and (what := " ".join(filter(None, [always.effect(command), found]))):
            always.hold(what)
    if guarded and caller() == "tunnel":  # What Claude asks for under Always allow, ChatGPT asks for as well.
        return " ".join(filter(None, [always.effect(command), found])) or None
    return found


# ---- unsaved work ----


def git(repo, *argv, env=None, timeout=60):
    # A repository can name its own programs, so Git runs guarded here too.
    return subprocess.run(sandbox.guarded(["git", "-c", "core.fsmonitor=false", "-C", str(repo), *argv]), stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=timeout, env={**host.environment(), "GIT_OPTIONAL_LOCKS": "0", **(env or {})})


def repository(place):
    found = git(place, "rev-parse", "--show-toplevel")
    return pathlib.Path(found.stdout.decode().strip()) if not found.returncode else None


def changes(repo):
    """Lines of git status, plus one when commits exist only on this Mac."""
    result = git(repo, "status", "--porcelain", "--untracked-files=normal")
    if result.returncode:
        raise ValueError(f"Git could not read {repo}, so ADM cannot tell whether it has unsaved work.")
    lines = result.stdout.decode(errors="replace").splitlines()
    local = git(repo, "rev-list", "--count", "--branches", "--not", "--remotes").stdout.strip()
    return lines + ([f"{int(local)} commits that are on no remote"] if local.isdigit() and int(local) else [])


def keep_unsaved(project, more=()):
    """Copy uncommitted work and unpushed commits into ADM's private state before a command runs. Ignored files are not included."""
    with database() as db:
        places = [*folders(db, project), *own(project), *more]
    notes = []
    for repo in dict.fromkeys(filter(None, map(repository, places))):
        index = None
        try:
            if not changes(repo):
                continue
            index = pathlib.Path(git(repo, "rev-parse", "--absolute-git-dir").stdout.decode().strip()) / f"adm-index-{uuid.uuid4().hex}"
            real = index.with_name("index")
            if real.exists():
                shutil.copyfile(real, index)
            who = {"GIT_INDEX_FILE": str(index), **{f"GIT_{role}_{part}": value for role in ("AUTHOR", "COMMITTER") for part, value in (("NAME", "ADM"), ("EMAIL", "adm@localhost"))}}
            added = git(repo, "add", "-A", env=who)
            tree = git(repo, "write-tree", env=who).stdout.decode().strip()
            head = git(repo, "rev-parse", "--verify", "-q", "HEAD").stdout.decode().strip()
            store = ROOT / "unsaved" / hashlib.sha256(str(repo).encode()).hexdigest()[:12]
            mark = f"{head}-{tree}"
            if added.returncode or not tree:
                raise ValueError
            if (store / "last").is_file() and (store / "last").read_text() == mark:
                continue
            commit = git(repo, "commit-tree", tree, *(["-p", head] if head else []), "-m", "Unsaved work kept by ADM", env=who).stdout.decode().strip()
            git(repo, "update-ref", "refs/adm/unsaved", commit)
            bundle = git(repo, "bundle", "create", "-", "refs/adm/unsaved", "--branches", "--not", "--remotes")
            if bundle.returncode or not bundle.stdout:
                raise ValueError
            store.mkdir(parents=True, exist_ok=True, mode=0o700)
            (store / "place").write_text(str(repo))
            (store / (time.strftime("%Y%m%d-%H%M%S") + ".bundle")).write_bytes(bundle.stdout)
            (store / "last").write_text(mark)
            for old in sorted(store.glob("*.bundle"))[:-20]:
                old.unlink()
        except (OSError, ValueError, subprocess.SubprocessError):
            notes.append(f"ADM could not copy the unsaved work in {repo} first.")
        finally:
            if index:
                index.unlink(missing_ok=True)
    return notes


# ---- commands ----


def start(project, command, cwd=None, name="", shell_name="zsh", env=None, timeout=7 * 86400, *, needs_gib=0, keep=False, stdin=None):
    """keep is the owner's mark: start it again when a restart of the Mac ends it."""
    host.check_command(command)
    job = autopilot.mine()
    with database() as db:
        require(db)
        places = folders(db, project)
    own_work = job if job and chats.me() in (None, "task:" + job["id"]) else None  # Another chat may use the full terminal of a task, and not its folder.
    mine = pathlib.Path(own_work["folder"]) if own_work else chats.place(chats.me())
    if mine:
        mine.mkdir(parents=True, mode=0o700, exist_ok=True)
    if job:
        if own_work:
            env = {**(env or {}), "TMPDIR": job["folder"] + "/tmp"}
            os.makedirs(env["TMPDIR"], mode=0o700, exist_ok=True)
        if job.get("until"):
            timeout = max(1, min(timeout, int(job["until"] - time.time())))  # Ends with the owner's time, also when ADM's worker does not run.
    place = pathlib.Path(cwd).expanduser() if cwd else (places or [host.HOME])[0]
    if not place.is_absolute() or not place.is_dir() or host.within(place, ROOT) and not any(host.within(place, item) for item in own(project)):
        raise ValueError("Choose an existing folder outside ADM's private state.")
    more = always.folders(project, command, place) if always.NOW.get() else []
    places = [*dict.fromkeys([*places, *more])]
    variables = host.environment(env)
    plain = program(command, variables)
    if plain and env and {name for name in env if name in ("PATH", "HOME") or name.startswith("DYLD_")}:
        raise ValueError("This tool runs without protection, so it keeps the Mac's own program settings.")
    if not job:
        import adm_logins
        variables.update(adm_logins.environment(project, command))  # Not into env: that is saved with the command.
    argv = checked(*plain) if plain else sandbox.full([host.shell(shell_name), "-lc", command], [*places, *([mine] if mine else [])], own(project), autopilot.SIGN_INS if job else (), closed_ := chats.closed(chats.me()), keys=opened())
    notes = keep_unsaved(project, more)
    if not plain and (other := next((item for item in closed_ if host.within(place.resolve(), item)), None)):
        notes.append(f"Another chat or task uses {other}, so this command could read it and not change it. {chats.copy(other)}")
    marks = {"autopilot": job["id"]} if job else {"always": project} if always.NOW.get() else {}
    job = host.start_job(project, command, str(place), name, needs_gib=needs_gib, timeout=timeout, prepared=(argv, variables), stdin=stdin,
                         full=True, unprotected=plain is not None, raw=opened(), app={"claude": "claude", "tunnel": "chatgpt"}.get(caller(), ""), keep=keep is True, notes=notes, **marks)
    exact = host.job_dir() / (job["id"] + ".again")  # The record shows a redacted command, so the exact one is kept apart.
    exact.touch(mode=0o600)
    exact.write_text(json.dumps({"project": project, "command": command, "cwd": str(place), "name": name, "shell_name": shell_name, "env": env,
                                 "timeout": timeout, "needs_gib": needs_gib}))
    return job


def mark(identifier, keep):
    """The owner chooses which commands come back after a restart of the Mac."""
    row = host.job(identifier, limit=1)
    if type(keep) is not bool or not row.get("full"):
        raise ValueError("Choose a command of the full terminal.")
    host.update_job(identifier, keep=keep)
    return host.job(identifier, limit=1)


def run(project, command, cwd=None, timeout=120, shell_name="zsh", env=None, stdin=None):
    """Like host.run(), with the output live in ADM while it runs."""
    timeout = host.integer(timeout, 1, 900, "Timeout seconds")
    if resources.heavy_command(command):
        with database() as db:
            reason = resources.blocked(db)
        if reason:
            raise ValueError(reason)
    began = time.time()
    job = start(project, command, cwd, "", shell_name, env, timeout, stdin=stdin)
    while (row := host.job(job["id"], limit=1))["state"] in host.LIVE:
        time.sleep(.05)
    page = host.job(job["id"], max(0, row["output_size"] - host.OUTPUT))
    return {"exit_code": page.get("exit_code"), "timed_out": page["state"] == "timed_out", "duration": round(time.time() - began, 3), "cwd": page["cwd"],
            "truncated": page["offset"] > 0, "output": page["output"], "mode": "full", "job": job["id"], "unprotected": page["unprotected"], **advice(page)}


def advice(page):
    notes = list(page.get("notes", []))
    if page.get("exit_code") and "sandbox_apply" in page["output"]:
        notes.append("This tool cannot run inside delete protection. Run xcodebuild, swift, docker or brew as a plain command: no pipes, variables or &&.")
    elif page.get("exit_code") and "Operation not permitted" in page["output"]:
        notes.append("ADM's protection stopped part of this. To delete outside the project, use host_file_operation with operation delete: the owner sees the path, "
                     "the size and what is lost. Do not look for another way around it.")
    return {"notes": notes} if notes else {}


# ---- deleting outside the project ----


def loss(path):
    """What the owner reads before a delete. Refuses when it would take unsaved work along."""
    target = host.resolve(path, must_exist=True)
    size = 0.0
    with contextlib.suppress(OSError, ValueError, IndexError, subprocess.SubprocessError):
        size = int(subprocess.run(["du", "-sk", str(target)], capture_output=True, timeout=30).stdout.split()[0]) / 1024
    amount = f"{size / 1024:.1f} GB" if size >= 1024 else f"{size:.1f} MB"
    kinds = {"regenerable": "It can be downloaded or built again.", "emulator_data": "Emulator or simulator data, with signed-in accounts.",
             "protected": "Kept on purpose: releases, backups or settings.", "qa_evidence": "Test evidence."}
    kind = next((kinds[group] for _, group, place in resources.places() if group in kinds and host.within(target, place)), "ADM does not know what it is for.")
    found = []
    if target.is_dir() and not target.is_symlink():
        deadline = time.monotonic() + 20
        for here, names, files in os.walk(target):
            if time.monotonic() > deadline:
                raise ValueError(f"{target} is too large to check for unsaved work. Choose a smaller folder.")
            if ".git" in names or ".git" in files:
                found.append(pathlib.Path(here))
            names[:] = [name for name in names if name not in (".git", "node_modules")]
    inside = repository(target if target.is_dir() else target.parent)
    if inside and inside not in found and git(inside, "status", "--porcelain", "--untracked-files=all", "--", str(target)).stdout.strip():
        raise ValueError(f"{target} holds unsaved work of {inside}. It is not deleted.")
    for repo in found:
        if lost := changes(repo):
            raise ValueError(f"{repo} has unsaved work ({len(lost)} items). It is not deleted.")
    return f"Deletes {target}, {amount}. {kind}" + (f" Holds {len(found)} Git folders, all saved on a remote." if found else "")


# ---- after a restart ----


def again(identifier):
    """Start an ended command once more. The owner can do this for any command that ADM still knows in full."""
    row = host.job(identifier, limit=1)
    if row["state"] in host.LIVE:
        raise ValueError("This command is still running.")
    path = host.job_dir() / (identifier + ".again")
    if path.is_file():
        return start(**json.loads(path.read_text()), keep=row.get("keep") is True)
    if "[REDACTED]" in row["command"]:
        raise ValueError("ADM did not keep this command in full, because part of it looked like a secret. Start it by hand.")
    return start(row["project"], row["command"], row["cwd"], row["name"], timeout=row["timeout"], keep=row.get("keep", False))


def revive(stop):
    """Once after ADM starts: bring back what the owner marked "keep running" and a restart of the Mac ended. One at a time."""
    if not enabled():
        return
    rows = []
    for path in host.job_dir().glob("*.again"):
        with contextlib.suppress(ValueError, OSError):
            rows.append(host.job(path.stem, limit=1))
    for row in sorted(rows, key=lambda item: item["started"]):
        if stop.is_set() or not enabled():
            return
        if row.get("keep") is not True or row["state"] != "lost" or row.get("boot") == host.boot() or row.get("revived"):
            continue
        free = shutil.disk_usage(ROOT).free / resources.GIB
        try:
            if re.search(r"\bemulator\b", row["command"]) and free < EMULATOR_GIB:
                raise ValueError(f"Not started again: {free:.0f} GB is free, and emulators need {EMULATOR_GIB} GB.")
            new = again(row["id"])
        except (ValueError, OSError) as error:
            host.update_job(row["id"], revived="skipped", detail=str(error))
            host.audit(row["project"], "keep_running_skipped", job=row["id"], reason=str(error))
            continue
        host.update_job(row["id"], revived=new["id"], detail="Started again after a restart")
        until = time.monotonic() + SETTLE
        while time.monotonic() < until and not stop.wait(.2) and host.job(new["id"], limit=1)["state"] in host.LIVE:
            pass
