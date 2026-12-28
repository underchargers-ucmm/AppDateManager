"""The browser workspace, driven in real Chrome against a local site."""
import base64
import contextlib
import hashlib
import http.server
import json
import os
import pathlib
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

import adm_host as host
import adm_live as live
import adm_setup as setup  # Here, not inside a test: it keeps ADM's folder from the moment it is imported.
import adm_permissions as permissions
import adm_profiles as profiles
import adm_store as store
import adm_web as web

CHROME = web.adm_platform.WINDOWS and web.adm_platform.adm_windows.chrome() or shutil.which("google-chrome") or (web.MAC_CHROME if os.path.exists(web.MAC_CHROME) else None)
PAGES = {
    "/": """<title>Shop</title><button onclick="document.title='Clicked';console.log('clicked');console.log('token=SYNTHETIC-FIXTURE-NOT-A-SECRET')">Order</button>
        <input aria-label="Name" oninput="document.title='Name '+this.value"><a href="/next" target="_blank">Details</a>
        <button onclick="document.title='gone'">Delete project</button><div style="height:3000px"></div>""",
    "/next": "<title>Next</title><p>Second page</p>",
    "/login": "<title>Sign in</title><input type=password aria-label=Password><button>Go</button>",
    "/captcha": "<title>Check</title><iframe src='https://www.google.com/recaptcha/api2/bframe' width=400 height=500></iframe>",
    "/ask": "<title>Ask</title><button onclick=\"document.title=confirm('Sure?')?'yes':'no'\">Ask me</button>",
    "/cookie": "<title>Cookie</title><script>document.title=document.cookie.includes('kept=1')?'kept':'new';document.cookie='kept=1;max-age=9999'</script>",
    # Harmless names on purpose: what a page sends decides, not what its button says.
    "/act": """<title>Act</title><button onclick="fetch('/change?by=button',{method:'DELETE'})">Continue</button>
        <button onclick="navigator.sendBeacon('/change?by=beacon','x')">Next</button>
        <button onclick="new Worker(window.URL.createObjectURL(new Blob(['fetch(\\''+location.origin+'/change?by=worker\\',{method:\\'POST\\',mode:\\'no-cors\\'})'])))">Proceed</button>
        <button onclick="const f=document.createElement('iframe');f.src=location.origin.replace('127.0.0.1','localhost')+'/inner';document.body.append(f)">More</button>
        <form method=post action="/change?by=form"><button>OK</button></form>
        <button onclick="navigator.serviceWorker.register('/sw.js').then(()=>navigator.serviceWorker.ready).then(r=>r.active.postMessage('go'))">Sync</button>
        <button onclick="fetch('/next').then(()=>document.title='Read')">Look</button>""",
    # Every place a page can open a live connection from, and every way it can load an address.
    "/live": """<title>Live</title><script>const u='ws://'+location.host+'/socket?by=';
        const talk=n=>`{const w=new WebSocket('${u}${n}');w.onopen=()=>w.send('x')}`;
        const go=()=>{eval(talk('page'));new Worker(window.URL.createObjectURL(new Blob([talk('worker')])));
          new SharedWorker('/shared.js?'+Math.random());const f=document.createElement('iframe');f.src='http://localhost:'+location.port+'/innerlive';document.body.append(f);
          navigator.serviceWorker.register('/swlive.js').then(()=>navigator.serviceWorker.ready).then(r=>r.active.postMessage('go'))}</script>
        <body><button onclick="go()">Connect</button><button onclick="eval(talk('early'))">Early</button></body>""",
    "/innerlive": "<script>const w=new WebSocket('ws://'+location.host+'/socket?by=frame');w.onopen=()=>w.send('x')</script>",
    "/shared.js": "const w=new WebSocket('ws://'+location.host+'/socket?by=shared');w.onopen=()=>w.send('x')",
    "/swlive.js": "oninstall=()=>skipWaiting();onmessage=()=>{const w=new WebSocket('ws://'+location.host+'/socket?by=service');w.onopen=()=>w.send('x')}",
    "/links": """<title>Links</title><a href="/orders/7/delete">Order</a><a href="/team?do=x&id=7">Team</a><a href="/next?page=2&utm_source=a">List</a><a href="/next">Plain</a>
        <button onclick="new Image().src='/api/cancelOrder?id=7'">Icon</button><button onclick="fetch('/api/items?action=archive')">Data</button>
        <button onclick="fetch('/api/items?id=7');new Image().src='/img/delete-icon.svg'">Read</button>
        <button onclick="location='/hop'">Hop</button>""",
    "/inner": "<script>fetch('/change?by=frame',{method:'PUT'})</script>",
    "/sw.js": "onmessage=()=>fetch('/change?by=service',{method:'POST'})",
}


class Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    seen, sockets = [], []

    def do_GET(self):
        if self.headers.get("Upgrade", "").lower() == "websocket":
            return self.socket()
        self.seen.append(self.path)
        if self.path == "/hop":
            self.send_response(302)
            self.send_header("Location", "/orders/9/delete")
            return self.end_headers()
        body = PAGES.get(self.path.split("?")[0])
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "text/javascript" if self.path.endswith(".js") else "text/html")
        self.end_headers()
        self.wfile.write((body or "missing").encode())

    def socket(self):
        key = hashlib.sha1((self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
        self.wfile.write(b"HTTP/1.1 101 Switching\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + base64.b64encode(key) + b"\r\n\r\n")
        name, self.close_connection = self.path.split("by=")[-1], True
        self.sockets.append(name)
        with contextlib.suppress(OSError):
            while self.connection.recv(100):
                pass
        self.sockets.append("closed " + name)

    changes = []

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.changes.append(self.path.split("by=")[-1])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"<title>Changed</title>")
    do_PUT = do_DELETE = do_PATCH = do_POST


@unittest.skipUnless(CHROME, "Google Chrome is not installed")
class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.site.server_port}"
        cls.addClassCleanup(cls.site.server_close)
        cls.addClassCleanup(cls.site.shutdown)

    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="adm-", ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        # Chrome's own sandbox does not start as root, or inside ADM's approved terminal, which already contains it.
        flags = "--no-sandbox --use-mock-keychain" if os.getuid() == 0 or os.environ.get("ADM_TEST_INSIDE_SANDBOX") else ""
        chrome = self.root / "chrome"
        # Chrome keeps the real home folder, as in the app. In an empty one macOS has no keychain, asks for one in a window, and Chrome waits for the answer.
        chrome.write_text(f"#!/bin/bash\nHOME='{pathlib.Path.home()}' exec '{CHROME}' {flags} \"$@\"\n")
        chrome.chmod(0o755)
        chrome = CHROME if web.adm_platform.WINDOWS else chrome
        for module in (store, host, web, live, profiles):
            handle = patch.object(module, "ROOT", self.root, create=True)
            handle.start()
            self.addCleanup(handle.stop)
        handle = patch.object(host, "HOME", self.root / "home")  # Downloads never reach the real one.
        (self.root / "home").mkdir()
        handle.start()
        self.addCleanup(handle.stop)
        handle = patch.object(web, "binary", lambda: str(chrome))
        handle.start()
        self.addCleanup(handle.stop)
        with store.database() as db:
            self.project = store.save_project(db, {"name": "Shop", "repo": folder.name, "adapter": "web"})["id"]
        self.sessions = web.Sessions()
        self.addCleanup(self.sessions.close)

    def owner(self, operation, **fields):
        return self.sessions.operate(self.project, operation, fields, agent=False)

    def agent(self, operation, **fields):
        return self.sessions.operate(self.project, operation, fields, agent=True)

    def title(self, expected):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            tab = next((t for t in self.owner("status")["tabs"] if t["active"]), None)
            if tab and tab["title"] == expected:
                return tab
            time.sleep(.05)
        self.fail(f"expected {expected!r}, got {self.owner('status')['tabs']}")

    def hand_over(self, *sites, changes="allow"):
        web.set_agents(self.project, list(sites or [self.url]), changes)

    def held(self):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if rows := self.owner("status")["held"]:
                return rows
            time.sleep(.05)
        self.fail("nothing was held")

    def element(self, name):
        return next(e["ref"] for e in self.agent("inspect")["elements"] if e["name"] == name)

    def test_owner_browses_with_mouse_keyboard_tabs_and_history(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        box = {e["name"]: e["box"] for e in self.owner("inspect")["elements"]}
        center = lambda name: {"x": box[name][0] + box[name][2] // 2, "y": box[name][1] + box[name][3] // 2}
        self.owner("click", **center("Order"))
        self.title("Clicked")
        self.owner("click", **center("Name"))
        self.owner("type", text="Añá")
        self.owner("key", key="Backspace")
        self.title("Name Añ")
        self.owner("scroll", x=100, y=100, dx=0, dy=500)
        self.owner("new_tab", url=self.url + "/next")
        second = self.title("Next")
        self.assertEqual(len(self.owner("status")["tabs"]), 2)
        self.owner("close_tab", tab=second["id"])
        self.title("Name Añ")
        self.owner("navigate", url=self.url + "/next")
        self.title("Next")
        self.owner("back")
        self.title("Name Añ")  # Chrome restores the page as it was left.
        self.owner("forward")
        self.title("Next")
        self.owner("reload")
        self.title("Next")

    def test_a_link_that_opens_a_tab_appears_and_becomes_active(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        self.hand_over()
        self.agent("click_element", ref=self.element("Details"))
        self.title("Next")
        self.assertEqual(len(self.owner("status")["tabs"]), 2)

    def test_address_bar_accepts_sites_and_refuses_local_files(self):
        self.assertEqual(web.address("supabase.com/dashboard"), "https://supabase.com/dashboard")
        self.assertEqual(web.address("localhost:5173"), "http://localhost:5173")
        self.assertEqual(web.address("127.0.0.1:3000/a?b=1"), "http://127.0.0.1:3000/a?b=1")
        for bad in ("file:///etc/passwd", "chrome://settings", "javascript:alert(1)", "data:text/html,x", "view-source:https://a.b", "", "two words",
                    "https://user:pass@example.com"):
            with self.assertRaisesRegex(ValueError, "web address"):
                web.address(bad)

    def test_the_view_streams_real_frames_behind_a_token(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        frame = self.sessions.frames(self.project).get_frame(0, timeout=10)
        self.assertEqual(frame[1][:2], b"\xff\xd8")

    def test_a_view_repeats_a_still_picture_so_a_closed_viewer_is_noticed(self):
        frames = live.Frames()
        self.assertIsNone(frames.get_frame(0, timeout=.01))
        frames.put(b"one")
        number, data = frames.get_frame(0, timeout=.01)
        self.assertEqual(frames.get_frame(number, timeout=.01), (number, data))

    def test_a_browser_nobody_uses_or_watches_closes(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        self.assertTrue(self.sessions.busy())
        later = time.monotonic() + live.UNUSED + 1
        with patch.object(web.time, "monotonic", lambda: later):
            self.sessions.frames(self.project).get_frame(0, timeout=0)  # Someone is watching.
            self.assertTrue(self.sessions.busy())
        with patch.object(web.time, "monotonic", lambda: later + live.UNUSED + 1):
            self.assertFalse(self.sessions.busy())
        self.assertEqual(self.owner("status")["state"], "closed")

    def test_profiles_persist_and_are_separate_per_project(self):
        with store.database() as db:
            other = store.save_project(db, {"name": "Other", "repo": str(self.root), "adapter": "web"})["id"]
        self.owner("open", url=self.url + "/cookie")
        self.title("new")
        self.owner("close")
        self.owner("open", url=self.url + "/cookie")
        self.title("kept")
        self.sessions.operate(other, "open", {"url": self.url + "/cookie"}, agent=False)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and self.sessions.operate(other, "status", {}, agent=False)["tabs"][0]["title"] != "new":
            time.sleep(.05)
        self.assertEqual(self.sessions.operate(other, "status", {}, agent=False)["tabs"][0]["title"], "new")
        self.assertEqual((web.folder(self.project).stat().st_mode & 0o777), 0o700)

    def test_agents_need_the_owner_and_stay_on_the_sites_the_owner_named(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        for operation in ("inspect", "screenshot", "console", "network"):
            with self.assertRaisesRegex(ValueError, "owner has control"):
                self.agent(operation)
        self.hand_over()
        self.assertTrue(self.agent("screenshot")["png"])
        with self.assertRaisesRegex(ValueError, "not on the list"):
            self.agent("navigate", url="https://example.com")
        self.owner("new_tab", url="about:blank")
        with self.assertRaisesRegex(ValueError, "not on the list"):
            self.agent("screenshot")
        web.set_agents(self.project, [])
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("navigate", url=self.url)

    def test_control_ends_by_itself(self):
        self.owner("open", url=self.url)
        self.hand_over()
        with patch.object(web.time, "time", lambda now=time.time(): now + web.HANDOVER + 1), self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("inspect")

    def test_agents_are_blind_on_sign_in_and_captcha_pages(self):
        self.hand_over()
        for page in ("/login", "/captcha"):
            self.owner("open", url=self.url + page)
            self.title({"/login": "Sign in", "/captcha": "Check"}[page])
            for operation, fields in (("screenshot", {}), ("inspect", {}), ("type", {"text": "x"}), ("click", {"x": 5, "y": 5}), ("key", {"key": "Enter"})):
                with self.subTest(page=page, operation=operation), self.assertRaisesRegex(ValueError, "owner must finish"):
                    self.agent(operation, **fields)
            self.assertTrue(self.owner("screenshot")["png"])
            self.agent("navigate", url=self.url + "/next")  # Leaving is allowed.
            self.title("Next")
        self.assertTrue(web.sign_in_page("https://accounts.google.com/v3/signin/identifier"))
        self.assertTrue(web.sign_in_page("https://github.com/login"))
        self.assertTrue(web.sign_in_page("https://github.com/sessions/two-factor/app"))
        self.assertFalse(web.sign_in_page("https://github.com/acme/login-page"))
        self.assertFalse(web.sign_in_page("https://notaccounts.google.com.example.org/"))

    def test_agents_inspect_and_act_but_leave_destructive_buttons_to_the_owner(self):
        self.owner("open", url=self.url + "/?token=secret")
        self.title("Shop")
        self.hand_over()
        self.agent("fill", ref=self.element("Name"), text="Ana")
        self.title("Name Ana")
        page = self.agent("inspect")
        self.assertNotIn("Ana", json.dumps(page["elements"]))  # Typed values are not read back.
        self.assertNotIn("secret", json.dumps(page))
        self.agent("click_element", ref=self.element("Order"))
        self.title("Clicked")
        with self.assertRaisesRegex(ValueError, "owner must do this"):
            self.agent("click_element", ref=self.element("Delete project"))
        delete = next(e["box"] for e in self.agent("inspect")["elements"] if e["name"] == "Delete project")
        with self.assertRaisesRegex(ValueError, "owner must do this"):
            self.agent("click", x=delete[0] + 5, y=delete[1] + 5)
        self.title("Clicked")
        with self.assertRaisesRegex(ValueError, "Inspect the page again"):
            self.agent("click_element", ref=9999)

    def test_console_and_network_diagnostics_hide_secrets(self):
        self.owner("open", url=self.url + "/?token=secret")
        self.title("Shop")
        self.hand_over()
        self.agent("click_element", ref=self.element("Order"))
        self.title("Clicked")
        self.owner("navigate", url=self.url + "/missing?key=secret")
        time.sleep(.5)
        logs, requests = json.dumps(self.agent("console")), self.agent("network")["requests"]
        self.assertIn("clicked", logs)
        self.assertNotIn("SYNTHETIC-FIXTURE-NOT-A-SECRET", logs)
        self.assertNotIn("secret", json.dumps(requests))
        self.assertTrue(any(r["url"].endswith("/missing") and r["status"] == 404 for r in requests), requests)

    def test_changes_are_held_for_the_owner_whatever_the_button_is_called(self):
        Site.changes.clear()
        self.owner("open", url=self.url + "/act")
        self.title("Act")
        self.hand_over(changes="ask")
        self.agent("click_element", ref=self.element("Look"))
        self.title("Read")  # Reading is not held.
        for name, method, way in (("Continue", "DELETE", "button"), ("Next", "POST", "beacon"), ("Proceed", "POST", "worker"), ("More", "PUT", "frame"),
                                  ("Sync", "POST", "service"), ("OK", "POST", "form")):
            with self.subTest(way):
                self.agent("click_element", ref=self.element(name))
                row = self.held()[0]
                self.assertEqual((row["method"], row["url"].endswith("/change")), (method, True), row)
                self.assertEqual(self.agent("status")["held"], 1)  # An agent learns that something waits, not what.
                time.sleep(.3)
                self.assertNotIn(way, Site.changes)
                self.owner("decide", request=row["id"], allow=False)
                self.assertEqual(self.owner("status")["held"], [])
                time.sleep(.3)
                self.assertNotIn(way, Site.changes)
        with self.assertRaisesRegex(ValueError, "Only the owner"):
            self.agent("decide", request="x", allow=True)

    def settle(self, ready, seconds=8):
        deadline = time.monotonic() + seconds
        while not ready() and time.monotonic() < deadline:
            time.sleep(.05)
        return ready()

    EVERYWHERE = {"page", "worker", "shared", "frame", "service"}

    def test_live_connections_wait_for_the_owner_wherever_a_page_opens_them(self):
        Site.sockets.clear()
        self.owner("open", url=self.url + "/live")
        self.title("Live")
        self.agent_connects = lambda: self.agent("click_element", ref=self.element("Connect"))
        self.hand_over(changes="ask")
        self.agent_connects()
        self.settle(lambda: len(self.owner("status")["held"]) == 2)
        time.sleep(1)
        self.assertEqual(Site.sockets, [])
        rows = {r["url"]: r for r in self.owner("status")["held"]}
        self.assertEqual(set(rows), {self.url.replace("http", "ws"), self.url.replace("http", "ws").replace("127.0.0.1", "localhost")})
        row = rows[self.url.replace("http", "ws")]
        self.assertEqual(row["method"], "LIVE")
        self.owner("decide", request=row["id"], allow=True)
        self.title("Live")
        self.agent_connects()
        self.settle(lambda: self.EVERYWHERE - {"frame"} <= set(Site.sockets))
        time.sleep(.5)
        self.assertEqual({n for n in Site.sockets if "closed" not in n}, self.EVERYWHERE - {"frame"})  # The other address still waits.
        web.set_agents(self.project, [])
        self.owner("status")
        Site.sockets.clear()
        self.owner("reload")
        self.title("Live")
        self.owner("click", **self.middle("Connect"))
        self.assertTrue(self.settle(lambda: self.EVERYWHERE <= set(Site.sockets)), Site.sockets)  # The owner is never held.

    def middle(self, name):
        box = next(e["box"] for e in self.owner("inspect")["elements"] if e["name"] == name)
        return {"x": box[0] + box[2] // 2, "y": box[1] + box[3] // 2}

    def test_live_connections_from_before_the_hand_over_are_closed_before_an_agent_acts(self):
        Site.sockets.clear()
        self.owner("open", url=self.url + "/live")
        self.title("Live")
        self.owner("click", **self.middle("Connect"))
        self.assertTrue(self.settle(lambda: self.EVERYWHERE <= set(Site.sockets)), Site.sockets)
        self.hand_over(changes="ask")
        self.agent("inspect")
        self.assertTrue(self.settle(lambda: {"closed " + n for n in self.EVERYWHERE} <= set(Site.sockets), 3), Site.sockets)

    def test_page_loads_that_can_change_something_wait_too(self):
        cases = (("Order", "/orders/7/delete"), ("Team", "/team"), ("Icon", "/api/cancelOrder"), ("Data", "/api/items"))
        self.owner("open", url=self.url + "/links")
        self.title("Links")
        self.hand_over(changes="ask")
        for name, path in cases:
            with self.subTest(name):
                Site.seen.clear()
                self.agent("click_element", ref=self.element(name))
                row = self.held()[0]
                self.assertEqual((row["method"], row["url"]), ("GET", self.url + path))
                time.sleep(.3)
                self.assertEqual([p for p in Site.seen if path in p], [])
                self.owner("decide", request=row["id"], allow=False)
                self.owner("navigate", url=self.url + "/next")
                self.title("Next")
                self.owner("navigate", url=self.url + "/links")
                self.title("Links")
        Site.seen.clear()
        self.agent("click_element", ref=self.element("Read"))  # Reading data and showing a picture named after an action are not held.
        self.assertTrue(self.settle(lambda: {"/api/items?id=7", "/img/delete-icon.svg"} <= set(Site.seen)), Site.seen)
        self.agent("click_element", ref=self.element("Hop"))  # A harmless address that forwards to a harmful one.
        self.assertEqual(self.held()[0]["url"], self.url + "/orders/9/delete")
        self.assertNotIn("/orders/9/delete", Site.seen)
        self.owner("decide", request=self.held()[0]["id"], allow=True)
        self.assertTrue(self.settle(lambda: "/orders/9/delete" in Site.seen))
        self.owner("navigate", url=self.url + "/links")
        self.title("Links")
        self.agent("click_element", ref=self.element("List"))
        self.title("Next")

    def test_an_agent_cannot_type_a_harmful_address_either(self):
        Site.seen.clear()
        self.owner("open", url=self.url)
        self.title("Shop")
        self.hand_over(changes="ask")
        for operation in ("navigate", "open", "new_tab"):
            with self.subTest(operation):
                began = time.monotonic()
                self.agent(operation, url=self.url + "/orders/1/delete")
                self.held()
                self.assertLess(time.monotonic() - began, 5)
                self.owner("decide", request=self.held()[0]["id"], allow=False)
        self.assertFalse([p for p in Site.seen if "delete" in p])
        self.owner("navigate", url=self.url + "/orders/1/delete?id=3")  # The owner's own address is the owner's decision.
        self.assertTrue(self.settle(lambda: "/orders/1/delete?id=3" in Site.seen))

    def test_the_owner_can_hold_every_page_load(self):
        self.owner("open", url=self.url + "/links")
        self.title("Links")
        self.hand_over(changes="every_page")
        self.agent("click_element", ref=self.element("Plain"))
        row = self.held()[0]
        self.assertEqual(row["url"], self.url + "/next")
        self.owner("decide", request=row["id"], allow=True)
        self.title("Next")

    def test_chromes_own_extensions_are_not_mistaken_for_adms(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        browser = self.sessions.items[self.project]
        browser.event("Target.attachedToTarget", {"sessionId": "GOOGLE", "waitingForDebugger": False,
                                                  "targetInfo": {"targetId": "G", "type": "service_worker", "url": "chrome-extension://nkeimhogjdpnpccoofpliimaahmaaome/thunk.js"}}, None)
        self.hand_over(changes="ask")
        self.assertIn("Order", [e["name"] for e in self.agent("inspect")["elements"]])

    def test_a_chrome_that_cannot_hold_live_connections_is_not_handed_over(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        self.sessions.items[self.project].guard = None
        self.hand_over(changes="ask")
        with self.assertRaisesRegex(ValueError, "cannot hold"):
            self.agent("inspect")

    def test_addresses_that_act_are_told_from_addresses_that_read(self):
        acting = ("/logout", "/sign-out", "/users/7/delete", "/api/cancelOrder?id=1", "/item?delete=1", "/item?action=archive", "/graphql?query=mutation{x}",
                  "/confirm?token=a", "/x?mode=delete", "/DeleteUser.aspx", "/%64elete/1")
        reading = ("/", "/orders/7", "/dashboard?tab=logs&page=2", "/search?q=delete+user", "/deployments", "/settings/general", "/undeleted")
        for path in acting:
            self.assertTrue(web.acts("https://a.b" + path), path)
        for path in reading:
            self.assertFalse(web.acts("https://a.b" + path, page=True), path)
        self.assertTrue(web.acts("https://a.b/go?x=1", page=True))  # A page address with a value ADM does not know.
        self.assertFalse(web.acts("https://a.b/go?x=1", "Fetch"))
        self.assertFalse(web.acts("https://a.b/icons/delete.svg", "Image"))
        self.assertTrue(web.acts("https://a.b/icons/delete", "Image"))

    def test_the_owners_sign_in_window_has_no_adm_extension(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        self.assertTrue(self.sessions.items[self.project].guard)
        self.owner("close")
        saved = "".join((web.folder(self.project) / "Default" / name).read_text(errors="replace") for name in ("Preferences", "Secure Preferences")
                        if (web.folder(self.project) / "Default" / name).exists())
        self.assertNotIn("browser-guard", saved)

    def test_an_allowed_change_goes_through_once(self):
        Site.changes.clear()
        self.owner("open", url=self.url + "/act")
        self.title("Act")
        self.hand_over(changes="ask")
        for expected in (["button"], ["button", "button"]):
            self.agent("click_element", ref=self.element("Continue"))
            self.owner("decide", request=self.held()[0]["id"], allow=True)
            deadline = time.monotonic() + 5
            while Site.changes != expected and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertEqual(Site.changes, expected)

    def test_taking_control_back_blocks_what_is_held_and_frees_the_owner(self):
        Site.changes.clear()
        self.owner("open", url=self.url + "/act")
        self.title("Act")
        self.hand_over(changes="ask")
        self.agent("click_element", ref=self.element("Continue"))
        self.held()
        web.set_agents(self.project, [])
        self.assertEqual(self.owner("status")["held"], [])
        time.sleep(.3)
        self.assertEqual(Site.changes, [])
        box = {e["name"]: e["box"] for e in self.owner("inspect")["elements"]}["Continue"]
        self.owner("click", x=box[0] + 5, y=box[1] + 5)
        time.sleep(.5)
        self.assertEqual(Site.changes, ["button"])

    def test_page_dialogs_never_freeze_the_browser(self):
        self.owner("open", url=self.url + "/ask")
        self.title("Ask")
        box = self.owner("inspect")["elements"][0]["box"]
        self.owner("click", x=box[0] + 5, y=box[1] + 5)
        self.assertEqual(self.owner("status")["dialog"], "Sure?")
        self.hand_over()
        with self.assertRaisesRegex(ValueError, "owner must answer"):
            self.agent("inspect")
        self.owner("dialog", accept=True)
        self.title("yes")

    def test_sign_in_opens_an_ordinary_window_with_nothing_attached(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        self.hand_over()
        launched = []
        with patch.object(web, "launch", lambda argv, **extra: launched.append(argv) or web.subprocess.Popen(["sleep", "30"])):
            self.assertEqual(self.owner("sign_in")["state"], "owner_window")
        self.assertFalse([a for a in launched[0] if "remote-debugging" in a or "headless" in a or "automation" in a], launched)
        self.assertIn(f"--user-data-dir={web.folder(self.project)}", launched[0])
        with self.assertRaisesRegex(ValueError, "signing in"):
            self.agent("screenshot")
        self.assertEqual(web.control(self.project)["sites"], [])  # Handing over again is a fresh decision.
        self.assertEqual(self.owner("sign_in_done")["state"], "open")
        with self.assertRaisesRegex(ValueError, "sign_in"):
            self.hand_over() or self.agent("sign_in")

    def test_unsupported_fields_and_operations_are_refused(self):
        self.owner("open", url=self.url)
        for operation, fields in (("evaluate", {"code": "1"}), ("click", {"x": 1}), ("click", {"x": -1, "y": 0}), ("key", {"key": "F12"}), ("type", {"text": ""})):
            with self.subTest(operation), self.assertRaises(ValueError):
                self.owner(operation, **fields)

    def test_a_crashed_browser_is_reported_and_reopens(self):
        self.owner("open", url=self.url)
        self.title("Shop")
        self.sessions.items[self.project].process.kill()
        time.sleep(.5)
        self.assertEqual(self.owner("status")["state"], "closed")
        self.owner("open", url=self.url)
        self.title("Shop")

    def test_the_helper_serves_one_browser_to_separate_processes(self):
        with patch.dict(os.environ, {"ADM_DATA_DIR": str(self.root), "ADM_CHROME": str(self.root / "chrome"), "HOME": str(self.root / "home")}), \
                patch.object(live, "SOCKET", self.root / "live.sock"):
            view = live.request("browser", self.project, "open", {"url": self.url})
            try:
                self.assertEqual(live.request("browser", self.project, "status", {})["state"], "open")
                with urllib.request.urlopen(view["view"], timeout=10) as stream:
                    self.assertIn(b"--admframe", stream.read(400))
                with self.assertRaises(urllib.error.HTTPError):
                    urllib.request.urlopen(view["view"].replace("/video/", "/video/0"), timeout=5)
                with self.assertRaisesRegex(ValueError, "owner has control"):
                    live.request("browser", self.project, "screenshot", {}, agent=True)
            finally:  # Inside the isolated state. Outside it, this would reach the real ADM.
                live.request("browser", self.project, "close", {})

    def test_always_allow_opens_the_browser_to_claude_only_and_holds_what_is_live(self):
        import adm_always as always
        with store.database() as db:
            store.put_setting(db, always.KEY, {self.project: {"since": 1}})
        claude = lambda operation, **fields: self.sessions.operate(self.project, operation, fields, agent="always")
        press = lambda name: claude("click_element", ref=next(e["ref"] for e in claude("inspect")["elements"] if e["name"] == name))
        changed = lambda: [row for row in Site.changes if row == "button"]
        Site.changes.clear()
        claude("open", url=self.url + "/act")
        self.title("Act")
        press("Continue")  # Nobody said yet that this is a test backend.
        time.sleep(1)
        self.assertEqual((changed(), claude("status")["held"]), ([], 1))
        self.sessions.items[self.project].decide(next(iter(self.sessions.items[self.project].held)), False)
        setup.save(self.project, backend="test")
        claude("reload")
        self.title("Act")
        press("Continue")
        deadline = time.monotonic() + 10
        while not changed() and time.monotonic() < deadline:
            time.sleep(.1)
        self.assertEqual(len(changed()), 1)
        with patch.object(web, "console", lambda url: True):  # The same button, on a site that manages live things.
            press("Continue")
            time.sleep(1)
        self.assertEqual(len(changed()), 1)
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("screenshot")

    def test_upgrading_grants_nobody_the_browser(self):
        self.assertIn("control_browser", permissions.OPERATIONS)
        self.assertNotIn("control_browser", permissions.FULL | permissions.ROUTINE)


if __name__ == "__main__":
    unittest.main()
