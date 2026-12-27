"""Which chat or task uses what. Several work at the same time, and never on the same device, browser profile, terminal tab or folder.

The Claude app sends the calls of all its chats over the same connections, so ADM cannot see which chat a call comes from. ADM therefore gives each
chat a code, which the chat sends along with every call. It is a name, not a permission: what the owner allows holds for all his Claude chats.
Something belongs to the first one that uses it. Another waits a short while, and then hears who has it and what is free.
Builds are not here: ADM's build queue already runs one large build at a time and lets the others wait.
"""
import contextlib
import contextvars
import json
import os
import pathlib
import re
import secrets
import shlex
import time

import adm_host as host
from adm_store import ACTIVE, ROOT, database, put_setting, setting

KEY, HELD = "chats", "chats_held"
SEEN = 15 * 60  # Without a call for this long, a chat counts as gone.
LENT = 60 * 60  # A chat that works on keeps a thing this long after its last use of it.
UNSAVED = 4 * 3600  # A gone chat's folder with unsaved work.
WAIT = 20
CODE = re.compile(r"(\d{1,6}-[0-9a-f]{6})(?:\s+(.*))?", re.S)
NOW = contextvars.ContextVar("adm_chat", default=None)  # {"id", "chat"} of the call that runs: a chat, a task or another program.
_devices = {"at": -99, "rows": []}


class Busy(ValueError):
    pass


# ---- who ----


def load(db):
    return setting(db, KEY, {"last": 0, "chats": {}})


def new():
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = load(db)
        saved["last"] += 1
        code = f"{saved['last']}-{secrets.token_hex(3)}"
        chats = {key: row for key, row in saved["chats"].items() if time.time() - row["at"] < 7 * 86400}
        chats[code] = {"at": time.time(), "about": "", "project": None, "now": "", "task": None, "stopped": False}
        put_setting(db, KEY, {**saved, "chats": chats})
    return code


def get(code):
    with database() as db:
        return load(db)["chats"].get(code)


def update(code, **fields):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = load(db)
        if code in saved["chats"]:
            saved["chats"][code].update(fields)
            put_setting(db, KEY, saved)


def known(given):
    """The code in what a chat sent, or None. The words after it say what the chat is doing."""
    match = CODE.fullmatch(given.strip()) if isinstance(given, str) else None
    row = get(match[1]) if match else None
    if not row:
        return None
    if row["stopped"]:
        raise ValueError("The owner stopped this chat's work in ADM. Do nothing more here, and do not ask for another code. The owner can allow it again in ADM, on the Dashboard.")
    about = " ".join((match[2] or "").split())[:80]
    update(match[1], at=time.time(), **({"about": host.redact(about)} if about else {}))
    return match[1]


def introduce():
    code = new()
    return f"ADM tells your chats apart by a code. This chat's code is {code}. Repeat this call with chat=\"{code} <what you are doing, in a few words>\", and send it with every call to ADM."


def title(holder, chats=None, tasks=None):
    kind, _, name = holder.partition(":")
    if kind == "task":
        import adm_autopilot
        row = (tasks if tasks is not None else adm_autopilot.rows()).get(name)
        return f"the task “{row['goal'].splitlines()[0][:80]}” ({row['project_name']})" if row else "a task"
    if kind == "chat":
        row = (chats if chats is not None else {name: get(name) or {}}).get(name) or {}
        return f"Chat {name.split('-')[0]}" + (f" ({row['about']})" if row.get("about") else "")
    return {"chatgpt": "ChatGPT"}.get(name.split("/")[0], name.split("/")[0])


def place(holder):
    """A chat's own work folder, where it may also delete. A task has its own."""
    return host.HOME / "ADM-Jobs" / f"chat-{holder[5:]}" if (holder or "").startswith("chat:") else None


def over(name):
    """The chat of this work folder has not been here for a day."""
    with database() as db:
        chats = load(db)["chats"]
    return not any(name == place("chat:" + code).name and time.time() - row["at"] < 86400 for code, row in chats.items())


def me():
    return (NOW.get() or {}).get("id")


# ---- what a call needs ----

# Every other operation may change what is on the screen.
LOOKS = {"control_browser": {"status", "screenshot", "console", "network", "downloads", "inspect"}, "control_device": {"screenshot", "status", "logs"},
         "qa_scenarios": {"status", "steps", "evidence", "picture"}, "host_shell": {"list", "read"}, "native_terminal": {"status", "list", "read"}}
LAB = {"run_device_lab", "run_device_diagnostic", "remove_test_media", "compare_device_network", "control_device_video", "stop_runtime_monitor"}
WORKSPACE = {"write_project_file", "delete_project_files", "restore_project_files", "prepare_project_workspace"}
COMMANDS = {"host_run", "host_job_start", "dev_run", "dev_job_start", "host_shell", "native_terminal", "control_project_shell", "open_project_shell"}
CANCEL = {"host_job_cancel", "dev_job_cancel", "cancel_build"}
# One command that only reads.
READS = re.compile(r"\s*(ls|cat|head|tail|grep|rg|wc|pwd|which|stat|du|file|tree|git(\s+-C\s+\S+)?\s+(status|log|diff|show|rev-parse|ls-files|worktree\s+list))\b[^;&>`$()\n]*")
CD = re.compile(r"(?:^|[;&|(\n])\s*cd\s+(\"[^\"]+\"|'[^']+'|[^\s;&|)]+)")
SERIAL = re.compile(r"\b(emulator-\d{4,5})\b")
# Folders can have such a number in their name too. Inside a path it is a device only in the simulators' own folder.
UDID = re.compile(r"(?:(?<=Devices/)|(?<![\w/-]))([0-9A-F]{8}-(?:[0-9A-F]{4}-){3}[0-9A-F]{12}|[0-9A-F]{8}-[0-9A-F]{16})\b", re.I)
NAMED = re.compile(r"(?:\badb\s+(?:-[deH]\s+\S*\s*)*-s\s+|\bANDROID_SERIAL=|--(?:device|udid|serial)[= ]\s*)[\"']?([A-Za-z0-9._:-]+)")
AVD = re.compile(r"\bemulator\b[^;&|\n]*?\s(?:-avd\s+|@)[\"']?([A-Za-z0-9._-]+)")
# These act on whatever device is connected.
USES = re.compile(r"\badb\b(?!\s+(devices|version|start-server|help)\b)|\bsimctl\s+(?!list|help)|\bmaestro\b|\bappium\b|\bconnected\w*AndroidTest\b|\binstall(Debug|Release)\b"
                  r"|\brun[-:](android|ios)\b|\bflutter\s+(run|drive|install)\b")
EVERYTHING = re.compile(r"\b(pkill|killall)\b|\badb\s+kill-server\b|\bsimctl\s+(shutdown|erase|delete)\s+(all|unavailable)\b|\bgradlew?\s+--stop\b")


def device(value):
    """One name per device: an emulator has a name and a port that changes."""
    if not value.startswith("emulator-"):
        return value.upper() if UDID.fullmatch(value) else value
    if time.monotonic() - _devices["at"] > 15:
        import adm_devices
        from adm_worker import configured_env
        with contextlib.suppress(Exception):  # Without an answer the port itself is the name.
            _devices["rows"] = adm_devices.discover(configured_env())
        _devices["at"] = time.monotonic()
    return next((row["id"] for row in _devices["rows"] if row["serial"] == value), value)


def named(command, env=None):
    text = command + "".join(f"\nANDROID_SERIAL={value}" for key, value in (env or {}).items() if key == "ANDROID_SERIAL")
    found = [*SERIAL.findall(text), *UDID.findall(text), *NAMED.findall(text), *("avd:" + name for name in AVD.findall(text))]
    return list(dict.fromkeys(("device", device(value)) for value in found))


def folder(value, base=None):
    """The Git checkout around a path, or the folder itself. None for places that nobody can have to himself."""
    path = pathlib.Path(value).expanduser()
    path = pathlib.Path(os.path.realpath(path if path.is_absolute() else pathlib.Path(base or host.HOME) / path))
    for up in (path, *path.parents):
        if up == host.HOME or up in host.HOME.parents:
            break
        if (up / ".git").exists():
            path = up
            break
    import adm_sandbox
    shared = [*adm_sandbox.TEMPORARY, *(host.HOME / name for name in adm_sandbox.CACHES)]
    if path == host.HOME or path in host.HOME.parents or any(host.within(path, pathlib.Path(os.path.realpath(place))) for place in shared if not host.within(host.HOME, pathlib.Path(place))):
        return None
    return str(path)


def workplace(tool, project, given, full):
    if tool.startswith("dev_") or tool in ("open_project_shell", "control_project_shell"):
        import adm_files
        import adm_scoped
        with database() as db:
            places = [adm_files.directory(project), *map(pathlib.Path, adm_scoped.config(db, project)["folders"])]
        first = next((path for path in places if path.is_dir()), None)
        return str(pathlib.Path(first or host.HOME) / (given or ""))
    if given or not full:
        return given or str(host.HOME)
    import adm_full
    with database() as db:
        return str((adm_full.folders(db, project) or [host.HOME])[0])


def tab_folder(tool, project, session):
    with contextlib.suppress(Exception):
        import adm_native_terminal
        import adm_shell
        rows = adm_native_terminal.listing(project) if tool == "native_terminal" else adm_shell.request("list", {"project": project, "host": tool == "host_shell"})
        return next(row["cwd"] for row in rows if row["id"] == session)
    return str(host.HOME)


def needs(tool, project, given, full=False):
    """[(kind, name)] that this call takes, and the same for what it only looks at or can do without."""
    operation, takes, looks = given.get("operation"), [], []
    chosen = looks if operation in LOOKS.get(tool, ()) else takes
    if tool == "control_browser" or tool == "qa_scenarios" and given.get("target") == "browser":
        import adm_full
        import adm_profiles
        with contextlib.suppress(ValueError):  # The tool itself explains what is wrong with the profile.
            chosen.append(("browser", adm_profiles.for_agent(project, adm_full.caller(), given.get("profile"))))
    elif tool in ("control_device", "manage_devices", "install_ios_app", "start_iphone_monitor", "qa_scenarios", "capture_ota_baseline"):
        chosen += [("device", device(value)) for value in (given.get("device") or given.get("target") or given.get("serial"),) if isinstance(value, str)]
    elif tool == "run_physical_devices":
        takes += [("device", device(value)) for value in given.get("serials") or [] if isinstance(value, str)]
    elif tool in LAB:
        with database() as db:
            pair = setting(db, "device_lab:" + project, None) or {}
        roles = {given.get("role"), *(step.get("role") for step in given.get("steps") or [] if isinstance(step, dict))} & set(pair) or set(pair)
        takes += [("device", "avd:" + pair[role]["avd"] if pair[role]["avd"] else pair[role]["serial"]) for role in sorted(roles)]
    elif tool in WORKSPACE:
        import adm_files
        takes.append(("folder", str(adm_files.directory(project))))
    elif tool == "sync_checkout":
        takes += [("folder", place) for place in [folder(str(given.get("folder") or ""))] if place]
    elif tool in ("host_write", "host_file_operation"):
        places = [given.get("path") if tool == "host_write" or operation not in ("hash", "copy", "archive", "extract") else None, given.get("destination")]
        takes += [("folder", place) for place in map(folder, filter(None, places)) if place]
    elif tool in COMMANDS:
        if given.get("session"):
            chosen.append(("tab", given["session"]))
        command = given.get("command") or (given.get("text") if operation == "command" else None) or ""
        takes += named(command, given.get("env"))
        if chosen is takes:
            base = tab_folder(tool, project, given["session"]) if given.get("session") and not given.get("cwd") else workplace(tool, project, given.get("cwd"), full)
            if not READS.fullmatch(command):
                import adm_full
                plain = full and adm_full.program(command, host.environment())
                places = [] if plain and plain[1] not in ("xcodebuild", "swift", "docker") else [folder(base), *(folder(place.strip("\"'"), base) for place in CD.findall(command))]
                # In the full terminal macOS itself keeps a command out of other chats' folders, so it can run there and only read.
                (looks if full and not plain else takes).extend(("folder", place) for place in dict.fromkeys(filter(None, places)))
    return takes, looks


# ---- first come, first served ----


def same(one, two):
    (kind, name), (other, theirs) = one, two
    if kind != other:
        return False
    if kind != "folder":
        return name == theirs
    return host.within(pathlib.Path(name), pathlib.Path(theirs)) or host.within(pathlib.Path(theirs), pathlib.Path(name))


def split(key):
    kind, _, name = key.partition(":")
    return kind, name


def running():
    """{who: what its running commands use}. Jobs of the build queue count for everything that their chat has."""
    found = {}
    for job in host.jobs(200):
        if job.get("by") and job["state"] in host.LIVE:
            found.setdefault(job["by"], set()).update(job.get("uses", []))
    with database() as db:
        for row in db.execute(f"SELECT request FROM jobs WHERE state IN {ACTIVE}"):
            if by := json.loads(row["request"]).get("_authorization", {}).get("actor", {}).get("by"):
                found.setdefault(by, set()).add("*")
    return found


def unsaved(path):
    import adm_full
    with contextlib.suppress(Exception):
        found = adm_full.git(path, "status", "--porcelain")
        return found.returncode == 0 and bool(found.stdout.strip())
    return False


def alive(key, claim, seen, tasks, busy, now):
    kind, holder = split(key)[0], claim["by"]
    if key in busy.get(holder, ()) or "*" in busy.get(holder, ()):
        return True
    since = now - claim["at"]
    if holder.startswith("task:"):
        state = tasks.get(holder[5:], {}).get("state")
        if state not in ("queued", "running", "waiting", "paused"):
            return False
        if kind == "folder":
            return True  # Until the task is over, also while it is paused.
    if since < SEEN or since < LENT and now - seen.get(holder, 0) < SEEN:
        return True
    return kind == "folder" and since < UNSAVED and unsaved(split(key)[1])


def held():
    """Everything that belongs to someone now."""
    import adm_autopilot
    with database() as db:
        claims, chats = setting(db, HELD, {}), load(db)["chats"]
    if not claims:
        return {}
    tasks, busy, now = adm_autopilot.rows(), running(), time.time()
    seen = {**{"chat:" + code: row["at"] for code, row in chats.items()}, **{"task:" + key: row.get("heard", 0) for key, row in tasks.items()}}
    return {key: claim for key, claim in claims.items() if alive(key, claim, seen, tasks, busy, now)}


def claim(holder, project, takes, looks):
    """Take everything, or nothing and return who has it."""
    found = held()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved, now = setting(db, HELD, {}), time.time()
        # Something that someone took a moment ago is in saved and not in found.
        theirs = {key: row for key, row in saved.items() if row["by"] != holder and (key in found or now - row["at"] < SEEN)}
        for want in takes:
            for key, row in theirs.items():
                if same(want, split(key)):
                    return want, row
        kept = {key: row for key, row in saved.items() if key in found or now - row["at"] < SEEN}
        for want in [*takes, *(want for want in looks if want[0] == "folder" and not any(same(want, split(key)) for key in theirs))]:
            kept[":".join(want)] = {"by": holder, "at": now, "project": project}
        for want in looks:
            key = ":".join(want)
            if kept.get(key, {}).get("by") == holder:
                kept[key]["at"] = now
        if kept != saved:
            put_setting(db, HELD, kept)
    return None


def label(want):
    kind, name = want
    if kind == "device":
        return "The device " + name.removeprefix("avd:")
    if kind == "browser":
        import adm_profiles
        with contextlib.suppress(ValueError):
            return f"The browser profile “{adm_profiles.get(name)['name']}”"
        return "The browser profile"
    return f"The folder {name}" if kind == "folder" else "This terminal tab"


def copy(name):
    mine = place(me())
    return f"Or work in your own copy: git -C {shlex.quote(str(name))} worktree add {f'{mine}/<name>' if mine else '<folder of your task>/work/<name>'} -b adm/<name>."


def others(want, project):
    """What the second chat can use in its place."""
    kind, name = want
    with contextlib.suppress(Exception):
        taken = {split(key) for key, row in held().items() if row["by"] != me()}
        if kind == "device":
            import adm_devices
            with database() as db:
                free = [item for item in setting(db, adm_devices.KEY + project, {}).get("devices", []) if ("device", device(item)) not in taken]
            return f" Free now: {', '.join(free)}." if free else ""
        if kind == "browser":
            import adm_profiles
            free = [item["name"] for item in adm_profiles.every()["profiles"] if item["project"] == project and item["who"] in ("agents", "claude") and ("browser", item["id"]) not in taken]
            return f" Free now: {', '.join(free)}." if free else ""
        if kind == "folder" and (pathlib.Path(name) / ".git").exists():
            return " " + copy(name)
    return ""


def guard(project, tool, arguments, full=False):
    """Before a tool runs, and before an approval is used up."""
    holder = me()
    if not holder:
        return
    if tool in CANCEL:
        return own(tool, arguments.get("job"), holder)
    with database() as db:
        before = {key for key, row in setting(db, HELD, {}).items() if row["by"] == holder}
    takes, looks = needs(tool, project, arguments, full)
    command = arguments.get("command") or arguments.get("text") or ""
    if tool in COMMANDS and command:
        rest = [(key, row) for key, row in held().items() if row["by"] != holder and key.startswith("device:")] if USES.search(command) or EVERYTHING.search(command) else []
        if EVERYTHING.search(command) and (rest or any(by != holder for by in running())):
            raise Busy("This would also stop what other chats use. End your own commands with host_job_cancel, and name one device.")
        if rest and not any(kind == "device" for kind, _ in takes):
            raise Busy(f"Name the device, for example adb -s <serial>. {label(split(rest[0][0]))} belongs to {title(rest[0][1]['by'])}.")
    until = time.monotonic() + WAIT
    while found := claim(holder, project, takes, looks):
        if time.monotonic() >= until:
            want, row = found
            raise Busy(f"{label(want)} is in use by {title(row['by'])}. ADM waited {WAIT} seconds.{others(want, project)} "
                       "Use something else, or do other work and repeat this call later: it waits again. Do not look for a way around it.")
        time.sleep(.5)
    row = NOW.get()
    row["uses"] = [":".join(want) for want in [*takes, *looks]]
    row["new"] = [key for key in row["uses"] if key not in before]


def not_run():
    """The call waits for the owner or was refused, so what it took a moment ago is free again."""
    row = NOW.get() or {}
    if new := row.pop("new", None):
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            put_setting(db, HELD, {key: value for key, value in setting(db, HELD, {}).items() if key not in new or value["by"] != row["id"]})


def own(tool, job, holder):
    if tool == "cancel_build":
        with database() as db:
            row = db.execute("SELECT request FROM jobs WHERE id=?", (job,)).fetchone()
        by = json.loads(row["request"]).get("_authorization", {}).get("actor", {}).get("by") if row else None
    else:
        by = host.job(job, limit=1).get("by")
    if by and by != holder and not gone(by):
        raise Busy(f"This belongs to {title(by)}. Only that one or the owner stops it.")


def gone(holder):
    kind, _, name = holder.partition(":")
    if kind == "task":
        import adm_autopilot
        return adm_autopilot.rows().get(name, {}).get("state") not in ("running", "waiting")
    return kind == "chat" and time.time() - (get(name) or {"at": 0})["at"] > SEEN


def marks(command):
    """For the record of a command: who started it, and what belongs to him for as long as it runs. A started emulator stays on, so it does not count."""
    row = NOW.get()
    return {"by": row["id"], "uses": [] if AVD.search(command) else row.get("uses", [])} if row and row.get("id") else {}


def closed(holder):
    """Folders that a command of this chat or task may read and not change."""
    if not holder:
        return []
    import adm_autopilot
    mine = [name for kind, name in (split(key) for key, row in held().items() if row["by"] == holder) if kind == "folder"]
    theirs = [split(key)[1] for key, row in held().items() if row["by"] != holder and key.startswith("folder:")]
    theirs += [row["folder"] for key, row in adm_autopilot.rows().items() if row["state"] in adm_autopilot.OPEN and "task:" + key != holder]
    return [pathlib.Path(name) for name in dict.fromkeys(theirs) if name not in mine and os.path.exists(name)]


def release(holder, only=None):
    """only names kinds. Returns what is free again."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = setting(db, HELD, {})
        freed = [key for key, row in saved.items() if row["by"] == holder and (only is None or split(key)[0] in only)]
        if freed:
            put_setting(db, HELD, {key: row for key, row in saved.items() if key not in freed})
    return [label(split(key)) for key in freed]


# ---- what the owner sees ----


def overview():
    import adm_autopilot
    with database() as db:
        chats, names = load(db)["chats"], {row["id"]: json.loads(row["config"])["name"] for row in db.execute("SELECT id,config FROM projects")}
    tasks, now, claims, busy = adm_autopilot.rows(), time.time(), held(), running()
    jobs = [job for job in host.jobs(200) if job.get("by") and job["state"] in host.LIVE]
    wanted = {row["by"] for row in claims.values()} | set(busy) | {"task:" + key for key, row in tasks.items() if row["state"] == "running"}
    wanted |= {"chat:" + code for code, row in chats.items() if row["stopped"] or now - row["at"] < SEEN and not row["task"]}
    found = []
    for holder in wanted:
        kind, _, name = holder.partition(":")
        row = tasks.get(name, {}) if kind == "task" else chats.get(name, {}) if kind == "chat" else {}
        project = row.get("project") or next((claim["project"] for claim in claims.values() if claim["by"] == holder), None)
        text = title(holder, chats, tasks)
        found.append({"id": holder, "kind": kind, "title": text[0].upper() + text[1:], "project": project, "project_name": names.get(project, ""), "now": row.get("now", ""),
                      "at": row.get("heard") or row.get("at"), "stopped": row.get("stopped", False),
                      "chat": f"Chat {row['chat'].split('-')[0]}" if kind == "task" and row.get("chat") else "",
                      "uses": sorted(label(split(key)) for key, claim in claims.items() if claim["by"] == holder),
                      "commands": [job["name"] or job["command"][:120] for job in jobs if job["by"] == holder]})
    return sorted(found, key=lambda item: (item["stopped"], item["kind"] != "task", -(item["at"] or 0)))


def stop(holder, confirmed):
    """Local only: end what this chat runs and free what it uses. Its next call is refused until the owner allows it again."""
    if confirmed is not True or not isinstance(holder, str):
        raise ValueError("Confirm this in ADM.")
    kind, _, name = holder.partition(":")
    if kind == "task":
        import adm_autopilot
        return adm_autopilot.stop(name)
    if kind == "chat":
        update(name, stopped=True, task=None)
    with database() as db:
        for row in db.execute(f"SELECT id,request FROM jobs WHERE state IN {ACTIVE}").fetchall():
            if json.loads(row["request"]).get("_authorization", {}).get("actor", {}).get("by") == holder:
                db.execute("""UPDATE jobs SET cancel=1,finished=CASE WHEN state='queued' THEN ? ELSE finished END,state=CASE WHEN state='queued' THEN 'cancelled' ELSE state END
                              WHERE id=? AND state IN ('queued','running')""", (time.time(), row["id"]))
        tabs = [(row["project"], split(key)[1]) for key, row in setting(db, HELD, {}).items() if row["by"] == holder and key.startswith("tab:")]
    for job in host.jobs(200):
        if job.get("by") == holder and job["state"] in host.LIVE:
            with contextlib.suppress(ValueError, OSError):
                host.cancel_job(job["project"], job["id"])
    import adm_shell
    for project, tab in tabs:
        with contextlib.suppress(Exception):
            adm_shell.request("close", {"project": project, "host": True, "id": tab})
    release(holder)
    host.audit("owner", "chat_stopped", chat=holder)
    return None


def allow(holder, confirmed):
    """Local only."""
    if confirmed is not True:
        raise ValueError("Confirm this in ADM.")
    update(holder.removeprefix("chat:"), stopped=False)
    host.audit("owner", "chat_allowed", chat=holder)
