"""Named browser profiles, in real Chrome where the browser itself matters."""
import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

import adm_full
import adm_host as host
import adm_profiles as profiles
import adm_store as store
import adm_web as web
import test_web_browser as fixture

fixture.PAGES.update({
    "/files": """<title>Files</title><a href="/report.csv" download>Report</a><input type=file id=one aria-label="One file" onchange="document.title='got '+[...this.files].map(f=>f.name+':'+f.size).join()">
        <button onclick="document.getElementById('one').click()">Attach</button>""",
    "/report.csv": "a,b\n1,2\n",
    "/popup": """<title>Popup</title><button onclick="const w=open('/consent','_blank','width=400,height=400');onmessage=e=>{document.title='signed in '+e.data}">Continue with GitHub</button>""",
    "/consent": "<title>Consent</title><button onclick=\"opener.postMessage('ok','*');window.close()\">Allow access</button>",
    "/dashboard": "<title>Dashboard</title><script>localStorage['supabase.dashboard.auth.token']=JSON.stringify({access_token:'SYNTHETIC-NOT-A-SECRET',user:{email:'dev@example.test'}})</script>",
})


class Case(unittest.TestCase):
    owner, agent, title, hand_over = (fixture.BrowserTests.__dict__[name] for name in ("owner", "agent", "title", "hand_over"))
    element = fixture.BrowserTests.element

    def setUp(self):
        fixture.BrowserTests.setUpClass.__func__(type(self))
        fixture.BrowserTests.setUp(self)
        folder = tempfile.TemporaryDirectory(prefix="adm-home-", ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.home = pathlib.Path(folder.name).resolve()
        handle = patch.object(host, "HOME", self.home)
        handle.start()
        self.addCleanup(handle.stop)
        self.first = self.project
        with store.database() as db:
            self.other = store.save_project(db, {"name": "Other", "repo": str(self.root), "adapter": "web"})["id"]

    def add(self, name, project="", who="agents", ident=None, **expected):
        fields = {"name": name, "project": self.first if project == "" else project, "who": who, "expected": expected}
        return profiles.save(ident, fields, profiles.every()["revision"])["saved"]

    def use(self, ident):
        """The helpers of the browser tests act on self.project."""
        self.project = ident


class RuleTests(Case):
    def test_a_project_keeps_the_browser_it_had(self):
        [row] = [p for p in profiles.every()["profiles"] if p["project"] == self.first]
        self.assertEqual((row["id"], row["name"], row["who"], row["in_use"]), (self.first, "Shop", "agents", True))
        self.assertEqual(profiles.for_agent(self.first, "tunnel"), self.first)

    def test_any_number_of_profiles_with_their_own_names(self):
        made = [self.add(f"GitHub {n}") for n in range(30)]
        self.assertEqual(len(profiles.every()["profiles"]), 32)
        for bad in ("github 3", "Shop", "", "a/b", "..", "x" * 41):
            with self.assertRaises(ValueError):
                self.add(bad)
        self.add("Renamed", ident=made[3])
        self.assertEqual(profiles.get(made[3])["name"], "Renamed")
        with self.assertRaisesRegex(ValueError, "Reload them"):
            profiles.save(None, {"name": "Late", "project": None, "who": "owner", "expected": {}}, 0)

    def test_an_ai_gets_only_what_the_owner_opened_for_this_project(self):
        claude, mine, theirs = self.add("Client A", who="claude"), self.add("Mine", who="owner"), self.add("Elsewhere", project=self.other)
        personal = self.add("Personal", project=None, who="owner")
        self.assertEqual(profiles.for_agent(self.first, "claude", "client a"), claude)
        for app, name in (("tunnel", "Client A"), ("unknown", "Client A"), ("claude", "Mine"), ("claude", "Elsewhere"), ("claude", "Personal"), ("claude", personal), ("claude", theirs)):
            with self.assertRaisesRegex(ValueError, "did not open"):
                profiles.for_agent(self.first, app, name)
        with self.assertRaisesRegex(ValueError, "Link the profile"):
            self.add("Loose", project=None, who="claude")
        profiles.choose(self.first, claude, profiles.every()["revision"])
        self.assertEqual(profiles.for_agent(self.first, "claude"), claude)
        with self.assertRaisesRegex(ValueError, "did not open"):
            profiles.for_agent(self.first, "tunnel")  # ChatGPT does not fall back to another profile by itself.
        with self.assertRaisesRegex(ValueError, "Link this profile"):
            profiles.choose(self.first, theirs, profiles.every()["revision"])
        with self.assertRaisesRegex(ValueError, "only for you"):
            web.set_agents(mine, ["https://github.com"])

    def test_closing_a_profile_to_ais_works_at_once(self):
        ident = self.add("Client A")
        web.set_agents(ident, [self.url])
        self.use(ident)
        self.owner("open", url=self.url)
        self.agent("inspect")
        self.add("Client A", who="owner", ident=ident)
        with self.assertRaisesRegex(ValueError, "keeps this browser profile"):
            self.agent("inspect")

    def test_deleting_removes_the_sign_ins_of_an_added_profile_only(self):
        ident = self.add("Old")
        profiles.choose(self.first, ident, profiles.every()["revision"])
        (web.folder(ident) / "Cookies").write_text("x")
        revision = profiles.every()["revision"]
        for args in ((ident, revision, False), (self.first, revision, True)):
            with self.assertRaises(ValueError):
                profiles.remove(*args)
        profiles.remove(ident, revision, True)
        self.assertEqual(list((self.root / "browser-workspace").iterdir()), [])
        self.assertEqual(profiles.chosen(self.first), self.first)
        with self.assertRaisesRegex(ValueError, "no longer exists"):
            self.sessions.operate(ident, "open", {"url": self.url}, agent=False)

    def test_downloads_have_one_folder_for_each_profile(self):
        one, two = self.add("Client: A".replace(":", "")), self.add("Client A!")
        folders = {profiles.downloads(profiles.get(ident)) for ident in (one, two, self.first)}
        self.assertEqual(len(folders), 3)
        self.assertEqual({path.parent for path in folders}, {self.home / "ADM Downloads"})
        before = profiles.downloads(profiles.get(one))
        self.add("New name", ident=one)
        self.assertEqual(profiles.downloads(profiles.get(one)), before)


@unittest.skipUnless(fixture.CHROME, "Google Chrome is not installed")
class ChromeTests(Case):
    def cookie(self, ident, login):
        self.sessions.items[ident].send("Storage.setCookies", cookies=[{"name": "dotcom_user", "value": login, "domain": ".github.com", "path": "/", "secure": True, "expires": time.time() + 9999}])
        self.sessions.items[ident].looked = 0

    def test_two_profiles_of_one_project_never_share_a_sign_in(self):
        one, two = self.add("Client A"), self.add("Client B")
        for ident, login in ((one, "client-a"), (two, "client-b")):
            self.use(ident)
            self.owner("open", url=self.url + "/cookie")
            self.title("new")
            self.cookie(ident, login)
        for ident, login in ((one, "client-a"), (two, "client-b")):  # Both are open at the same time.
            self.use(ident)
            self.assertEqual(self.owner("status")["profile"]["accounts"]["github"]["active"], login)
            self.owner("close")
            self.owner("open", url=self.url + "/cookie")
            self.title("kept")
        self.assertEqual({p["name"]: p["accounts"]["github"]["active"] for p in profiles.every()["profiles"] if p["project"] == self.first},
                         {"Client A": "client-a", "Client B": "client-b", "Shop": None})

    def test_an_ai_stops_when_the_wrong_account_is_signed_in(self):
        ident = self.add("Client A", github="Right-One")
        self.use(ident)
        self.owner("open", url=self.url)
        browser = self.sessions.items[ident]
        self.cookie(ident, "wrong-one")
        web.set_agents(ident, ["https://github.com"])
        with patch.object(browser, "current", lambda: "https://github.com/acme"), patch.object(browser, "refresh", lambda: None):
            with self.assertRaisesRegex(ValueError, "signed in to GitHub as wrong-one, but this project uses Right-One"):
                self.sessions.allow(ident, browser, "inspect", {})
            self.cookie(ident, "right-one")
            self.sessions.allow(ident, browser, "inspect", {})
        self.assertTrue(profiles.accounts(profiles.get(ident))["github"]["active"] == "right-one")

    def test_only_the_name_of_a_supabase_account_leaves_the_page(self):
        self.owner("open", url=self.url + "/dashboard")
        self.title("Dashboard")
        browser = self.sessions.items[self.first]
        with patch.object(browser, "current", lambda: "https://supabase.com/dashboard/projects"):
            browser.who()
        self.assertEqual(profiles.brief(self.first)["accounts"]["supabase"]["active"], "dev@example.test")
        with store.database() as db:
            self.assertNotIn("SYNTHETIC-NOT-A-SECRET", str([tuple(row) for row in db.execute("SELECT key,value FROM settings")]))

    def test_a_download_lands_in_the_profiles_own_folder(self):
        ident = self.add("Client A")
        self.use(ident)
        self.hand_over()
        web.set_agents(ident, [self.url], "allow")
        self.owner("open", url=self.url + "/files")
        self.title("Files")
        self.agent("click_element", ref=self.element("Report"))
        found = self.home / "ADM Downloads/Client A/report.csv"
        deadline = time.monotonic() + 10
        while not (found.exists() and self.agent("downloads")["downloads"][:1] and self.agent("downloads")["downloads"][0]["state"] == "done") and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual(found.read_text(), "a,b\n1,2\n")
        self.assertEqual(self.agent("downloads")["downloads"][0]["name"], "report.csv")

    def test_uploads_come_from_the_owner_or_from_the_project(self):
        work = self.home / "work"
        work.mkdir()
        (work / "logo.png").write_text("12345")
        (work / ".env").write_text("X=1")
        (self.home / "private.txt").write_text("mine")
        self.owner("open", url=self.url + "/files")
        self.title("Files")
        with self.assertRaisesRegex(ValueError, "upload button first"):
            self.owner("upload", paths=[str(work / "logo.png")])
        web.set_agents(self.first, [self.url], "allow")
        wanted = lambda: self.wait_for(lambda: self.owner("status")["file_wanted"])
        with patch.object(adm_full, "folders", lambda db, project: [work]):
            self.agent("click_element", ref=self.element("Attach"))
            self.assertEqual(wanted(), {"multiple": False})
            for bad in (self.home / "private.txt", work / ".env", work / "missing"):
                with self.assertRaises(ValueError):
                    self.agent("upload", paths=[str(bad)])
            self.agent("upload", paths=[str(work / "logo.png")])
            self.title("got logo.png:5")
        self.owner("reload")
        self.title("Files")
        self.owner("click_element", ref=next(e["ref"] for e in self.owner("inspect")["elements"] if e["name"] == "Attach"))
        wanted()
        self.owner("upload", paths=[str(self.home / "private.txt")])
        self.title("got private.txt:4")

    def wait_for(self, ready):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if value := ready():
                return value
            time.sleep(.05)
        self.fail("Timed out")

    def test_a_sign_in_popup_can_answer_the_page_that_opened_it(self):
        self.owner("open", url=self.url + "/popup")
        self.title("Popup")
        press = lambda name: self.owner("click_element", ref=next(e["ref"] for e in self.owner("inspect")["elements"] if e["name"] == name))
        press("Continue with GitHub")
        self.title("Consent")
        press("Allow access")
        self.title("signed in ok")
        self.assertEqual(len(self.owner("status")["tabs"]), 1)

    def test_the_ordinary_window_uses_the_same_profile_and_download_folder(self):
        ident = self.add("Client A")
        started = []

        class Window:
            def __init__(self, argv, **_):
                started.append(argv)

            def poll(self):
                return None if len(started) else 0

            def terminate(self):
                started.clear()

            def wait(self, timeout=None):
                return 0
        self.use(ident)
        with patch.object(web, "launch", Window):
            self.owner("sign_in")  # Also before the browser was ever opened.
            self.assertIn(f"--user-data-dir={self.root}/browser-workspace/{ident}", started[0])
            self.assertFalse([flag for flag in started[0] if "remote-debugging" in flag or "headless" in flag])
            self.assertIn(str(self.home / "ADM Downloads/Client A"), (self.root / f"browser-workspace/{ident}/Default/Preferences").read_text())
            self.assertEqual(self.owner("status")["state"], "owner_window")
            with self.assertRaisesRegex(ValueError, "signing in"):
                self.agent("inspect")


if __name__ == "__main__":
    unittest.main()
