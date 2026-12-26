"""The link between ADM and its Chrome extension, with a stand-in for Chrome on the host's two pipes."""
import base64
import hashlib
import json
import os
import pathlib
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import adm_ai_bridge as bridge
import adm_chrome as chrome
import adm_store as store
import adm_worker as worker

HERE = pathlib.Path(chrome.__file__).resolve()


class ChromeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="adm-c")
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        handle = patch.object(chrome, "ROOT", self.root)
        handle.start()
        self.addCleanup(handle.stop)
        chrome.renew()

    def browser(self, reply, profile=None):
        """One Chrome profile. reply(message) gives the extension's answer, or None for silence."""
        process = subprocess.Popen([sys.executable, str(HERE), "host"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   env={**os.environ, "ADM_DATA_DIR": str(self.root)})
        self.seen = []

        def tell(message):
            data = json.dumps(message).encode()
            process.stdin.write(struct.pack("=I", len(data)) + data)
            process.stdin.flush()

        tell({"profile": profile})

        def extension():
            while message := chrome.read(process.stdout):
                self.seen.append(message)
                if "id" in message and (code := reply(message)):
                    tell({"id": message["id"], "result": code})

        threading.Thread(target=extension, daemon=True).start()

        def stop():
            process.stdin.close()
            process.wait(5)
            process.stdout.close()

        self.addCleanup(stop)
        path = self.root / f"chrome-{process.pid}.sock"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_UNIX) as probe:
                if path.exists() and probe.connect_ex(str(path)) == 0:
                    return path
            time.sleep(.02)
        self.fail("The host did not start.")

    def test_a_message_reaches_the_extension_and_only_a_known_code_returns(self):
        path = self.browser(lambda message: {"a": "CLICKED", "b": "page text"}[message["prompt"]])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(chrome.send("https://chatgpt.com/c/1", "a"), "CLICKED")
        self.assertEqual((self.seen[0]["url"], self.seen[0]["find"]), ("https://chatgpt.com/c/1", chrome.FIND))
        self.assertEqual(chrome.send("https://chatgpt.com/c/1", "b"), "UNCERTAIN")

    def test_the_profile_with_the_conversation_gets_it(self):
        self.browser(lambda message: "NO_TAB")
        self.assertEqual(chrome.send("u", "a"), "NO_TAB")
        self.browser(lambda message: "CLICKED")
        self.assertEqual(chrome.send("u", "a"), "CLICKED")

    def test_silence_is_uncertain_and_no_chrome_is_none(self):
        self.assertIsNone(chrome.send("u", "a"))
        with socket.socket(socket.AF_UNIX) as gone:
            gone.bind(str(self.root / "chrome-1.sock"))
        self.assertIsNone(chrome.send("u", "a"))
        self.assertFalse((self.root / "chrome-1.sock").exists())
        self.browser(lambda message: None)
        with patch.object(chrome, "WAIT", 1):
            self.assertEqual(chrome.send("u", "a"), "UNCERTAIN")

    def test_chrome_is_told_only_about_our_extension(self):
        chrome.install(self.root / "Chrome")
        saved = json.loads((self.root / "Chrome/NativeMessagingHosts" / (chrome.NAME + ".json")).read_text())
        self.assertEqual(saved["allowed_origins"], [f"chrome-extension://{chrome.EXTENSION}/"])
        self.assertEqual(pathlib.Path(saved["path"]).stat().st_mode & 0o777, 0o700)
        manifest = json.loads((HERE.parents[1] / "chrome-extension/manifest.json").read_text())
        ident = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
        self.assertEqual("".join(chr(ord("a") + int(digit, 16)) for digit in ident), chrome.EXTENSION)
        self.assertEqual(manifest["host_permissions"], ["https://chatgpt.com/*", "https://claude.ai/*", "https://github.com/*", "https://supabase.com/*"])
        self.assertNotIn("externally_connectable", manifest)  # No website may talk to it.
        self.assertNotIn("web_accessible_resources", manifest)
        bundle = json.loads((HERE.parents[1] / "src-tauri/tauri.conf.json").read_text())["bundle"]["resources"]
        self.assertEqual({item.name for item in chrome.SOURCE.iterdir()}, {pathlib.Path(name).name for name in bundle if "/chrome-extension/" in name})

    def test_an_update_of_adm_renews_the_copy_once(self):
        self.assertFalse(chrome.renew())
        (self.root / "chrome-extension/background.js").write_text("old")
        self.browser(lambda message: "OPEN")
        deadline = time.monotonic() + 5
        while not self.seen and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertEqual(self.seen, [{"reload": True}])
        self.assertFalse(chrome.renew())


class WindowTests(unittest.TestCase):
    """The owner's own Chrome, with a stand-in profile folder. No Chrome is started."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = pathlib.Path(folder.name).resolve()
        self.chrome = base / "Chrome"
        for name in ("Default", "Profile 2"):
            (self.chrome / name).mkdir(parents=True)
        self.state = {"info_cache": {"Default": {"name": "Personal"}, "Profile 2": {"name": "Client", "user_name": "private@example.test"}}}
        self.write()
        for handle in (patch.object(store, "ROOT", base / "adm"), patch.object(chrome, "ROOT", base), patch.object(bridge, "chrome_root", return_value=self.chrome)):
            handle.start()
            self.addCleanup(handle.stop)
        self.launch = patch.object(bridge, "launch_chrome").start()
        self.addCleanup(patch.stopall)
        with store.database() as db:
            db.execute("INSERT INTO projects(id,config) VALUES('p',?)", (store.encode({"name": "App"}),))

    def write(self):
        (self.chrome / "Local State").write_text(json.dumps({"profile": self.state}))

    def test_each_project_has_its_profile(self):
        found = chrome.windows()
        self.assertEqual([item["name"] for item in found["profiles"]], ["Client", "Personal"])
        self.assertNotIn("private@example.test", json.dumps(found))
        self.assertEqual(chrome.choose("p", "Profile 2")["projects"], [{"id": "p", "name": "App", "profile": "Profile 2"}])
        for project, ident in (("p", "Profile 9"), ("p", "../x"), ("other", "Default")):
            with self.subTest(ident=ident), self.assertRaises(ValueError):
                chrome.choose(project, ident)
        self.assertEqual(chrome.windows()["projects"][0]["profile"], "Profile 2")
        del self.state["info_cache"]["Profile 2"]  # Deleted in Chrome.
        self.write()
        self.assertIsNone(chrome.windows()["projects"][0]["profile"])
        self.assertIsNone(chrome.choose("p", None)["projects"][0]["profile"])

    def test_only_web_pages_in_a_profile_that_exists(self):
        chrome.show("Profile 2", "github.com/login")
        self.launch.assert_called_with("Profile 2", "https://github.com/login")
        chrome.show("Default", " ")
        self.launch.assert_called_with("Default")
        self.launch.reset_mock()
        for ident, address in (("Profile 9", ""), ("Default", "file:///etc/passwd"), ("Default", "javascript:alert(1)"), ("Default", "--load-extension=/tmp/x"), ("Default", "chrome://settings")):
            with self.subTest(address=address), self.assertRaises(ValueError):
                chrome.show(ident, address)
        self.launch.assert_not_called()

    def test_a_new_profile_never_takes_a_number_of_chrome_or_a_deleted_one(self):
        chrome.add()
        self.assertEqual(self.launch.call_args.args, ("Profile 1001",))
        self.state["info_cache"]["Profile 1001"] = {"name": "New"}
        (self.chrome / "Profile 1001").mkdir()
        self.write()
        chrome.choose("p", "Profile 1001")
        del self.state["info_cache"]["Profile 1001"]
        (self.chrome / "Profile 1001").rmdir()
        self.write()
        chrome.add()
        self.assertEqual(self.launch.call_args.args[0], "Profile 1002")
        self.assertIsNone(chrome.windows()["projects"][0]["profile"])

    def test_the_owner_checks_the_websites_of_a_profile(self):
        with self.assertRaisesRegex(ValueError, "Confirm"):
            chrome.allow("Profile 2", ["github.com"])
        chrome.allow("Profile 2", ["www.github.com", "https://vercel.com/x"], True)
        self.assertEqual(next(item for item in chrome.windows()["profiles"] if item["id"] == "Profile 2")["sites"], ["github.com", "vercel.com"])
        chrome.allow("Profile 2", ["github.com"])  # Taking one away needs no question.
        for wrong in (["*"], ["localhost"], ["http://github.com"], ["github.com:444"], ["file:///etc"], ["127.0.0.1"], "github.com"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                chrome.allow("Default", wrong, True)

    def test_a_profile_is_linked_only_when_the_extension_runs(self):
        real = chrome.until
        with patch.object(chrome, "until", side_effect=lambda ready, seconds: real(ready, 0)):
            with patch.object(chrome, "connected", return_value={}), self.assertRaisesRegex(ValueError, "not in this Chrome profile yet"):
                chrome.setup("Profile 2", "link")
            self.launch.assert_called_once_with("Profile 2")
            with patch.object(chrome, "connected", side_effect=[{None: 1}, {"Profile 2": 1}]):
                chrome.setup("Profile 2", "link", "vercel.com")
        self.assertEqual(self.launch.call_args.args[1], f"chrome-extension://{chrome.EXTENSION}/link.html#profile=Profile%202&site=vercel.com")
        with self.assertRaises(ValueError):
            chrome.setup("Profile 9", "link")

    def step(self, operation, reply=None, **fields):
        with patch.object(chrome, "exchange", side_effect=lambda ident, message, start=False: self.sent.append((ident, message)) or dict((reply or {}).get(message["do"], {"closed": True}))):
            return chrome.use("p", fields.pop("profile", None), operation, fields)

    def test_an_ai_stays_on_the_checked_websites(self):
        self.sent = []
        with self.assertRaisesRegex(ValueError, "not checked"):
            self.step("open", url="github.com")
        chrome.allow("Profile 2", ["github.com"], True)
        found = self.step("status")["profiles"]
        self.assertEqual([(item["name"], item["websites"]) for item in found], [("Client", ["github.com"])])  # The other profile is not named.
        for url in ("supabase.com", "https://github.com.evil.test", "http://github.com", "https://github.com/login", "https://github.com/settings/tokens", "javascript:alert(1)"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.step("open", url=url)
        with self.assertRaisesRegex(ValueError, "Say which"):
            self.step("open", url="github.com", profile="Personal")
        self.assertEqual(self.sent, [])
        secret = "ghp_" + "a" * 36
        page = {"tab": 4, "page": "https://github.com/x/y", "address": "https://github.com/x/y", "text": "key " + secret, "elements": [{"ref": 0, "name": secret}]}
        seen = self.step("open", {"open": page}, url="github.com/x/y", profile="client")
        self.assertNotIn(secret, json.dumps(seen))
        self.assertEqual(self.sent[-1], ("Profile 2", {"do": "open", "sites": ["github.com"], "url": "https://github.com/x/y"}))
        with self.assertRaisesRegex(ValueError, "sign in"):
            self.step("read", {"read": {**page, "page": "https://github.com/login"}}, tab=4)
        # A link is opened by its address, after the same checks.
        click = {"tab": 4, "page": page["page"], "ref": 0, "name": "Issues"}
        self.step("click", {"act": {"link": "https://github.com/x/y/issues"}, "go": page}, **click)
        self.assertEqual([message["do"] for _, message in self.sent[-2:]], ["act", "go"])
        for link in ("https://evil.test/", "https://github.com/logout", "https://github.com/x/y/settings/delete"):
            with self.subTest(link=link), self.assertRaises(ValueError):
                self.step("click", {"act": {"link": link}}, **click)
            self.assertEqual(self.sent[-1][1]["do"], "act")
        chrome.allow("Profile 2", [])
        with self.assertRaisesRegex(ValueError, "not checked"):
            self.step("read", tab=4)

    def test_what_the_owner_must_approve(self):
        steps = [{"do": "fill", "ref": 1, "name": "Title", "text": "Bug"}, {"do": "click", "ref": 2, "name": "Create"}]
        fields = {"tab": 4, "page": "https://github.com/x/y/issues/new", "steps": steps, "reason": "Create the issue Bug"}
        self.assertEqual(len(chrome.check("change", fields)), 2)
        with self.assertRaisesRegex(ValueError, "not checked"):
            chrome.changes("p", None, "change", fields)
        chrome.allow("Default", ["github.com"], True)
        self.assertIn("Create the issue Bug", chrome.changes("p", None, "change", fields))
        self.assertTrue(chrome.changes("p", None, "open", {"url": "github.com/x/y/delete"}))
        self.assertIsNone(chrome.changes("p", None, "open", {"url": "github.com/x/y"}))
        with self.assertRaisesRegex(ValueError, "allowed only"):
            chrome.changes("p", None, "change", {**fields, "page": "https://supabase.com/x"})
        for wrong in ({**fields, "steps": []}, {**fields, "reason": ""}, {**fields, "steps": [{"do": "run", "ref": 1, "name": "x"}]}, {**fields, "tab": "4"},
                      {**fields, "steps": [{"do": "click", "ref": 1}]}, {**fields, "sites": ["evil.test"]}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                chrome.check("change", wrong)
        import adm_policy as policy
        with patch.object(policy, "all_on", return_value=True):
            free = lambda given: policy.opened(None, "use_chrome", "control_browser", {"operation": "change", "fields": given})
            self.assertTrue(free(fields))
            self.assertFalse(free({**fields, "steps": [{"do": "click", "ref": 1, "name": "Upgrade to Pro"}]}))
            self.assertFalse(free({**fields, "page": "https://supabase.com/dashboard/org/x/billing"}))

    def test_only_the_owner_in_the_app(self):
        for action in ("chrome_windows", "chrome_choose", "chrome_open", "chrome_add", "chrome_allow", "chrome_setup", "chrome_state"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "local desktop settings"):
                worker.call(action, {"_actor": {"source": "mcp"}, "project": "p", "profile": "Default"})
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
