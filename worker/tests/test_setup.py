"""Autopilot's setup: what is checked, what READY means, and what a job is told."""
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import adm_autopilot as autopilot
import adm_setup as setup
from test_autopilot import Case


class SetupTests(Case):
    def setUp(self):
        super().setUp()
        self.mac = [("host", "ADM", "ADM may work on this Mac", "ok", "", None)]
        self.replace(setup, "mac", lambda: iter(self.mac))
        self.replace(autopilot, "claude", lambda: "/bin/false")

    def test_ready_needs_every_item_and_a_clean_rehearsal_of_this_version(self):
        self.assertFalse(setup.status()["ready"])
        job = setup.rehearse(self.a, True)["rehearsal"]["job"]
        autopilot.change(job, state="done", tasks=[{"title": "Shell", "done": True}])
        self.assertTrue(setup.status()["ready"])
        for spoiled in ({"popups": ["UserNotificationCenter"]}, {"blocked": [{"what": "No emulator", "needed": "x"}]}, {"tasks": [{"title": "Shell", "done": False}]},
                        {"refused": [{"what": "sudo"}]}, {"tasks": []}, {"state": "failed"}):
            clean = {name: autopilot.row(job).get(name, []) for name in spoiled}
            autopilot.change(job, **spoiled)
            self.assertFalse(setup.status()["ready"], spoiled)
            autopilot.change(job, **clean)
        self.assertTrue(setup.status()["ready"])
        with patch.object(setup, "version", lambda: ["another", ""]):
            self.assertFalse(setup.status()["ready"])
        self.mac = [("host", "ADM", "ADM may work on this Mac", "todo", "", "Turn on")]
        self.assertFalse(setup.status()["ready"])

    def test_until_the_owner_names_a_test_backend_jobs_only_look(self):
        self.assertIn("Only look", setup.facts(self.a))
        setup.save(self.a, backend="live")
        self.assertIn("Only look", setup.facts(self.a))
        setup.save(self.a, backend="test", accounts="Two users")
        self.assertIn("TEST backend", setup.facts(self.a))
        self.assertIn("Two users", setup.facts(self.a))
        self.assertIn("Only look", setup.facts(self.b))
        with self.assertRaisesRegex(ValueError, "without a password"):
            setup.save(self.a, accounts="password=hunter2hunter2")
        with self.assertRaises(ValueError):
            setup.save(self.a, backend="other")

    def test_a_job_gets_the_named_websites_and_gives_them_back(self):
        import adm_profiles as profiles
        import adm_web as web
        self.replace(profiles, "ROOT", self.base / "state") if hasattr(profiles, "ROOT") else None
        job = autopilot.start(self.a, "Test it", True)["id"]
        given = lambda: web.control(self.a)
        autopilot.browse(autopilot.row(job), True)
        self.assertEqual(given()["sites"], [])
        for backend, sites, changes in (("test", ["gotrif.com"], "allow"), ("live", ["gotrif.com"], "ask"), ("test", ["gotrif.com", "supabase.com"], "ask"), ("test", ["app.supabase.com"], "ask")):
            setup.save(self.a, backend=backend, sites=sites)
            autopilot.browse(autopilot.row(job), True)
            self.assertEqual((given()["changes"], given()["sites"]), (changes, sorted("https://" + name for name in sites)))
            autopilot.browse(autopilot.row(job), False)
            self.assertEqual(given()["sites"], [])
        web.set_agents(self.a, ["example.com"])  # What the owner handed over himself stays as it is.
        autopilot.browse(autopilot.row(job), True)
        autopilot.browse(autopilot.row(job), False)
        self.assertEqual(given()["sites"], ["https://example.com"])

    def test_only_a_claude_plan_counts_as_signed_in(self):
        for value, expected in (({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "max"}, True), ({"loggedIn": True, "authMethod": "api_key"}, False),
                                ({"loggedIn": True, "authMethod": "console"}, False), ({"loggedIn": False, "authMethod": "none"}, False)):
            with patch.object(setup, "output", return_value=(0, json.dumps(value))):
                self.assertEqual(setup.signed_in("claude")[0], expected, value)

    def test_macos_questions_are_seen_by_program_name(self):
        with patch.object(setup.sys, "platform", "darwin"), patch.object(setup, "windows", return_value=["Finder", "SecurityAgent", "UserNotificationCenter", "SecurityAgent"]):
            self.assertEqual(setup.popups(), ["SecurityAgent", "UserNotificationCenter"])
        for problem in (ValueError("No list"), OSError("No library")):  # It said "no question" here before, without having looked.
            with patch.object(setup.sys, "platform", "darwin"), patch.object(setup, "windows", side_effect=problem):
                self.assertEqual(setup.popups(), [setup.UNREADABLE])

    @unittest.skipUnless(sys.platform == "darwin", "Reads the real windows of a Mac")
    def test_the_names_of_real_windows(self):
        self.assertTrue(any(setup.windows()))


class RealItemsTests(Case):
    def test_claude_code_is_only_asked_for_when_autopilot_is_on(self):
        import adm_store as store
        for on in (False, True):
            with store.database() as db:
                store.put_setting(db, autopilot.KEY + "_enabled", on)
            with patch.object(setup, "output", side_effect=lambda *argv, **more: (0, "{}")), patch.object(autopilot, "claude", lambda: "/bin/false" if on else self.fail("Not needed")):
                found = {item["id"] for item in setup.status()["items"]}
            self.assertEqual({"claude", "claude_login", "credits"} & found, {"claude", "claude_login", "credits"} if on else set())

    def test_every_item_can_be_checked_here(self):
        with patch.object(setup, "output", side_effect=lambda *argv, **more: (0, "2.1.358 (Claude Code)")):
            items = setup.status()["items"]
        self.assertTrue(all(item["status"] in ("ok", "todo", "unknown", "extra") for item in items))
        self.assertGreater(len(items), 12)


if __name__ == "__main__":
    unittest.main()
