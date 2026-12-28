"""The link to ADM's own Chrome extension (chrome-extension/). Chrome starts this file as a native messaging host, one per Chrome profile.

Only that extension can start it, by its ID, and only programs of this macOS user can reach its socket. ADM uses it for two things:
send() types one prepared message into one ChatGPT conversation and reads nothing. use() works on the websites the owner checked for a
Chrome profile, in tabs ADM opened itself. A change on a website needs his approval, with exactly the steps that then run.
"""
import contextlib
import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse

if __name__ == "__main__":
    sys.dont_write_bytecode = True

import adm_platform
from adm_store import ROOT

NAME, EXTENSION = "com.underchargers.adm", "mkepplmomocdlamajfloidcagfmmaine"  # The ID follows from "key" in the extension's manifest.
CHROME = pathlib.Path.home() / "Library/Application Support/Google/Chrome"
# What the ChatGPT page calls its parts. Kept here, so that a small change of that site needs no new extension.
# ChatGPT's page, before and after its change of December 2026. Its box is "Ask ChatGPT" in a new chat and "Work with ChatGPT" in a conversation. "Stop" is asked first: the new page uses one button for both.
FIND = {"box": '#prompt-textarea, [role="textbox"][contenteditable="true"][aria-label$="ChatGPT"]',
        "send": 'button[data-testid="send-button"], button[data-composer-submit], button[aria-label^="Send"]',
        "stop": 'button[data-testid="stop-button"], button[data-stop-generating], button[aria-label^="Stop"]',
        "attachment": 'button[data-testid="remove-attachment"], button[aria-label^="Remove file"], button[aria-label^="Remove image"]'}
CODES = {"CLICKED", "OPEN", "NO_TAB", "DUPLICATE_TABS", "WRONG_TAB", "NO_COMPOSER", "BUSY", "DRAFT_EXISTS"}
KEY = "chrome_profiles"  # Setting: {project: Chrome profile}.
SITES = "chrome_sites"  # Setting: {Chrome profile: websites AIs may use there}.
SOURCE = pathlib.Path(__file__).resolve().parents[1] / "chrome-extension"
# The one thing "Approve all" leaves to the owner. Words decide, so a button that only says "Continue" is not seen.
PAYS = re.compile(r"\b(pay|payment|purchase|buy|checkout|billing|subscribe|subscription|upgrade|add card|place order|top up|add funds)\b", re.I)
PROBLEMS = {
    "OTHER_SITE": "This page is on a website the owner did not allow here. Close the tab.",
    "SIGN_IN": "The owner must sign in or finish a check on this page in Chrome. Ask them, and never ask for a password. Work on something else.",
    "NOT_ALLOWED_IN_CHROME": "Chrome does not allow this website yet. Ask the owner to press Allow in Chrome on the profile's card in ADM, Browser.",
    "TOO_MANY_TABS": "Ten tabs are open. Close one with close(tab).", "NO_TAB": "ADM has no such open tab. Open the page again.",
    "PAGE_CHANGED": "Nothing was done, because the page is not what you read. Read it again.", "NOT_A_FIELD": "Nothing was done. fill needs a text field or a list.",
    "NEEDS_CHANGE": "This may change something. Use change with the steps.", "UPDATE": "The Chrome extension is older than ADM. Ask the owner to restart Chrome.",
    "UNCERTAIN": "The page did not answer. The steps may have run: read the page, and do not repeat them before you know."}
WAIT, LIMIT = 20, 512 * 1024


def install(chrome=CHROME):
    """Tell Chrome where this host is. Chrome starts it only for our extension. The extension gets a folder that stays when ADM is updated."""
    renew()
    script = ROOT / "chrome-host"
    script.write_text(f"#!/bin/sh\nexport ADM_DATA_DIR={shlex.quote(str(ROOT))} PYTHONDONTWRITEBYTECODE=1\n"
                      f"exec {shlex.quote(sys.executable)} {shlex.quote(str(pathlib.Path(__file__).resolve()))} host\n")
    script.chmod(0o700)
    folder = chrome / "NativeMessagingHosts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (NAME + ".json")).write_text(json.dumps({"name": NAME, "description": "AppDateManager", "path": str(script), "type": "stdio",
                                                       "allowed_origins": [f"chrome-extension://{EXTENSION}/"]}, indent=1))


def renew():
    """Bring the owner's copy of the extension up to date. True when it changed."""
    copy, changed = ROOT / "chrome-extension", False
    copy.mkdir(mode=0o700, parents=True, exist_ok=True)
    for item in SOURCE.iterdir():
        target = copy / item.name
        if not target.is_file() or target.read_bytes() != item.read_bytes():
            shutil.copyfile(item, target)
            changed = True
    return changed


# ---- the owner's own Chrome windows ----

def windows():
    """Chrome's profiles by name, and the one each project uses. Nothing else of Chrome is read."""
    import adm_ai_bridge as bridge
    from adm_store import database, setting
    profiles = bridge.chrome_profiles()
    with database() as db:
        chosen = setting(db, KEY, {})
        rows = [{**json.loads(row["config"]), "id": row["id"]} for row in db.execute("SELECT id,config FROM projects")]
        sites = setting(db, SITES, {})
    known, linked = {item["id"] for item in profiles}, connected()
    profiles = [{**item, "sites": sites.get(item["id"], []), "connected": item["id"] in linked} for item in profiles]
    return {"waiting": None in linked, "installed": bool(adm_platform.adm_windows.chrome()) if adm_platform.WINDOWS else pathlib.Path(bridge.CHROME).is_file(), "profiles": profiles,
            "projects": sorted(({"id": row["id"], "name": row["name"], "profile": chosen.get(row["id"]) if chosen.get(row["id"]) in known else None}
                                for row in rows), key=lambda row: row["name"].casefold())}


def choose(project, ident):
    """None: this project has no Chrome profile of its own."""
    import adm_ai_bridge as bridge
    from adm_store import database, project_row, put_setting, setting
    if ident is not None:
        bridge.existing_chrome_profile(ident)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        rest = {key: value for key, value in setting(db, KEY, {}).items() if key != project}
        put_setting(db, KEY, {**rest, project: ident} if ident else rest)
    return windows()


def show(ident, address=""):
    """A window of this profile, with a web page or Chrome's own first page."""
    import adm_ai_bridge as bridge
    import adm_web
    bridge.launch_chrome(bridge.existing_chrome_profile(ident), *([adm_web.address(address)] if address.strip() else []))
    return {"opened": True}


def add():
    """Chrome makes a profile when it opens a number that has none. The owner names it there: Chrome opens none of its own settings pages for another program.

    Chrome counts its own from 1 and does not see that ADM took one, so ADM counts from 1001. Otherwise both would use the same profile.
    """
    import adm_ai_bridge as bridge
    from adm_store import database, setting
    root = bridge.chrome_root()
    with database() as db:
        chosen = setting(db, KEY, {}).values()  # Also a deleted one: its project must not get the new profile.
    names = [*chosen, *(item["id"] for item in bridge.chrome_profiles()), *(item.name for item in root.glob("Profile *"))]
    used = [int(name[8:]) for name in names if re.fullmatch(r"Profile [0-9]+", name)]
    bridge.launch_chrome(f"Profile {max([1000, *used]) + 1}")
    return {"opened": True}


def allow(ident, sites, confirmed=False):
    """The websites AIs may use in this Chrome profile. The owner's checkboxes: they hold from the next step on."""
    import adm_ai_bridge as bridge
    from adm_store import database, put_setting, setting
    bridge.existing_chrome_profile(ident)
    if not isinstance(sites, list) or len(sites) > 20:
        raise ValueError("Choose at most 20 websites.")
    clean = sorted({host_of(item) for item in sites})
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = setting(db, SITES, {})
        if set(clean) - set(saved.get(ident, [])) and confirmed is not True:
            raise ValueError("Confirm the new website in ADM.")
        put_setting(db, SITES, {**saved, ident: clean})
    return windows()


def host_of(value):
    import adm_web
    parts = urllib.parse.urlsplit(adm_web.address(value))
    if parts.scheme != "https" or parts.port or not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", parts.hostname or ""):
        raise ValueError("Enter a website, such as vercel.com")
    return parts.hostname.removeprefix("www.")


def setup(ident, step, site=""):
    """folder: show the extension, to drag it into Chrome. link: tell the extension there which profile it is in, or let the owner allow a website in Chrome."""
    import adm_ai_bridge as bridge
    bridge.existing_chrome_profile(ident)
    if adm_platform.WINDOWS:
        raise ValueError("ADM's Chrome extension works only on a Mac for now. You can open your Chrome windows here.")
    if step == "folder":
        install(bridge.chrome_root())
        subprocess.run(["/usr/bin/open", "-R", str(ROOT / "chrome-extension")], check=True, timeout=20)
    elif step == "link":
        if not until(lambda: {ident, None} & connected().keys(), 1):  # The page opens only after the extension has started.
            bridge.launch_chrome(ident)
            if not until(lambda: {ident, None} & connected().keys(), 12):
                raise ValueError("The extension is not in this Chrome profile yet. Do the first steps, then press Connect again.")
        given = {"profile": ident, **({"site": host_of(site)} if site else {})}
        bridge.launch_chrome(ident, f"chrome-extension://{EXTENSION}/link.html#" + urllib.parse.urlencode(given, quote_via=urllib.parse.quote))
        if not until(lambda: ident in connected(), 8):
            raise ValueError("The extension is not in this Chrome profile yet. Another profile has it. Do the first steps in this profile's window.")
    else:
        raise ValueError("Unknown step.")
    return {"done": True}


def until(ready, seconds):
    end = time.monotonic() + seconds
    while not (found := ready()) and time.monotonic() < end:
        time.sleep(.3)
    return found


def state(ident):
    """For the card: which websites Chrome allows, and the GitHub account signed in there."""
    return exchange(ident, {"do": "state", "sites": allowed(ident)})


# ---- ADM's side ----

def connected():
    """{Chrome profile: socket} of every open Chrome with the extension. None: one that does not know its profile yet."""
    found = {}
    for path in sorted(ROOT.glob("chrome-*.sock")):
        try:
            found[talk(path, {"who": True}, 3)["profile"]] = path
        except (ConnectionRefusedError, FileNotFoundError):
            path.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def talk(path, message, wait=None):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        client.connect(str(path))
        client.settimeout(wait or WAIT)
        client.sendall(json.dumps(message).encode() + b"\n")
        with client.makefile("rb") as answer:
            return json.loads(answer.readline(LIMIT))


def exchange(ident, message, start=False):
    path = connected().get(ident)
    if path is None and start:  # Chrome or this profile is closed.
        import adm_ai_bridge as bridge
        bridge.launch_chrome(ident)
        path = until(lambda: connected().get(ident), 15)
    if path is None:
        raise ValueError("This Chrome profile is not connected to ADM. The owner connects it in ADM, Browser.")
    try:
        result = talk(path, message)
    except (OSError, ValueError):
        result = {"problem": "UNCERTAIN"}
    if not isinstance(result, dict):
        result = {"problem": "UNCERTAIN"}
    if problem := result.get("problem"):
        raise ValueError(" ".join(filter(None, [PROBLEMS.get(problem, "Chrome could not do this."), str(result.get("detail", ""))[:200]])))
    return result


def allowed(ident):
    from adm_store import database, setting
    with database() as db:
        return setting(db, SITES, {}).get(ident, [])


def profile_for(project, name):
    """The card an AI means. It hears only of profiles with a website the owner checked."""
    rows = windows()
    usable = [item for item in rows["profiles"] if item["sites"]]
    own = next((row["profile"] for row in rows["projects"] if row["id"] == project), None)
    if name:
        match = [item for item in usable if name.strip().casefold() == item["name"].casefold()]
    else:
        match = [item for item in usable if item["id"] == own] or usable
    if len(match) != 1:
        names = ", ".join(item["name"] for item in usable)
        raise ValueError(f"Say which Chrome profile: {names}." if names else "The owner has not checked a website for any Chrome profile. They do it in ADM, Browser.")
    return match[0]


FIELDS = {"status": set(), "open": {"url"}, "read": {"tab"}, "click": {"tab", "page", "ref", "name"}, "change": {"tab", "page", "steps", "reason"}, "close": {"tab"}}


def check(operation, fields):
    if operation not in FIELDS or not isinstance(fields, dict) or set(fields) != FIELDS[operation]:
        raise ValueError(f"{operation} needs: {', '.join(sorted(FIELDS[operation])) or 'nothing'}." if operation in FIELDS else "Operations: " + ", ".join(FIELDS))
    if "tab" in fields and type(fields["tab"]) is not int:
        raise ValueError("tab is the number from open.")
    steps = fields.get("steps", [{"do": "click", "ref": fields["ref"], "name": fields["name"]}] if operation == "click" else [])
    if operation in ("click", "change"):
        if not isinstance(fields["page"], str) or not isinstance(steps, list) or not 1 <= len(steps) <= 20:
            raise ValueError("Give the page and 1 to 20 steps.")
        for step in steps:
            if (not isinstance(step, dict) or step.get("do") not in ("click", "fill") or set(step) != {"do", "ref", "name", *(["text"] if step["do"] == "fill" else [])}
                    or type(step["ref"]) is not int or not 0 <= step["ref"] < 300 or not isinstance(step["name"], str)
                    or step["do"] == "fill" and (not isinstance(step["text"], str) or len(step["text"]) > 20000)):
                raise ValueError("A step is {do: click, ref, name} or {do: fill, ref, name, text}, with ref and name as read shows them.")
    if operation == "change" and (not isinstance(fields["reason"], str) or not 5 <= len(fields["reason"].strip()) <= 500):
        raise ValueError("Say in reason, in plain words, what will change.")
    return steps


def changes(project, name, operation, fields):
    """What the owner has to approve first, or None. Also an address that may act by being opened. He is not asked about a website he did not check."""
    import adm_web
    if operation in ("open", "change"):
        permitted(fields["url"] if operation == "open" else fields["page"], profile_for(project, name)["sites"])
    if operation == "change":
        return f"On {fields['page'][:200]}: {fields['reason'].strip()}"
    if operation == "open" and adm_web.acts(adm_web.address(fields["url"]), page=True):
        return f"Open {adm_web.shown(adm_web.address(fields['url']))}. This address may do more than show a page."
    return None


def permitted(url, sites):
    """The address when an AI may go there."""
    import adm_web
    url = adm_web.address(url)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.port or parts.hostname not in sites:
        raise ValueError("The owner allowed only: " + ", ".join(sites) + ".")
    if adm_web.sign_in_page(url):
        raise ValueError(PROBLEMS["SIGN_IN"])
    return url


def use(project, name, operation, fields):
    """One step of an AI. The caller has already asked the owner about what changes() names."""
    import adm_host
    import adm_web
    steps = check(operation, fields)
    if operation == "status":
        rows = windows()
        return {"profiles": [{"name": item["name"], "websites": item["sites"], "connected": item["connected"],
                              "used_by_this_project": any(row["id"] == project and row["profile"] == item["id"] for row in rows["projects"])}
                             for item in rows["profiles"] if item["sites"]]}
    profile = profile_for(project, name)
    ident, sites = profile["id"], profile["sites"]
    message = {"do": operation, "sites": sites}
    if operation == "open":
        message["url"] = permitted(fields["url"], sites)
    elif operation in ("click", "change"):
        permitted(fields["page"], sites)
        message.update(do="act", tab=fields["tab"], page=fields["page"], steps=steps, harmless=operation == "click")
    else:
        message["tab"] = fields["tab"]
    adm_host.audit(project, "chrome_" + operation, profile=profile["name"], page=adm_web.shown(message.get("url") or fields.get("page") or ""),
                   steps=[f"{step['do']} {step['name']}"[:100] for step in steps])
    result = exchange(ident, message, start=operation == "open")
    if link := result.get("link"):
        link = permitted(link, sites)
        if adm_web.acts(link, page=True):
            raise ValueError("This link may do more than show a page. Use open with this address, and the owner is asked: " + adm_web.shown(link))
        result = exchange(ident, {"do": "go", "sites": sites, "tab": fields["tab"], "url": link})
    if result.get("page") and adm_web.sign_in_page(result["page"]):
        raise ValueError(PROBLEMS["SIGN_IN"])
    if "text" in result:
        result.update(text=adm_host.redact(result["text"]), address=adm_host.redact(result["address"]), profile=profile["name"])
        for item in result["elements"]:
            item["name"] = item["name"] if adm_host.redact(item["name"]) == item["name"] else "[REDACTED]"
    return result


def ask(path, url, prompt, **more):
    try:
        code = talk(path, {"url": url, "prompt": prompt, **more})
    except ValueError:
        return "UNCERTAIN"
    return code if isinstance(code, str) and code in CODES else "UNCERTAIN"


def send(url, prompt, mine=(), clear=False):
    """A code of CODES or UNCERTAIN, or None when no Chrome with the extension is open. Unsent text stays, unless it is exactly one of mine or the owner said clear."""
    result = None
    for path in sorted(ROOT.glob("chrome-*.sock")):
        try:
            code = ask(path, url, prompt, mine=list(mine), clear=clear)
        except (ConnectionRefusedError, FileNotFoundError):  # Left behind by a Chrome that is gone.
            path.unlink(missing_ok=True)
            continue
        except OSError:
            return "UNCERTAIN"  # The message may be typed already.
        if code != "NO_TAB":
            return code
        result = code  # Another profile may have the conversation open.
    return result


# ---- Chrome's side ----

def read(stream):
    head = stream.read(4)
    if len(head) < 4:
        return None
    size = struct.unpack("=I", head)[0]
    return json.loads(stream.read(size)) if size <= LIMIT else None


def host(source, target):
    answers, ready, lock, turn, last, profile = {}, threading.Condition(), threading.Lock(), threading.Lock(), [0], [None]

    def post(message):
        data = json.dumps(message).encode()
        with lock:
            target.write(struct.pack("=I", len(data)) + data)
            target.flush()

    def serve(client):
        with client, contextlib.suppress(OSError, ValueError):
            client.settimeout(WAIT)
            with client.makefile("rb") as lines:
                asked = json.loads(lines.readline(LIMIT))
            if asked.get("who"):
                client.sendall(json.dumps({"profile": profile[0]}).encode() + b"\n")
                return
            with turn:  # One message at a time.
                last[0] += 1
                ident = last[0]
                post({**asked, "id": ident, **({"find": FIND} if "prompt" in asked else {})})
                with ready:
                    ready.wait_for(lambda: ident in answers, timeout=WAIT - 2)
                    code = answers.pop(ident, "UNCERTAIN")
            client.sendall(json.dumps(code).encode() + b"\n")

    path = ROOT / f"chrome-{os.getpid()}.sock"
    early = path.with_suffix(".new")
    early.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(early))
        early.chmod(0o600)
        server.listen()
        early.rename(path)  # Only now, because send() removes a socket that refuses.

        def accept():
            with contextlib.suppress(OSError):
                while True:
                    threading.Thread(target=serve, args=(server.accept()[0],), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        if renew():  # Only Chrome's own copy is loaded, so it starts again once after an update of ADM.
            post({"reload": True})
        try:
            while (message := read(source)) is not None:  # Chrome closes this when the extension or the profile goes.
                if "profile" in message:
                    profile[0] = message["profile"] if re.fullmatch(r"Default|Profile [0-9]+", str(message["profile"])) else None
                    continue
                with ready:
                    answers[message.get("id")] = message.get("result")
                    ready.notify_all()
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["install"]:
        install()
    elif sys.argv[1:] == ["host"]:
        host(sys.stdin.buffer, sys.stdout.buffer)
