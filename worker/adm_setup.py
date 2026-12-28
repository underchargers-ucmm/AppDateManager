"""One-time setup for long tasks: everything a task needs, checked by ADM, with a button for what only the owner can do.

"ok" is checked, "todo" needs the owner, "unknown" cannot be checked from here and is proven by the rehearsal. extra items never hold a job back.
READY means: nothing is left to do, and a rehearsal job did every action without a macOS popup. A new ADM or macOS version needs a new rehearsal.
"""
import ctypes
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys

import adm_autopilot as autopilot
import adm_host as host
from adm_store import ROOT, database, project_row, put_setting, setting

KEY = "autopilot_setup"
PRIVACY = "x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension?Privacy_"
INSTALL = "curl -fsSL https://claude.ai/install.sh | bash"
OLDEST = (2, 1, 259)  # The first version with --permission-prompts none.
PROMPTS = ("UserNotificationCenter", "SecurityAgent", "CoreServicesUIAgent", "universalAccessAuthWarn")
UNREADABLE = "ADM could not read the names of the open windows"
GOAL = """This is ADM's rehearsal. Do each step once, quickly, and change nothing in the project. Save these as tasks, and mark a task done only when its result shows that it worked:
1. Run a shell command with host_run.
2. In a new folder inside the job's folder: git init, add a file and commit it. Then delete that folder.
3. List the project's files, and read one.
4. Reach the internet: fetch https://registry.npmjs.org/react/latest with curl.
5. If get_devices shows an Android emulator, or `emulator -list-avds` lists one: start one without wiping data, wait until it has booted, take a screenshot, open the project's app if it is installed, and shut it down.
6. If get_devices shows an iPhone simulator: start one with xcrun simctl, take a screenshot, and shut it down.
7. Save the screenshots in the job's folder.
Call job_blocked for a step that does not work. Then call job_finish."""


PLACES = {"full_disk": PRIVACY + "AllFiles", "accessibility": PRIVACY + "Accessibility", "screen": PRIVACY + "ScreenCapture", "automation": PRIVACY + "Automation",
          "local_network": PRIVACY + "LocalNetwork", "developer": PRIVACY + "DevTools", "credits": "https://claude.ai/settings/usage", "xcode": "macappstore://apps.apple.com/app/id497799835"}


def output(*argv, timeout=15, env=None):
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=timeout, env=env or host.environment())
    except (OSError, subprocess.SubprocessError):
        return None
    return done.returncode, done.stdout + done.stderr


def found(name):
    return shutil.which(name, path=host.environment()["PATH"])


def trusted(library, call):
    function = getattr(ctypes.CDLL(library), call)
    function.restype = ctypes.c_bool
    return function()


def full_disk():
    try:
        with open(pathlib.Path.home() / "Library/Application Support/com.apple.TCC/TCC.db", "rb"):
            return True
    except FileNotFoundError:
        return None
    except OSError:
        return False


def library(name):
    return ctypes.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")


def windows():
    """The programs that have a window on the screen now. Their names need no permission."""
    base, graphics, pointer = library("CoreFoundation"), library("CoreGraphics"), ctypes.c_void_p
    for call, result, arguments in ((graphics.CGWindowListCopyWindowInfo, pointer, [ctypes.c_uint32, ctypes.c_uint32]),
                                    (base.CFArrayGetCount, ctypes.c_long, [pointer]), (base.CFArrayGetValueAtIndex, pointer, [pointer, ctypes.c_long]),
                                    (base.CFDictionaryGetValue, pointer, [pointer, pointer]),
                                    (base.CFStringGetCString, ctypes.c_bool, [pointer, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]), (base.CFRelease, None, [pointer])):
        call.restype, call.argtypes = result, arguments
    listed = graphics.CGWindowListCopyWindowInfo(1, 0)  # 1: only what is on the screen.
    if not listed:
        raise ValueError("macOS gave no list of windows")
    try:
        key, names, text = pointer.in_dll(graphics, "kCGWindowOwnerName"), [], ctypes.create_string_buffer(1024)
        for index in range(base.CFArrayGetCount(listed)):
            name = base.CFDictionaryGetValue(base.CFArrayGetValueAtIndex(listed, index), key)
            if name and base.CFStringGetCString(name, text, len(text), 0x08000100):  # UTF-8.
                names.append(text.value.decode())
        return names
    finally:
        base.CFRelease(listed)


def popups():
    """macOS questions that are on the screen now. Only the names of the programs are read."""
    if sys.platform != "darwin":
        return []
    try:
        return sorted(set(windows()) & set(PROMPTS))
    except (OSError, ValueError, AttributeError):
        return [UNREADABLE]  # Not knowing is not the same as no question.


def signed_in(program):
    """(is it the owner's Claude plan, what to show)"""
    done = output(program, "auth", "status", env=autopilot.environment())
    try:
        value = json.loads(done[1]) if done else {}
    except ValueError:
        value = {}
    if not value.get("loggedIn"):
        return False, "Not signed in."
    if value.get("authMethod") not in ("claude.ai", "oauth_token"):
        return False, "Signed in with a key that is billed separately. Sign in with your Claude plan."
    return True, "Signed in with your Claude plan" + (f" ({value['subscriptionType']})." if isinstance(value.get("subscriptionType"), str) else ".")


def claude_code():
    """Only while the owner has turned Autopilot on."""
    program = autopilot.claude()
    version = re.search(r"\d+\.\d+\.\d+", (output(program, "--version") or (1, ""))[1]) if program else None
    new = version and tuple(map(int, version[0].split("."))) >= OLDEST
    yield "claude", "Claude", "Claude Code", "ok" if new else "todo", f"Version {version[0]}" + ("" if new else ", too old") if version else "Not installed.", "Install"
    ok, detail = signed_in(program) if program else (False, "Install Claude Code first.")
    yield "claude_login", "Claude", "Signed in with your Claude plan", "ok" if ok else "todo", detail, "Sign in"
    yield ("credits", "Claude", "Paid usage credits are off", "unknown", "ADM cannot see this switch. If it is on, ADM still stops a job as soon as Claude reports paid use.", "Open")


def connected():
    """Is a connection open that macOS confirms as the Claude app?"""
    import adm_caller
    try:
        table = adm_caller.processes()
        return any(adm_caller.identify(pid) == "claude" for pid, (_, command) in table.items()
                   if adm_caller.SERVER in command and adm_caller.program(command).lower().startswith("python"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def mac():
    """(id, group, title, status, detail, button)"""
    import adm_full
    import adm_worker as worker
    darwin = sys.platform == "darwin"
    access = host.status().get("enabled") is True
    yield "host", "ADM", "ADM may work on this " + ("Mac" if darwin else "computer"), "ok" if access else "todo", "" if access else "Owner host access is off.", "Turn on"
    tunnel = adm_full.tunnel()
    yield "tunnel", "ADM", "Tunnel to ChatGPT is off", "todo" if tunnel else "ok", "Tasks wait while it is on." if tunnel else "", "Turn off"
    login = worker.starts_at_login()
    yield "login", "ADM", "ADM starts by itself after you log in", "ok" if login else "todo", "" if login else "Without it, open ADM yourself after a restart.", "Turn on"
    if darwin:
        linked = connected()
        yield ("chat", "Claude", "Your Claude app is connected to ADM", "ok" if linked else "todo", "" if linked else "Open Claude on this Mac, open a chat and ask it something about ADM.", None)
    if autopilot.enabled():
        yield from claude_code()
    if darwin:
        disk = full_disk()
        yield "full_disk", "macOS", "Full Disk Access", {True: "ok", False: "todo", None: "unknown"}[disk], "Stops macOS from asking for each folder.", "Open"
        services = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        for name, title, call, where in (("accessibility", "Accessibility", "AXIsProcessTrusted", "Accessibility"),
                                         ("screen", "Screen Recording", "CGPreflightScreenCaptureAccess", "ScreenCapture")):
            yield name, "macOS", title, "ok" if trusted(services, call) else "extra", "ADM does not need it: screenshots come from the emulator, the simulator and the browser.", "Open"
        yield "automation", "macOS", "Automation", "extra", "Only for Terminal windows that you watch.", "Open"
        yield "local_network", "macOS", "Local Network", "unknown", "macOS asks when an app first uses it.", "Open"
        developer = output("/usr/sbin/DevToolsSecurity", "-status")
        on = bool(developer and "enabled" in developer[1])
        yield "developer", "macOS", "Developer Tools", "ok" if on else "extra", "" if on else "Needed only to attach a debugger.", "Open"
        xcode = output("/usr/bin/xcodebuild", "-version")
        yield "xcode", "Tools", "Xcode", "ok" if xcode and not xcode[0] else "todo", (xcode[1].splitlines() or [""])[0][:120] if xcode else "Not found.", "Open"
    from adm_android import tool
    from adm_worker import configured_env
    android = configured_env()  # The Android SDK is in no PATH.
    for name, title, extra in (("git", "Git", False), ("node", "Node.js", False), ("adb", "Android tools", False), ("emulator", "Android emulator", False), ("gh", "GitHub command", True), ("supabase", "Supabase command", True)):
        path = tool(android, name, required=False) if name in ("adb", "emulator") else found(name)
        yield "tool_" + name, "Tools", title, "ok" if path else "extra" if extra else "todo", path or "Not found.", None
    free = shutil.disk_usage(ROOT).free / 1024 ** 3
    yield "space", "Mac" if darwin else "ADM", "Free disk space", "ok" if free >= 15 else "todo", f"{free:.0f} GB free. Builds need {autopilot.FREE_GIB} GB.", None


def project_items(db, row):
    """What one project needs. Nothing here reads a secret, only whether it is there."""
    import adm_devices as devices
    name, saved = row["name"], setting(db, KEY, {}).get("projects", {}).get(row["id"], {})
    backend = saved.get("backend")
    yield "backend", name, "Which backend is it connected to?", "ok" if backend else "todo", {"test": "A test backend: AI may create test data.", "live": "The live one: AI only reads."}.get(
        backend, "Until you choose, AI only reads."), "choose"
    assigned = len(setting(db, devices.KEY + row["id"], {}).get("devices", []))
    if {"android", "ios"} & set(row.get("platforms") or []) or row["adapter"] in ("expo", "react-native", "android", "flutter"):
        yield "devices", name, "Test devices", "ok" if assigned else "todo", f"{assigned} assigned." if assigned else "Assign them in Testing, Devices.", None
    import adm_logins as logins
    for service in ("github", "supabase"):
        title = logins.SERVICES[service][0]
        needed = service == "github" and row["repo"].startswith("https://github.com/")
        ok, detail = logins.status(row["id"], service)
        if needed or not detail.startswith("No login"):
            yield service, name, f"{title} login", "ok" if ok else "todo", detail, "Use this account" if detail.startswith("Wrong") else None
        elif service == "supabase":
            yield service, name, "Supabase login", "extra", "Only for database commands that you or Claude run in the full terminal.", None
    sites = saved.get("sites")
    yield "sites", name, "Websites for AI", "ok" if sites else "extra", ", ".join(sites) if sites else "None yet.", None
    accounts = saved.get("accounts")
    yield "accounts", name, "Test accounts and login codes", "ok" if accounts else "todo", accounts or "Which accounts may AI use, and how do login codes arrive? No passwords here.", "write"


def status():
    items = [dict(zip(("id", "group", "title", "status", "detail", "button"), item)) for item in mac()]
    with database() as db:
        saved = setting(db, KEY, {})
        rows = [project_row(db, entry["id"]) for entry in db.execute("SELECT id FROM projects ORDER BY rowid").fetchall()]
    for row in rows:
        with database() as db:
            items += [{**dict(zip(("id", "group", "title", "status", "detail", "button"), item)), "project": row["id"]} for item in project_items(db, row)]
    rehearsal = saved.get("rehearsal", {})
    job = autopilot.rows().get(rehearsal.get("job"))
    proven = bool(job and rehearsed(job)) and rehearsal.get("version") == version()
    left = [item for item in items if item["status"] == "todo" and "project" not in item]
    return {"items": items, "projects": saved.get("projects", {}), "ready": proven and not left, "left": len(left),
            "rehearsal": {"job": job["id"], "state": job["state"], "passed": rehearsed(job), "problems": problems(job)} if job else None}


def version():
    import adm_worker as worker
    return [worker.bundle_version(), platform.mac_ver()[0]]


def problems(job):
    return [*(item["what"] for item in job["blocked"]), *(item["what"] for item in job["refused"]), *(f"macOS asked something: {name}" for name in job.get("popups", [])),
            *(f"Not done: {item['title']}" for item in job["tasks"] if not item["done"])]


def rehearsed(job):
    return job["state"] == "done" and bool(job["tasks"]) and not problems(job)


def rehearse(project, confirmed):
    job = autopilot.start(project, GOAL, confirmed, 60)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        put_setting(db, KEY, {**setting(db, KEY, {}), "rehearsal": {"job": job["id"], "version": version()}})
    return status()


def answers(project):
    with database() as db:
        return setting(db, KEY, {}).get("projects", {}).get(project, {})


def save(project, backend=None, accounts=None, sites=None):
    """The owner's own answers. Secrets belong in Key Manager, so text that looks like one is refused."""
    if backend not in (None, "", "test", "live"):
        raise ValueError("Choose the test backend or the live one.")
    if accounts is not None and (not isinstance(accounts, str) or len(accounts) > 2000 or host.redact(accounts) != accounts):
        raise ValueError("Describe the accounts in up to 2,000 characters, without a password, key or code.")
    if sites is not None:
        import adm_web as web
        if not isinstance(sites, list) or len(sites) > 20:
            raise ValueError("Name up to 20 websites.")
        sites = sorted({web.site(web.address(item)) for item in sites})
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        saved = setting(db, KEY, {})
        mine = {**saved.get("projects", {}).get(project, {}), **({"backend": backend} if backend is not None else {}), **({"accounts": accounts.strip()} if accounts is not None else {}),
                **({"sites": sites} if sites is not None else {})}
        put_setting(db, KEY, {**saved, "projects": {**saved.get("projects", {}), project: mine}})
    return status()


def facts(project):
    """What a job is told about its project."""
    saved = answers(project)
    backend = "This project's app uses a TEST backend. You may create test data, and remove it afterwards." if saved.get("backend") == "test" else (
        "This project's app uses, or may use, the LIVE backend. Only look: do not book, pay, send, post, edit or delete anything in the app.")
    if saved.get("sites"):
        backend += "\nWebsites that you may use with control_browser: " + ", ".join(saved["sites"])
    return backend + (f"\nTest accounts, from the owner: {saved['accounts']}" if saved.get("accounts") else "")


def act(item):
    """The button of one item. It opens the exact place, or does what the owner clicked."""
    import adm_full
    import adm_worker as worker
    show = lambda address: subprocess.run(["/usr/bin/open", address], stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    if item == "host":
        host.configure(True, True, host.status()["revision"], "full_development", None)
    elif item == "tunnel":
        adm_full.set_tunnel(False, True)
    elif item == "login":
        worker.launch_agent(True)
    elif sys.platform != "darwin":
        raise ValueError("This button works on the Mac.")
    elif item == "claude":
        done = output("/bin/bash", "-c", INSTALL, timeout=600)
        if not done or done[0] or not autopilot.claude():
            raise ValueError("Claude Code could not be installed. " + host.redact(done[1][-300:] if done else ""))
    elif item == "claude_login":
        # Opens the sign-in page in the browser, and ends when the owner has signed in.
        subprocess.Popen([autopilot.claude(), "auth", "login", "--claudeai"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                         env=autopilot.environment())
    elif item in PLACES:
        show(PLACES[item])
    else:
        raise ValueError("Unknown setup item")
    return status()
