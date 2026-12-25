"""Recording, replaying and checking QA scenarios: the browser in real Chrome, devices against the stand-in ADB."""
import json
import time
import unittest
from unittest.mock import patch

import adm_devices as devices
import adm_scenarios as scenarios
import adm_web as web
import test_touch as device_fixture
import test_web_browser as browser_fixture

browser_fixture.PAGES["/form"] = """<title>Form</title><label>Name <input id=n></label><button onclick="document.getElementById('o').textContent='Hello '+document.getElementById('n').value">Greet</button>
    <button onclick="document.getElementById('o').textContent='Second'">Greet</button><p id=o></p><a href="/login">Account</a><button onclick="fetch('/change?by=scenario',{method:'POST'})">Store</button>"""
browser_fixture.PAGES["/broken"] = browser_fixture.PAGES["/form"].replace("'Hello '", "'Goodbye '").replace("<title>Form", "<title>Broken")


class Shared:
    """What both kinds of target need."""
    def scenario(self, operation, agent=False, **fields):
        return self.runner.operate(self.owned, operation, fields, agent=agent)

    def played(self, seconds=30):
        deadline = time.monotonic() + seconds
        while (state := self.scenario("status"))["run"] and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertIsNone(state["run"], state["run"])
        return state["history"][0]

    def saved(self, name):
        return next(row["id"] for row in self.scenario("status")["scenarios"] if row["name"] == name)


class BrowserScenarioTests(Shared, browser_fixture.BrowserTests):
    def setUp(self):
        super().setUp()
        self.owned = self.project
        handle = patch.object(scenarios, "ROOT", self.root)
        handle.start()
        self.addCleanup(handle.stop)
        self.runner = scenarios.Runner({"browser": self.sessions})
        self.addCleanup(self.runner.close)

    def record(self, name="Greeting"):
        self.owner("open", url=self.url + "/form")
        self.title("Form")
        self.scenario("record", name=name, target="browser")
        self.owner("click", **self.middle("Name"))
        for letter in "Ana":
            self.owner("type", text=letter)
        self.owner("click", **self.middle("Greet"))
        self.scenario("check", kind="shows", text="Hello Ana")

    def test_the_owners_steps_are_recorded_and_replayed_with_checks_and_pictures(self):
        self.record()
        steps = self.scenario("status")["recording"]["steps"]
        self.assertEqual([s["do"] for s in steps], ["open", "click", "type", "click", "check"])
        self.assertEqual((steps[2]["text"], steps[3]["element"]), ("Ana", {"name": "Greet", "tag": "button", "nth": 0}))
        self.scenario("finish")
        self.owner("navigate", url=self.url + "/next")
        self.title("Next")
        self.scenario("play", scenario=self.saved("Greeting"), device="")
        run = self.played()
        self.assertEqual((run["state"], run["done"], run["by"]), ("passed", 5, "owner"), run)
        found = self.scenario("evidence", run=run["id"])
        self.assertTrue(found["pictures"])
        self.assertTrue(self.scenario("picture", run=run["id"], name=found["pictures"][-1])["png"])

    def test_the_second_of_two_equal_buttons_is_found_again(self):
        self.owner("open", url=self.url + "/form")
        self.title("Form")
        self.scenario("record", name="Second", target="browser")
        box = [e["box"] for e in self.owner("inspect")["elements"] if e["name"] == "Greet"][1]
        self.owner("click", x=box[0] + 5, y=box[1] + 5)
        self.scenario("check", kind="shows", text="Second")
        self.scenario("finish")
        self.scenario("play", scenario=self.saved("Second"), device="")
        self.assertEqual(self.played()["state"], "passed")

    def test_a_failed_check_keeps_evidence(self):
        self.record()
        self.scenario("finish")
        with patch.dict(browser_fixture.PAGES, {"/form": browser_fixture.PAGES["/broken"]}), patch.object(scenarios, "PATIENCE", 1):
            self.scenario("play", scenario=self.saved("Greeting"), device="")
            run = self.played()
        self.assertEqual((run["state"], run["done"]), ("failed", 4))
        self.assertIn("Hello Ana", run["problem"])
        found = self.scenario("evidence", run=run["id"])
        self.assertIn("Goodbye Ana", found["screen"])
        self.assertTrue(found["address"].endswith("/form"))
        self.assertTrue(any(r["url"].endswith("/form") for r in found["requests"]))
        self.assertIn("failure.png", found["pictures"])
        self.assertEqual(self.scenario("status")["scenarios"][0]["last"], "failed")

    def test_sign_in_pages_and_secrets_are_never_recorded(self):
        self.record("Private")
        self.owner("click", **self.middle("Account"))
        self.title("Sign in")
        self.owner("click", **self.middle("Password"))
        self.owner("type", text="hunter2")
        self.scenario("finish")
        text = "".join(p.read_text() for p in (self.root / "scenarios").rglob("*.json"))
        self.assertNotIn("hunter2", text)
        steps = self.scenario("steps", scenario=self.saved("Private"))["steps"]
        self.assertEqual([s["do"] for s in steps[-2:]], ["click", "owner"])
        self.scenario("play", scenario=self.saved("Private"), device="")
        deadline = time.monotonic() + 20
        while not (run := self.scenario("status")["run"]) or run["state"] != "waiting":
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.05)
        self.scenario("stop")
        run = self.played()
        self.assertEqual(run["state"], "stopped")
        self.assertNotIn("failure.png", self.scenario("evidence", run=run["id"])["pictures"])  # No picture of a sign-in page.

    def test_an_agents_replay_obeys_the_hand_over_and_waits_for_held_changes(self):
        browser_fixture.Site.changes.clear()
        self.owner("open", url=self.url + "/form")
        self.title("Form")
        self.scenario("record", name="Store", target="browser")
        self.owner("click", **self.middle("Store"))
        self.scenario("finish")
        self.assertTrue(self.settle(lambda: browser_fixture.Site.changes == ["scenario"]))  # The owner's own click arrived.
        browser_fixture.Site.changes.clear()
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.scenario("play", agent=True, scenario=self.saved("Store"), device="")
        self.hand_over(changes="ask")
        self.scenario("play", agent=True, scenario=self.saved("Store"), device="")
        row = self.held()[0]
        self.assertEqual(browser_fixture.Site.changes, [])
        self.assertTrue(self.settle(lambda: self.scenario("status")["run"]["state"] == "waiting"))
        self.owner("decide", request=row["id"], allow=True)
        self.assertEqual((self.played()["state"], browser_fixture.Site.changes), ("passed", ["scenario"]))
        with self.assertRaisesRegex(ValueError, "Only the owner"):
            self.scenario("delete", agent=True, scenario=self.saved("Store"))

    def test_steps_can_be_taken_back_and_projects_stay_apart(self):
        self.record()
        self.scenario("undo")
        self.assertEqual(len(self.scenario("status")["recording"]["steps"]), 4)
        with self.assertRaisesRegex(ValueError, "not there now"):
            self.scenario("check", kind="shows", text="Something else")
        with self.assertRaisesRegex(ValueError, "Finish or discard"):
            self.scenario("record", name="Another", target="browser")
        self.scenario("finish")
        other = browser_fixture.store
        with other.database() as db:
            second = other.save_project(db, {"name": "Other", "repo": str(self.root), "adapter": "web"})["id"]
        self.assertEqual(self.runner.operate(second, "status", {}, agent=False)["scenarios"], [])
        for bad in ("../" + self.project, "x", self.saved("Greeting") + "/.."):
            with self.assertRaises(ValueError):
                self.runner.operate(second, "steps", {"scenario": bad}, agent=False)

    def test_a_browser_grant_does_not_reach_device_scenarios(self):
        self.record()
        self.scenario("finish")
        for operation, fields in (("play", {"scenario": self.saved("Greeting")}), ("steps", {"scenario": self.saved("Greeting")})):
            scenarios.same_target(self.project, "browser", operation, fields, None)
            with self.assertRaisesRegex(ValueError, "uses the browser"):
                scenarios.same_target(self.project, "avd:X", operation, fields, None)

    def test_only_the_newest_runs_are_kept(self):
        self.record()
        self.scenario("finish")
        with patch.object(scenarios, "RUNS", 2):
            for _ in range(3):
                self.scenario("play", scenario=self.saved("Greeting"), device="")
                self.assertEqual(self.played()["state"], "passed")
        self.assertEqual(len(self.scenario("status")["history"]), 2)


class DeviceScenarioTests(Shared, device_fixture.AndroidTests):
    def setUp(self):
        super().setUp()
        self.owned = self.shop
        handle = patch.object(scenarios, "ROOT", self.root)
        handle.start()
        self.addCleanup(handle.stop)
        self.runner = scenarios.Runner({"device": self.screens})
        self.addCleanup(self.runner.close)

    def test_android_steps_find_elements_by_what_they_say(self):
        self.do("open")
        self.frame(device_fixture.AVD)
        self.scenario("record", name="Rename", target=device_fixture.AVD)
        self.do("click", x=50, y=20)
        self.do("type", text="Ana")
        self.scenario("check", kind="shows", text="Ana")
        steps = self.scenario("status")["recording"]["steps"]
        self.assertEqual([s["do"] for s in steps], ["launch", "click", "type", "check"])
        self.assertEqual(steps[1]["element"], {"text": "Name", "id": "", "nth": 0})
        self.scenario("finish")
        self.android(typed="Name")
        before = len(self.calls("adb"))
        self.scenario("play", scenario=self.saved("Rename"), device="")
        run = self.played()
        self.assertEqual(run["state"], "passed", run)
        self.assertIn(["emulator-5584", "shell", "input", "tap", "50", "20"], self.calls("adb")[before:])

    def test_a_replay_starts_from_a_closed_app(self):
        self.do("open")
        self.frame(device_fixture.AVD)
        self.scenario("record", name="Closed", target=device_fixture.AVD)
        self.do("click", x=50, y=20)
        self.scenario("finish")
        real = self.screens.items[f"{self.shop}-{device_fixture.AVD}"].driver.private
        with patch.object(device_fixture.touch.Android, "private", lambda driver: real() if any("am start" in " ".join(c) for c in self.calls("adb")[before:]) else True):
            before = len(self.calls("adb"))
            self.scenario("play", scenario=self.saved("Closed"), device="")
            self.assertEqual(self.played(15)["state"], "passed")

    def test_hidden_parts_of_a_list_are_not_elements(self):
        found = device_fixture.touch.ET.fromstring('<h><node text="Half" bounds="[189,349][605,166]"/><node text="Above" bounds="[0,-90][100,-10]"/><node text="Real" bounds="[0,-20][100,60]"/></h>')
        self.do("open")
        driver = self.screens.items[f"{self.shop}-{device_fixture.AVD}"].driver
        with patch.object(driver, "tree", lambda: found):
            self.assertEqual([(e["text"], e["box"]) for e in driver.elements()], [("Real", [0, 0, 100, 60])])

    def test_a_missing_element_fails_with_the_screen_and_the_logs(self):
        self.do("open")
        self.frame(device_fixture.AVD)
        self.scenario("record", name="Tap", target=device_fixture.AVD)
        self.do("click", x=50, y=20)
        self.scenario("finish")
        self.android(typed="Other")
        with patch.object(scenarios, "PATIENCE", .5):
            self.scenario("play", scenario=self.saved("Tap"), device="")
            run = self.played()
        self.assertEqual((run["state"], run["done"]), ("failed", 1))
        self.assertIn("Name", run["problem"])
        found = self.scenario("evidence", run=run["id"])
        self.assertIn("Other", found["screen"])
        self.assertTrue(found["logs"])
        self.assertNotIn("hunter2", json.dumps(found))

    def test_agents_need_the_device_handed_over(self):
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.scenario("record", agent=True, name="X", target=device_fixture.AVD)


for shared, own in ((BrowserScenarioTests, browser_fixture.BrowserTests), (DeviceScenarioTests, device_fixture.AndroidTests)):
    for name in [name for name in dir(own) if name.startswith("test_")]:
        setattr(shared, name, None)  # Only the fixture is shared.
del shared, own  # Or they would be collected again.

if __name__ == "__main__":
    unittest.main()
