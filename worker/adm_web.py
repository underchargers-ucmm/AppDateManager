"""Real Chrome with lasting, separate profiles, shown inside ADM. adm_profiles says which profile belongs to which project and who may use it.

ADM talks to Chrome through a private pipe, never an open debugging port that another program could join.
To sign in, ADM drops that pipe and opens the same profile in an ordinary Chrome window, so nothing is attached.
"""
import base64
import collections
import contextlib
import itertools
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time
import urllib.parse

import adm_platform  # First: on Windows it makes what follows.
import adm_host as host
import adm_live
import adm_profiles as profiles
from adm_store import ROOT, database, integer, put_setting, setting

KEY = "browser_workspace:"
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
HANDOVER = 4 * 3600
READS = {"GET", "HEAD", "OPTIONS"}
HOLD = 180  # Seconds a change waits for the owner before it is blocked.
CHANGES = ("ask", "every_page", "allow")
ANY = "every site"
# A page load should only read, but some sites change things that way. These words, or a value ADM does not recognize, make it wait.
ACTIONS = set("""abort accept activate add apply approve archive assign ban block buy cancel charge checkout clear close confirm deactivate decline delete demote
    deploy destroy detach disable discard disconnect dismiss drop enable erase execute grant install invite kick kill leave lock logout logoff merge move pause pay
    promote publish purchase purge redeem redeploy refund regenerate register reject release remove rename resend reset restart restore resume revoke rollback rotate run
    save send signout stop submit subscribe suspend terminate transfer trigger unarchive unassign unban unblock uninstall unlink unlock unpublish unsubscribe
    update upgrade verify void vote withdraw""".split())
COMMANDS = {"action", "act", "do", "cmd", "command", "op", "operation", "task", "method", "_method", "mutation"}
READING = re.compile(r"(id|page|p|q|query|search|s|sort|sortby|sort_by|order|orderby|order_by|dir|direction|tab|view|filter|filters|lang|locale|hl|gl|limit|offset|per_page"
                     r"|page_size|size|category|type|status|ref|source|theme|from|to|date|start|end|period|section|branch|path|project|team|org|utm_\w+)", re.I)
FREE_TEXT = {"q", "query", "search", "s", "text", "filter"}
ASSETS = ("Script", "Stylesheet", "Image", "Font", "Media", "Manifest")
ASSET = re.compile(r"\.(m?js|css|map|png|jpe?g|gif|svg|webp|avif|ico|woff2?|ttf|otf|mp4|webm|mp3|webmanifest)$", re.I)
# Chrome's request interception does not cover live connections. This extension makes Chrome refuse them itself, in every page, frame and worker.
GUARD = {"manifest.json": json.dumps({"manifest_version": 3, "name": "ADM: live connections wait for the owner", "version": "1", "background": {"service_worker": "guard.js"},
                                      "permissions": ["declarativeNetRequest", "declarativeNetRequestFeedback"], "host_permissions": ["<all_urls>"]}),
         "guard.js": "chrome.declarativeNetRequest.onRuleMatchedDebug.addListener(m => console.debug('adm-live ' + m.rule.ruleId + ' ' + m.request.url));"}
# Chrome does not apply those rules inside service and shared workers, so ADM starts them without the means to connect.
WORKER = """(open => {for (const name of ['WebSocket', 'WebTransport']) {const real = self[name]; if (real) self[name] = class extends EventTarget {
  constructor(url, ...rest) {super(); const to = new URL(url, location.href), origin = to.protocol.replace('http', 'ws') + '//' + to.host;
    if (open.includes(origin)) return new real(url, ...rest);
    // Like a refused network connection, which sites already handle. An exception here can crash Chrome's page process.
    console.debug('adm-live 1 ' + origin + '/'); this.url = to.href; this.readyState = 3; this.ready = this.closed = new Promise(() => {});
    setTimeout(() => {for (const kind of ['error', 'close']) {const event = new Event(kind); this['on' + kind]?.(event); this.dispatchEvent(event);}}, 50);}
  send() {} close() {}};}})(%s)"""
KEYS = {"Enter": 13, "Tab": 9, "Backspace": 8, "Delete": 46, "Escape": 27, "ArrowLeft": 37, "ArrowUp": 38, "ArrowRight": 39,
        "ArrowDown": 40, "Home": 36, "End": 35, "PageUp": 33, "PageDown": 34, "SelectAll": 65}
POINT, TEXT, URL = ("x", "y"), ("text",), ("url",)
OPERATIONS = {"status": (), "open": URL, "close": (), "navigate": URL, "new_tab": URL, "select_tab": ("tab",), "close_tab": ("tab",),
              "back": (), "forward": (), "reload": (), "click": POINT, "drag": (*POINT, "x2", "y2"), "scroll": (*POINT, "dx", "dy"),
              "type": TEXT, "key": ("key",), "resize": ("width", "height"), "dialog": ("accept",), "screenshot": (), "inspect": (),
              "click_element": ("ref",), "fill": ("ref", "text"), "console": (), "network": (), "sign_in": (), "sign_in_done": (), "decide": ("request", "allow"),
              "click_on": ("element",), "check": ("kind", "text"), "upload": ("paths",), "downloads": ()}
OWNER_ONLY = {"sign_in", "sign_in_done", "resize", "dialog", "close", "decide"}
LEAVING = {"open", "navigate", "new_tab", "back", "status", "downloads"}  # An agent may always walk away from a page it cannot use.
# Known sign-in pages, for the steps that show no password field.
SIGN_IN = {"accounts.google.com": "/", "accounts.youtube.com": "/", "appleid.apple.com": "/", "idmsa.apple.com": "/", "login.microsoftonline.com": "/",
           "login.live.com": "/", "github.com": r"/(login|session|sessions|password_reset|settings/(security|tokens|keys))(/|$)",
           "supabase.com": r"/dashboard/(sign-in|sign-up|sign-in-mfa|account/tokens)", "api.supabase.com": r"/v1/oauth",
           "vercel.com": r"/(login|signup|oauth|account/(tokens|settings/tokens))", "expo.dev": r"/(login|signup|settings/access-tokens|accounts/[^/]+/settings/access-tokens)",
           "myaccount.google.com": "/", "pay.google.com": "/", "checkout.stripe.com": "/"}
# Asks before the owner's work can be lost, paid for or exposed. A help, not a boundary: a page can name a button anything.
DESTRUCTIVE = re.compile(r"\b(delete|destroy|drop|erase|revoke|rotate|pay|purchase|subscribe|transfer|publish|deploy|authorize|reveal|show key|copy key)\b", re.I)
WAIT = "The owner must finish this sign-in or check in ADM. Work on something else."
CONTROL = "The owner has control of the browser. Ask the owner to hand it over in ADM."

COMMON = """
const seen = e => {const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none';};
const label = e => ((e.getAttribute('aria-label') || [...(e.labels || [])].map(l => l.innerText).join(' ') || (e.matches('input,textarea,select') ? '' : e.innerText)
    || e.placeholder || e.title || (e.matches('input[type=submit],input[type=button]') ? e.value : '') || '') + '').trim().replace(/\\s+/g, ' ').slice(0, 80);
const target = 'a[href],button,input,textarea,select,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=option],[contenteditable=true]';
"""
PRIVATE = COMMON + """
return [...document.querySelectorAll('input[type=password],input[autocomplete=one-time-code],input[autocomplete^=cc-],input[autocomplete$=password]')].some(seen)
  || [...document.querySelectorAll('iframe')].some(f => {const r = f.getBoundingClientRect();
     return seen(f) && r.width >= 200 && r.height >= 50 && /recaptcha|hcaptcha|challenges\\.cloudflare|arkoselabs|js\\.stripe\\.com|accounts\\.google\\.com/.test(f.src);});
"""
INSPECT = COMMON + """
window.admElements = [...document.querySelectorAll(target)].filter(seen).slice(0, 300);
return {text: (document.body ? document.body.innerText : '').slice(0, 6000), elements: window.admElements.map((e, ref) => {const r = e.getBoundingClientRect();
  return {ref, tag: e.tagName.toLowerCase(), type: e.getAttribute('type') || undefined, role: e.getAttribute('role') || undefined, name: label(e),
    disabled: e.disabled || undefined, box: [r.x, r.y, r.width, r.height].map(Math.round)};})};
"""
LOCATE = COMMON + """
const e = (window.admElements || [])[%d]; if (!e || !e.isConnected || !seen(e)) return null;
e.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'}); const r = e.getBoundingClientRect();
return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
"""
# How a recorded step finds its element again: its name and kind, and its place among equals.
FIND = COMMON + """
const [wanted, point] = %s, all = [...document.querySelectorAll(target)].filter(seen), like = e => e.tagName.toLowerCase() + ' ' + label(e);
if (point) {const hit = document.elementFromPoint(...point), e = hit && hit.closest(target);
  return e ? {name: label(e), tag: e.tagName.toLowerCase(), nth: all.filter(o => like(o) === like(e)).indexOf(e)} : null;}
const e = all.filter(o => like(o) === wanted.tag + ' ' + wanted.name)[wanted.nth]; if (!e) return null;
e.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'}); const r = e.getBoundingClientRect();
return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
"""
# Only the account's own name leaves the page, never the sign-in next to it.
SUPABASE = """
for (const key of Object.keys(localStorage)) if (/auth/.test(key)) {try {const email = JSON.parse(localStorage[key]).user.email; if (typeof email === 'string') return email;} catch {}}
return null;
"""
NAME_AT = COMMON + "const e = document.elementFromPoint(%d, %d); const t = e && e.closest(target); return t ? label(t) : '';"
NAME_FOCUSED = COMMON + """
const e = document.activeElement; if (!e) return ''; const form = e.form || e.closest('form');
return label(e.matches('input:not([type=submit]):not([type=button]),select') && form ? form.querySelector('[type=submit],button:not([type=button])') || e : e);
"""


def binary():
    names = (os.environ.get("ADM_CHROME"), adm_platform.WINDOWS and adm_platform.adm_windows.chrome(), MAC_CHROME, str(pathlib.Path.home() / MAC_CHROME[1:]), shutil.which("google-chrome"), shutil.which("chromium"))
    found = next((name for name in names if name and os.access(name, os.X_OK)), None)
    if not found:
        raise ValueError("Install Google Chrome on this computer to use the browser")
    return found


def folder(project):
    path = ROOT / "browser-workspace" / project
    if path.resolve() != path:
        raise ValueError("The browser profile is linked or outside ADM")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def address(value):
    """What a person types in an address bar. Only web pages: never local files, scripts or browser settings."""
    text = value.strip() if isinstance(value, str) else ""
    if text == "about:blank":
        return text
    if "://" not in text:
        text = ("http://" if re.match(r"(localhost|127\.0\.0\.1|\[::1\])([:/]|$)", text) else "https://") + text
    parts = urllib.parse.urlsplit(text)
    with contextlib.suppress(ValueError):
        if (parts.scheme in ("http", "https") and parts.hostname and re.fullmatch(r"[a-z0-9.:-]+", parts.hostname) and not re.search(r"[\s\x00-\x1f]", text)
                and parts.username is None and (parts.port or 1) and len(text) <= 4096 and ("." in parts.hostname or parts.hostname in ("localhost", "::1"))):
            return text
    raise ValueError("Enter a web address, such as supabase.com or localhost:5173")


def site(url):
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def shown(url):
    """An address without the parts that can carry a token."""
    parts = urllib.parse.urlsplit(url)
    return host.redact(urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", "")))[:500]


def sign_in_page(url):
    parts = urllib.parse.urlsplit(url)
    pattern = SIGN_IN.get(parts.hostname or "")
    return bool(pattern and re.match(pattern, parts.path or "/"))


def words(text):
    found = [w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", urllib.parse.unquote(text))]
    return {*found, *(a + b for a, b in zip(found, found[1:]))}  # "sign-out" is "signout" too.


def acts(url, kind="Document", page=False):
    """Whether loading this address may do more than read. page is the address of a whole tab."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    if ACTIONS & words(parts.path) and not (kind in ASSETS and ASSET.search(parts.path)):
        return True
    for name, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
        if (name.lower() in COMMANDS or ACTIONS & words(name) or value.lstrip().lower().startswith("mutation")
                or name.lower() not in FREE_TEXT and value.lower() in ACTIONS or page and not READING.fullmatch(name)):
            return True
    return False


def control(key):
    """What the owner handed over in this profile. A project's first profile has the project's number."""
    with database() as db:
        profiles.row(db, key)
        saved = setting(db, KEY + key, None) or {}
    return saved if saved.get("until", 0) > time.time() else {"sites": [], "until": 0}


def given(key, agent=None):
    """What holds for the browser now. In Trusted Agent Mode only changes on sites that manage live things wait for the owner. With "Always allow" Claude may use every site. Changes on sites that manage live things wait for the owner, and so do
    all changes until he said that the project has a test backend. Another AI has only what he handed over by name."""
    named = control(key)
    if named["sites"] or agent and agent != "always":
        return named
    import adm_always
    import adm_policy
    import adm_setup
    with database() as db:
        profile, taken = profiles.row(db, key), setting(db, KEY + key + ":taken", False)
        since = setting(db, adm_always.KEY, {}).get(profile["project"], {}).get("since")
        trusted = adm_policy.all_on(db) and setting(db, adm_policy.ALL, {})["since"]
    since = since or trusted
    if not since or taken or profile["who"] == "owner":
        return named
    return {"sites": [ANY], "until": since, "changes": "consoles" if trusted or adm_setup.answers(profile["project"]).get("backend") == "test" else "ask"}


def listed(url, sites):
    return ANY in sites or site(url) in sites


def console(url):
    """A site that manages live things. A project's own Supabase address is its backend, not a console."""
    import adm_autopilot
    place = site(url)
    return bool(adm_autopilot.CONSOLE.search(place)) and not re.search(r"//[a-z0-9]{20}\.supabase\.co$", place)


def set_agents(key, sites, changes="ask", owner=False):
    """The owner lets agents use the named sites, or takes control back with an empty list.
    With "ask", every request that could change something waits for the owner. "every_page" also holds every page load."""
    if changes not in CHANGES:
        raise ValueError("Choose whether changes need your approval")
    if not isinstance(sites, list) or len(sites) > 20:
        raise ValueError("Name up to 20 sites")
    value = {"sites": sorted({site(address(item)) for item in sites}), "until": time.time() + HANDOVER, "changes": changes}
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        profile = profiles.row(db, key)
        if sites and profile["who"] == "owner":
            raise ValueError("This profile is only for you. Change who may use it first.")
        put_setting(db, KEY + key, value if sites else None)
        put_setting(db, KEY + key + ":taken", owner and not sites)
    host.audit(profile["project"] or "owner", "browser_agents", profile=profile["name"], sites=", ".join(value["sites"]) or "none", changes=changes)
    return control(key)


def launch(argv, **extra):
    if adm_platform.WINDOWS:
        return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=adm_platform.adm_windows.basics(), **extra)
    names = ("HOME", "USER", "LOGNAME", "PATH", "TMPDIR", "LANG")
    return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                            env={k: v for k, v in os.environ.items() if k in names}, **extra)


def guard_folder():
    path = ROOT / "browser-guard"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name, text in GUARD.items():
        (path / name).write_text(text)
    return path


class Browser:
    def __init__(self, key):
        self.key, self.saves = key, profiles.downloads(profiles.get(key))
        self.files, self.choosers, self.accounts, self.looked = collections.OrderedDict(), {}, {}, 0
        self.frames = adm_live.Frames()
        self.mark = 0
        self.replies, self.changed, self.numbers = {}, threading.Condition(), itertools.count(1)
        self.tabs, self.active, self.dialogs, self.size = {}, None, {}, (1280, 800)
        self.held, self.gated, self.guard, self.live = collections.OrderedDict(), None, None, False
        self.extensions, self.versions, self.workers, self.opened, self.refused, self.expected, self.passed, self.subframes = {}, {}, {}, set(), set(), set(), collections.deque(maxlen=50), collections.deque(maxlen=2000)
        self.console, self.requests, self.last_click = collections.deque(maxlen=200), collections.OrderedDict(), (0, 0, 0, 0)
        ours, theirs = os.pipe(), os.pipe()  # Chrome reads commands on 3 and answers on 4.
        options = [f"--user-data-dir={folder(key)}", "--headless=new", "--remote-debugging-pipe", "--enable-unsafe-extension-debugging", "--no-first-run",
                   "--no-default-browser-check", "--disable-sync"]
        if adm_platform.WINDOWS:  # Chrome there takes the two pipes by their Windows handles.
            import msvcrt
            pipes = "--remote-debugging-io-pipes=" + ",".join(str(msvcrt.get_osfhandle(number)) for number in (ours[0], theirs[1]))
            self.process = adm_platform.adm_windows.start_with([binary(), *options, pipes, "about:blank"], (ours[0], theirs[1]), env=adm_platform.adm_windows.basics())
        else:
            self.process = launch(["/bin/bash", "-c", f'exec "$0" "$@" 3<&{ours[0]} 4>&{theirs[1]}', binary(), *options, "about:blank"], pass_fds=(ours[0], theirs[1]))
        os.close(ours[0]), os.close(theirs[1])
        self.out, self.answers = os.fdopen(ours[1], "wb", buffering=0), os.fdopen(theirs[0], "rb", buffering=0)
        threading.Thread(target=self.read, daemon=True).start()
        self.send("Browser.setDownloadBehavior", behavior="allow", downloadPath=str(self.saves), eventsEnabled=True)
        # From the start: Chrome does not intercept pages that were open before this. gate() only changes the answer.
        self.send("Fetch.enable", patterns=[{"urlPattern": "*"}])
        self.send("Target.setDiscoverTargets", discover=True)
        self.send("Target.setAutoAttach", autoAttach=True, waitForDebuggerOnStart=True, flatten=True)  # Workers wait until ADM has set them up.
        self.wait(lambda: self.active, "Chrome did not open. Close other windows that use this browser profile, then try again.")
        with contextlib.suppress(ValueError, OSError):  # Without it, gate() refuses agents.
            self.extension = self.send("Extensions.loadUnpacked", path=str(guard_folder()))["id"]
            self.wait(lambda: self.extensions.get(f"chrome-extension://{self.extension}/guard.js"), "", timeout=10)
            self.guard = self.extensions[f"chrome-extension://{self.extension}/guard.js"]
            self.rules()

    def running(self):
        return self.process.poll() is None

    def post(self, method, session=None, **params):
        number = next(self.numbers)
        message = {"id": number, "method": method, "params": params, **({"sessionId": session} if session else {})}
        with self.changed, contextlib.suppress(OSError, ValueError):  # A closed pipe shows up as a missing answer.
            self.out.write(json.dumps(message).encode() + b"\0")
        return number

    def wait(self, ready, problem, timeout=20):
        with self.changed:
            if not self.changed.wait_for(lambda: ready() or not self.running(), timeout) or not ready():
                raise ValueError(problem)

    def send(self, method, session=None, **params):
        number = self.post(method, session, **params)
        # An open dialog holds back the answer to the click that caused it.
        # So does a page load that waits for the owner.
        self.wait(lambda: number in self.replies or session and self.dialogs.get(session) or method in ("Page.navigate", "Page.reload")
                  and any(row.get("frame") == self.tabs.get(session, {}).get("id") for row in self.held.values()), "The page did not respond. Reload it or try again.")
        with self.changed:
            reply = self.replies.pop(number, {})
        if "error" in reply:
            raise ValueError("The browser refused this action")
        return reply.get("result", {})

    def read(self):
        buffer = b""
        with contextlib.suppress(OSError, ValueError):
            while chunk := self.answers.read(1 << 20):
                *messages, buffer = (buffer + chunk).split(b"\0")
                for raw in messages:
                    message = json.loads(raw)
                    with self.changed:
                        if "id" in message:
                            if len(self.replies) > 200:  # Answers to post() that nobody collects.
                                self.replies.pop(next(iter(self.replies)))
                            self.replies[message["id"]] = message
                        else:
                            self.event(message["method"], message["params"], message.get("sessionId"))
                        self.changed.notify_all()
        self.frames.stop_event.set()
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.process.wait(timeout=5)
        with self.changed:
            self.changed.notify_all()

    def event(self, name, data, session):
        if name == "Target.attachedToTarget" and data["targetInfo"]["type"] == "page":
            info, session = data["targetInfo"], data["sessionId"]
            self.tabs[session] = {"id": info["targetId"], "url": info["url"], "title": info["title"]}
            for domain in ("Page", "Runtime", "Network", "Log"):
                self.post(domain + ".enable", session)
            self.post("Page.setInterceptFileChooserDialog", session, enabled=True)
            self.post("Runtime.runIfWaitingForDebugger", session)
            self.show(session)
        elif name == "Target.attachedToTarget":
            info, session = data["targetInfo"], data["sessionId"]
            if info["type"] in ("service_worker", "shared_worker"):
                self.post("Runtime.enable", session)
                if info["url"].startswith("chrome-extension://"):  # Chrome has some of its own.
                    self.extensions[info["url"]] = session
                else:
                    self.workers[session] = info["type"]
                    self.live = self.live or not self.gated
                    return
            self.post("Runtime.runIfWaitingForDebugger", session)
        elif name == "Runtime.executionContextCreated" and session in self.workers:
            # At every start: Chrome keeps the session when it restarts a worker, and the worker waits again.
            if self.gated:
                self.post("Runtime.evaluate", session, expression=WORKER % json.dumps(sorted(self.opened)))
            self.post("Runtime.runIfWaitingForDebugger", session)
        elif name == "ServiceWorker.workerVersionUpdated":
            self.versions.update({v["versionId"]: v["runningStatus"] for v in data["versions"] if not v["scriptURL"].startswith("chrome-extension:")})
        elif name == "Page.frameAttached":
            self.subframes.append(data["frameId"])
        elif name == "Page.frameNavigated" and "parentId" not in data["frame"] and session in self.tabs:
            self.tabs[session]["loads"] = self.tabs[session].get("loads", 0) + 1
            self.choosers.pop(session, None)
        elif name == "Page.fileChooserOpened":
            self.choosers[session] = {"node": data.get("backendNodeId"), "multiple": data["mode"] == "selectMultiple"}
        elif name == "Browser.downloadWillBegin":
            self.files[data["guid"]] = {"name": pathlib.PurePath(data["suggestedFilename"]).name[:200], "from": site(data["url"]) if "://" in data["url"] else "", "state": "running"}
            while len(self.files) > 50:
                self.files.popitem(last=False)
        elif name == "Browser.downloadProgress" and data["guid"] in self.files:
            row = self.files[data["guid"]]
            row.update(size=round(data["receivedBytes"]), state={"inProgress": "running", "completed": "done"}.get(data["state"], "stopped"))
            if data.get("filePath"):
                row["name"] = pathlib.PurePath(data["filePath"]).name
            if row["state"] == "done":
                threading.Thread(target=quarantine, args=(self.saves / row["name"],), daemon=True).start()
        elif name == "Target.targetInfoChanged":
            for tab in self.tabs.values():
                if tab["id"] == data["targetInfo"]["targetId"]:
                    tab.update(url=data["targetInfo"]["url"], title=data["targetInfo"]["title"])
        elif name == "Target.detachedFromTarget":
            self.workers.pop(data["sessionId"], None)
            self.tabs.pop(data["sessionId"], None)
            self.dialogs.pop(data["sessionId"], None)
            self.choosers.pop(data["sessionId"], None)
            if self.active == data["sessionId"]:
                self.active = None
                if self.tabs:
                    self.show(next(reversed(self.tabs)))
        elif name == "Page.screencastFrame":
            self.post("Page.screencastFrameAck", session, sessionId=data["sessionId"])
            if session == self.active:
                self.frames.put(base64.b64decode(data["data"]))
        elif name == "Fetch.requestPaused":
            request, frame = data["request"], data.get("frameId")
            page = data.get("resourceType") == "Document" and frame not in self.subframes
            reads = request["method"].upper() in READS
            # The owner's own address, also when the site forwards it.
            if reads and page and (request["url"] in self.expected or data.get("redirectedRequestId") in self.passed):
                self.expected.discard(request["url"])
                self.passed.append(data["requestId"])
            elif self.gated and (self.gated != "consoles" or console(request["url"])) and (not reads or acts(request["url"], data.get("resourceType"), page) or page and self.gated == "every_page"
                                 and request["url"].startswith("http")):
                self.held[data["requestId"]] = {"id": data["requestId"], "method": request["method"], "url": shown(request["url"]), "at": time.monotonic(),
                                                "body": adm_live.clean(request.get("postData", "") or urllib.parse.urlsplit(request["url"]).query)[:300],
                                                "frame": frame if page else None}
                return
            self.post("Fetch.continueRequest", requestId=data["requestId"])
        elif name == "Page.javascriptDialogOpening":
            self.dialogs[session] = data["message"][:300] or data["type"]
        elif name == "Page.javascriptDialogClosed":
            self.dialogs.pop(session, None)
        elif name == "Runtime.consoleAPICalled" and (session == self.guard or session in self.workers):
            text = str(data["args"][0].get("value", "")) if data["args"] else ""
            if found := re.fullmatch(r"adm-live (\d+) (\S+)", text):
                self.connection(int(found[1]), found[2])
        elif name == "Runtime.consoleAPICalled":
            self.note(session, data["type"], " ".join(str(a.get("value", a.get("description", a["type"]))) for a in data["args"]))
        elif name == "Runtime.exceptionThrown":
            details = data["exceptionDetails"]
            self.note(session, "error", details.get("exception", {}).get("description") or details["text"])
        elif name == "Log.entryAdded":
            self.note(session, data["entry"]["level"], data["entry"]["text"])
        elif name == "Network.requestWillBeSent":
            self.requests[data["requestId"]] = {"tab": session, "method": data["request"]["method"], "url": shown(data["request"]["url"]),
                                                "type": data.get("type", "Other"), "status": None, "started": data["timestamp"]}
            while len(self.requests) > 300:
                self.requests.popitem(last=False)
        elif name == "Network.responseReceived" and data["requestId"] in self.requests:
            row = self.requests[data["requestId"]]
            row.update(status=data["response"]["status"], ms=round((data["timestamp"] - row["started"]) * 1000))
        elif name == "Network.loadingFailed" and data["requestId"] in self.requests:
            self.requests[data["requestId"]].update(status="failed", error=data["errorText"][:120])

    def connection(self, rule, url):
        """Chrome used one of the rules for a live connection."""
        origin = site(url)
        if not self.gated:
            self.live = True
        elif self.gated == "consoles":
            return
        elif rule == 1 and origin not in self.refused | self.opened:
            self.held.setdefault("live:" + origin, {"id": "live:" + origin, "method": "LIVE", "url": origin, "at": time.monotonic(), "frame": None,
                                                    "body": "A live connection. Once it is open, ADM cannot hold single messages."})

    def rules(self):
        kinds = ["websocket", "webtransport"]
        found = [{"id": 1, "priority": 1, "action": {"type": "block" if self.gated and self.gated != "consoles" else "allow"}, "condition": {"urlFilter": "*", "resourceTypes": kinds}}]
        found += [{"id": number, "priority": 2, "action": {"type": "allow"}, "condition": {"urlFilter": f"|{origin}/", "resourceTypes": kinds}}
                  for number, origin in enumerate(sorted(self.opened), 2)]
        script = "chrome.declarativeNetRequest.getSessionRules().then(old => chrome.declarativeNetRequest.updateSessionRules({removeRuleIds: old.map(r => r.id), addRules: %s})).then(() => 'set')"
        deadline = time.monotonic() + 5
        while self.send("Runtime.evaluate", self.guard, awaitPromise=True, returnByValue=True, expression=script % json.dumps(found)).get("result", {}).get("value") != "set":
            if time.monotonic() > deadline:
                raise ValueError("Chrome refused the rules for live connections")
            time.sleep(.05)  # Right after the start the extension is not ready.

    def restart_workers(self):
        """A service worker keeps its connections and what it was started with, so it has to start again. Not ADM's own."""
        with self.changed:
            ours = "service_worker" in self.workers.values()
            self.versions.clear()
        if not self.active or not ours:
            return
        self.send("ServiceWorker.enable", self.active)
        running = lambda: [ident for ident, state in self.versions.items() if state != "stopped"]
        self.wait(lambda: self.versions, "ADM could not check the background workers of this page. Close the browser and open it again.", timeout=5)
        for ident in running():
            self.post("ServiceWorker.stopWorker", self.active, versionId=ident)
        self.wait(lambda: not running(), "A background worker of this page did not stop. Close the browser and open it again.", timeout=10)
        self.send("ServiceWorker.disable", self.active)

    def gate(self, given):
        """Hold what a page sends, not what a button says. On the browser itself, so frames, workers and beacons are covered too.
        Returns whether an agent may act."""
        mode = given.get("changes", "ask") if given["sites"] else None
        mode, mark = None if mode == "allow" else mode, given["until"]
        with self.changed:
            fresh = (mode, mark) != (self.gated, self.mark)
            starts = bool(mode) and not self.gated
            late = [ident for ident, row in self.held.items() if not mode or time.monotonic() - row["at"] > HOLD]
            self.gated = mode  # Requests wait from here on.
        for ident in late:
            self.decide(ident, False)
        if mode and not self.guard:
            return False
        if fresh:
            self.opened.clear(), self.refused.clear()
            if self.guard:
                self.rules()
                self.restart_workers()
                if starts and self.live:
                    self.renew()
            self.mark = mark
        return True

    def renew(self):
        """Reload pages that may still hold a connection from before the hand-over."""
        with self.changed:
            pages = {session: tab.get("loads", 0) for session, tab in self.tabs.items() if tab["url"].startswith("http")}
            self.expected.update(self.tabs[session]["url"].split("#")[0] for session in pages)
        for session in pages:
            self.post("Page.reload", session)
        self.wait(lambda: all(s not in self.tabs or self.tabs[s].get("loads", 0) > count for s, count in pages.items()),
                  "A page with a live connection did not reload. Reload it in ADM, then hand over again.")
        self.live = False

    def decide(self, ident, allow):
        with self.changed:
            row = self.held.pop(ident, None)
        if row is None:
            raise ValueError("This request is no longer waiting")
        if row["method"] == "LIVE":
            (self.opened if allow else self.refused).add(row["url"])
            if allow and self.gated:
                self.rules()
                self.restart_workers()
            return row
        self.post("Fetch.continueRequest" if allow else "Fetch.failRequest", requestId=ident, **({} if allow else {"errorReason": "BlockedByClient"}))
        return row

    def note(self, session, level, text):
        self.console.append({"tab": session, "level": level, "text": adm_live.clean(text)[:500]})

    def show(self, session):
        if self.active:
            self.post("Page.stopScreencast", self.active)
        self.active = session
        width, height = self.size
        self.post("Target.activateTarget", targetId=self.tabs[session]["id"])
        self.post("Emulation.setDeviceMetricsOverride", session, width=width, height=height, deviceScaleFactor=1, mobile=False)
        self.post("Page.startScreencast", session, format="jpeg", quality=75, maxWidth=width, maxHeight=height)

    def refresh(self):
        """Chrome does not announce every title or address change, so read them when they matter."""
        for _ in range(40):  # Empty for a moment while a page changes. Never fall back to the old address: agents are judged by it.
            found = {t["targetId"]: t for t in self.send("Target.getTargets")["targetInfos"]}
            if self.active not in self.tabs or found.get(self.tabs[self.active]["id"], {}).get("url"):
                break
            time.sleep(.05)
        with self.changed:
            for tab in self.tabs.values():
                if tab["id"] in found:
                    tab.update(url=found[tab["id"]]["url"], title=found[tab["id"]]["title"])

    def expect(self, url):
        """The owner typed this address."""
        parts = urllib.parse.urlsplit(url)
        with self.changed:
            self.expected = {urllib.parse.urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, ""))}

    def script(self, source):
        tab = self.tabs[self.active]
        world = self.send("Page.createIsolatedWorld", self.active, frameId=tab["id"], worldName="adm")
        result = self.send("Runtime.evaluate", self.active, contextId=world.get("executionContextId"), returnByValue=True,
                           expression="(() => {" + source + "})()")
        return result.get("result", {}).get("value")

    def current(self):
        return self.tabs[self.active]["url"] if self.active in self.tabs else ""

    def who(self):
        """The accounts this profile is signed in to, saved when they change. GitHub names its account in a cookie, Supabase in its own page."""
        found = {}
        cookies = self.send("Storage.getCookies")["cookies"]
        found["github"] = next((c["value"] for c in cookies if c["name"] == "dotcom_user" and c["domain"].lstrip(".") == "github.com" and c["value"]), None)
        if site(self.current()) == "https://supabase.com" and not sign_in_page(self.current()):
            found["supabase"] = self.script(SUPABASE)
        for service, account in found.items():
            if service not in self.accounts or self.accounts[service] != account:
                if (profiles.get(self.key)["seen"].get(service) or {}).get("account") != account:
                    profiles.saw(self.key, service, account)
                self.accounts[service] = account
        self.looked = time.monotonic()

    def private(self):
        return sign_in_page(self.current()) or self.script(PRIVATE) is not False  # An unreadable page counts as private.

    def describe(self, fields):
        point = fields if "x" in fields else self.script(LOCATE % fields["ref"])
        return point and self.script(FIND % json.dumps([None, [point["x"], point["y"]]]))

    def mouse(self, kind, x, y, **extra):
        self.send("Input.dispatchMouseEvent", self.active, type=kind, x=x, y=y, **extra)

    def click(self, x, y):
        then, count, old_x, old_y = self.last_click
        count = count % 3 + 1 if time.monotonic() - then < .5 and abs(x - old_x) < 4 and abs(y - old_y) < 4 else 1
        self.last_click = (time.monotonic(), count, x, y)
        self.mouse("mouseMoved", x, y)
        for kind in ("mousePressed", "mouseReleased"):
            self.mouse(kind, x, y, button="left", clickCount=count)

    def history(self, step):
        entries = self.send("Page.getNavigationHistory", self.active)
        index = entries["currentIndex"] + step
        if 0 <= index < len(entries["entries"]):
            self.send("Page.navigateToHistoryEntry", self.active, entryId=entries["entries"][index]["id"])

    def quit(self):
        self.frames.stop_event.set()
        if self.running():
            if self.guard:  # The owner's own sign-in window uses the same profile.
                with contextlib.suppress(ValueError):
                    self.send("Extensions.uninstall", id=self.extension)
            self.post("Browser.close")  # Lets Chrome save cookies.
            try:
                self.process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)


def save_to(key):
    """An ordinary window of this profile saves to the same folder. Chrome reads this file when it starts."""
    path = folder(key) / "Default/Preferences"
    saved = {}
    with contextlib.suppress(OSError, ValueError):
        saved = json.loads(path.read_text())
    saved.setdefault("download", {})["default_directory"] = str(profiles.downloads(profiles.get(key)))
    path.parent.mkdir(mode=0o700, exist_ok=True)
    path.write_text(json.dumps(saved))


def quarantine(path):
    """macOS then checks a downloaded program before it opens, as it does for Chrome's own downloads."""
    if os.access("/usr/bin/xattr", os.X_OK) and path.is_file() and not path.is_symlink():
        subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine", f"0081;{int(time.time()):x};AppDateManager;", str(path)], capture_output=True, timeout=20)


def uploadable(project, saves, paths, agent):
    """The files a page may receive. An AI can only offer files of the project, or this profile's own downloads."""
    if not isinstance(paths, list) or not 1 <= len(paths) <= 20:
        raise ValueError("Choose up to 20 files")
    found = []
    for item in paths:
        path = (host.resolve(item, must_exist=True) if agent else pathlib.Path(str(item)).expanduser()).resolve()
        if not path.is_file():
            raise ValueError("Choose existing files")
        if agent:
            import adm_full
            with database() as db:
                places = [*adm_full.folders(db, project), *adm_full.own(project), saves]
            if not any(path.is_relative_to(place) for place in places) or path.name.startswith(".env"):
                raise ValueError("Upload files from this project's folders or this profile's downloads. Ask the owner to choose any other file.")
        found.append(str(path))
    return found


def validate(operation, fields):
    if operation not in OPERATIONS or not isinstance(fields, dict) or set(fields) != set(OPERATIONS[operation]):
        raise ValueError("Choose a supported browser action with exact fields")
    for name in {"x", "y", "x2", "y2"} & set(fields):
        integer(fields[name], 0, 8191, "Position")
    for name in {"dx", "dy"} & set(fields):
        integer(fields[name], -5000, 5000, "Scroll distance")
    if operation == "resize":
        integer(fields["width"], 320, 2560, "Width"), integer(fields["height"], 240, 1600, "Height")
    if "ref" in fields:
        integer(fields["ref"], 0, 9999, "Element")
    if "text" in fields and not (isinstance(fields["text"], str) and 1 <= len(fields["text"]) <= 10000):
        raise ValueError("Enter up to 10,000 characters")
    if operation == "click_on" and not (isinstance(fields["element"], dict) and set(fields["element"]) == {"name", "tag", "nth"}
                                        and all(isinstance(fields["element"][k], str) for k in ("name", "tag")) and type(fields["element"]["nth"]) is int):
        raise ValueError("Name one element")
    if operation == "check" and fields["kind"] not in ("shows", "hides", "address"):
        raise ValueError("Check a text or an address")
    if operation == "decide" and (not isinstance(fields["request"], str) or type(fields["allow"]) is not bool):
        raise ValueError("Allow or block one waiting request")
    if operation == "key" and fields["key"] not in KEYS or operation == "dialog" and type(fields["accept"]) is not bool:
        raise ValueError("Choose a supported key or answer")


class Sessions:
    """One browser per profile. key is the profile's number."""
    def __init__(self):
        self.items, self.windows, self.back, self.locks, self.guard, self.recorder = {}, {}, {}, {}, threading.Lock(), None

    @staticmethod
    def key(project, fields):
        return project

    def busy(self):
        for browser in list(self.items.values()):
            if browser.running() and browser.frames.unused():
                browser.quit()
        return any(b.running() for b in list(self.items.values())) or any(w.poll() is None for w in list(self.windows.values()))

    def frames(self, project):
        browser = self.items.get(project)
        return browser.frames if browser and browser.running() else None

    def close(self):
        for browser in list(self.items.values()):
            browser.quit()

    def status(self, project, agent):
        browser, window, now = self.items.get(project), self.windows.get(project), given(project)
        about = lambda: {"profile": profiles.brief(project)}
        if window and window.poll() is None:
            return {"state": "owner_window", "tabs": [], "dialog": None, "control": now, "held": 0 if agent else [], **about()}
        if not browser or not browser.running():
            return {"state": "closed", "tabs": [], "dialog": None, "control": now, "held": 0 if agent else [], **about()}
        with contextlib.suppress(ValueError):  # allow() reports it to the agent that would act.
            browser.gate(now)
        browser.refresh()
        if time.monotonic() - browser.looked > 5 and not browser.dialogs.get(browser.active):
            with contextlib.suppress(ValueError):
                browser.who()
        with browser.changed:
            held = [{k: v for k, v in row.items() if k not in ("at", "frame")} for row in browser.held.values()]
            tabs = [{**{k: v for k, v in tab.items() if k != "loads"}, "active": session == browser.active} for session, tab in browser.tabs.items()]
            dialog = browser.dialogs.get(browser.active)
            chooser = browser.choosers.get(browser.active)
            files = list(reversed(browser.files.values()))[:20]
        if agent:
            sites = given(project, agent)["sites"]
            tabs = [{**tab, "url": shown(tab["url"])} for tab in tabs if listed(tab["url"], sites)]
        return {"state": "open", "tabs": tabs, "dialog": dialog, "control": now, "size": browser.size, "held": len(held) if agent else held,
                "file_wanted": {"multiple": chooser["multiple"]} if chooser else None, "downloads": files, **about()}

    def allow(self, project, browser, operation, fields, agent=True):
        """Everything an agent does passes here before it starts, and again before it gets an answer."""
        window = self.windows.get(project)
        if window and window.poll() is None:
            raise ValueError("The owner is signing in. Work on something else.")
        if profiles.get(project)["who"] == "owner":
            raise ValueError("The owner keeps this browser profile to themselves.")
        sites = given(project, agent)["sites"]
        if not sites:
            raise ValueError(CONTROL)
        if operation in OWNER_ONLY:
            raise ValueError(f"Only the owner can use {operation}.")
        if "url" in fields and not listed(address(fields["url"]), sites):
            raise ValueError("This site is not on the list the owner gave you. Ask the owner to add it.")
        if browser and browser.running() and not browser.gate(given(project, agent)):  # Before the agent can cause anything.
            raise ValueError("This Chrome cannot hold live connections for your approval, so agents cannot use it while changes wait for you. Update Google Chrome.")
        if operation in LEAVING:
            return
        if not browser or not browser.running():
            raise ValueError("Open the browser first")
        browser.refresh()
        if operation in ("select_tab", "close_tab"):
            url = next((t["url"] for t in browser.tabs.values() if t["id"] == fields["tab"]), "")
            if not listed(url, sites):
                raise ValueError("This tab is not on the list the owner gave you.")
            return
        if browser.dialogs.get(browser.active):
            raise ValueError("The owner must answer the question on this page.")
        if not listed(browser.current(), sites):
            raise ValueError("This page is not on the list the owner gave you. Navigate to a listed site.")
        if browser.private():
            raise ValueError(WAIT)
        service = {"https://github.com": "github", "https://supabase.com": "supabase"}.get(site(browser.current()))
        if service:
            browser.who()
            account = profiles.accounts(profiles.get(project))[service]
            if account["wrong"]:
                raise ValueError(f"This profile is signed in to {account['title']} as {account['active']}, but this project uses {account['expected']}. Ask the owner to sign in with the right account.")

    def operate(self, project, operation, fields, agent=True):
        validate(operation, fields)
        with self.guard:
            lock = self.locks.setdefault(project, threading.Lock())
        with lock:
            browser = self.items.get(project)
            if browser:
                browser.frames.used = time.monotonic()
            if agent:
                self.allow(project, browser, operation, fields, agent)
                profile = profiles.get(project)
                host.audit(profile["project"], "browser_" + operation, by="agent", profile=profile["name"], site=site(fields.get("url") or (browser.current() if browser else "")))
            note = self.recorder and (browser and browser.active or "url" in fields) and self.recorder(project, "browser", operation, fields, agent, browser)
            result = self.act(project, browser, operation, fields, agent)
            if note:
                note()
            if agent and result is not None:
                self.allow(project, self.items.get(project), operation, fields, agent)
            return self.status(project, agent) if result is None else result

    def act(self, project, browser, operation, fields, agent):
        if operation == "status":
            return self.status(project, agent)
        if operation == "sign_in_done":
            window, back = self.windows.pop(project, None), self.back.pop(project, "about:blank")
            if window and window.poll() is None:
                window.terminate()  # Chrome saves the session and quits.
                try:
                    window.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    raise ValueError("Chrome is still closing. Try again in a moment.") from None
            return self.start(project, back)  # So the page shows, and ADM sees, the account that signed in.
        window = self.windows.get(project)
        if window and window.poll() is None:
            raise ValueError("Finish in the Chrome window first, then choose Done in Chrome.")
        if operation == "open":
            return self.start(project, address(fields["url"]), agent)
        if operation == "sign_in":  # Also for extensions and Chrome's own developer tools: it is an ordinary window.
            running = browser and browser.running()
            url = browser.current() if running else ""
            set_agents(project, [])
            if running:
                browser.quit()
            save_to(project)
            self.back[project] = url if url.startswith("http") else "about:blank"
            self.windows[project] = launch([binary(), f"--user-data-dir={folder(project)}", "--no-first-run", "--no-default-browser-check",
                                            url if url.startswith("http") else "about:blank"])
            return None
        if not browser or not browser.running():
            raise ValueError("Open the browser first")
        if operation == "close":
            browser.quit()
            return None
        if operation == "decide":
            row = browser.decide(fields["request"], fields["allow"])
            host.audit(profiles.get(project)["project"] or "owner", "browser_change", by="owner", allowed=fields["allow"], method=row["method"], url=row["url"])
            return None
        if not browser.active:
            raise ValueError("Open the browser again")
        return self.page(browser, operation, fields, agent)

    def start(self, project, url, agent=False):
        browser = self.items.get(project)
        if not browser or not browser.running():
            browser = self.items[project] = Browser(project)
            if not browser.gate(given(project, agent or None)) and agent:
                raise ValueError("This Chrome cannot hold live connections. Update Google Chrome.")
        if not agent:
            browser.expect(url)
        if url != "about:blank":
            browser.send("Page.navigate", browser.active, url=url)
        return None

    def page(self, browser, operation, fields, agent):
        if not agent and "url" in fields:
            browser.expect(address(fields["url"]))
        if operation == "navigate":
            browser.send("Page.navigate", browser.active, url=address(fields["url"]))
        elif operation == "new_tab":
            before = browser.active
            browser.send("Target.createTarget", url=address(fields["url"]))
            browser.wait(lambda: browser.active and browser.active != before, "The tab did not open")
        elif operation in ("select_tab", "close_tab"):
            session = next((s for s, tab in browser.tabs.items() if tab["id"] == fields["tab"]), None)
            if session is None:
                raise ValueError("This tab is already closed")
            if operation == "close_tab" and len(browser.tabs) == 1:
                browser.send("Page.navigate", session, url="about:blank")  # Closing the last tab would end Chrome.
            elif operation == "close_tab":
                browser.send("Target.closeTarget", targetId=fields["tab"])
                browser.wait(lambda: session not in browser.tabs, "The tab did not close")
            else:
                with browser.changed:
                    browser.show(session)
        elif operation in ("back", "forward"):
            browser.history(-1 if operation == "back" else 1)
        elif operation == "reload":
            browser.send("Page.reload", browser.active)
        elif operation == "resize":
            with browser.changed:
                browser.size = (fields["width"], fields["height"])
                browser.show(browser.active)
        elif operation == "dialog":
            browser.send("Page.handleJavaScriptDialog", browser.active, accept=fields["accept"])
            with browser.changed:
                browser.dialogs.pop(browser.active, None)
        elif operation == "screenshot":
            return {"png": browser.send("Page.captureScreenshot", browser.active, format="png")["data"]}
        elif operation == "check":
            if fields["kind"] == "address":
                return {"holds": fields["text"] in browser.current()}
            seen = fields["text"] in " ".join((browser.script("return document.body ? document.body.innerText : ''") or "").split())
            return {"holds": seen == (fields["kind"] == "shows")}
        elif operation == "click_on":
            point = browser.script(FIND % json.dumps([fields["element"], None]))
            if point:
                self.input(browser, "click", point, agent)
            return {"found": bool(point)}
        elif operation == "inspect":
            found = browser.script(INSPECT) or {"text": "", "elements": []}
            return {"url": shown(browser.current()), "title": host.redact(browser.tabs[browser.active]["title"]), "text": adm_live.clean(found["text"]),
                    "elements": found["elements"]}
        elif operation == "downloads":
            with browser.changed:
                return {"folder": str(browser.saves), "downloads": list(reversed(browser.files.values()))}
        elif operation == "upload":
            chooser = browser.choosers.get(browser.active)
            if fields["paths"] == [] and not agent:
                browser.choosers.pop(browser.active, None)
                return None
            if not chooser or chooser["node"] is None:
                raise ValueError("Click the page's upload button first")
            paths = uploadable(profiles.get(browser.key)["project"], browser.saves, fields["paths"], agent)
            if len(paths) > 1 and not chooser["multiple"]:
                raise ValueError("This page takes one file")
            browser.send("DOM.setFileInputFiles", browser.active, files=paths, backendNodeId=chooser["node"])
            browser.choosers.pop(browser.active, None)
        elif operation in ("console", "network"):
            with browser.changed:
                rows = browser.console if operation == "console" else browser.requests.values()
                rows = [{k: v for k, v in row.items() if k not in ("tab", "started")} for row in rows if row["tab"] == browser.active]
            return {"messages" if operation == "console" else "requests": rows[-100:]}
        else:
            self.input(browser, operation, fields, agent)
        return None

    def input(self, browser, operation, fields, agent):
        if operation in ("click_element", "fill"):
            point = browser.script(LOCATE % fields["ref"])
            if not point:
                raise ValueError("This element is gone. Inspect the page again.")
            fields = {**fields, **point}
        if agent and operation in ("click", "click_element") and DESTRUCTIVE.search(browser.script(NAME_AT % (fields["x"], fields["y"])) or "") \
                or agent and operation == "key" and fields["key"] == "Enter" and DESTRUCTIVE.search(browser.script(NAME_FOCUSED) or ""):
            raise ValueError("The owner must do this: the button can delete, pay for, publish or reveal something.")
        if operation in ("click", "click_element", "fill"):
            browser.click(fields["x"], fields["y"])
        if operation == "fill":
            self.press(browser, "SelectAll")
        if operation in ("type", "fill"):
            browser.send("Input.insertText", browser.active, text=fields["text"])
        elif operation == "key":
            self.press(browser, fields["key"])
        elif operation == "scroll":
            browser.mouse("mouseWheel", fields["x"], fields["y"], deltaX=fields["dx"], deltaY=fields["dy"])
        elif operation == "drag":
            browser.mouse("mouseMoved", fields["x"], fields["y"])
            browser.mouse("mousePressed", fields["x"], fields["y"], button="left", clickCount=1)
            for step in range(1, 11):
                browser.mouse("mouseMoved", *(round(fields[a] + (fields[a + "2"] - fields[a]) * step / 10) for a in "xy"), button="left")
            browser.mouse("mouseReleased", fields["x2"], fields["y2"], button="left", clickCount=1)

    def press(self, browser, key):
        extra = {"commands": ["selectAll"], "key": "a"} if key == "SelectAll" else {"key": key, "code": key, **({"text": "\r"} if key == "Enter" else {})}
        browser.send("Input.dispatchKeyEvent", browser.active, type="keyDown" if key == "Enter" else "rawKeyDown", windowsVirtualKeyCode=KEYS[key], **extra)
        browser.send("Input.dispatchKeyEvent", browser.active, type="keyUp", windowsVirtualKeyCode=KEYS[key], key=extra["key"])
