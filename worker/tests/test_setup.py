"""Autopilot's setup: what is checked, what READY means, and what a job is told."""
import json
import subprocess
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

    def test_only_a_claude_plan_counts_as_signed_in(self):
        for value, expected in (({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "max"}, True), ({"loggedIn": True, "authMethod": "api_key"}, False),
                                ({"loggedIn": True, "authMethod": "console"}, False), ({"loggedIn": False, "authMethod": "none"}, False)):
            with patch.object(setup, "output", return_value=(0, json.dumps(value))):
                self.assertEqual(setup.signed_in("claude")[0], expected, value)

    def test_macos_questions_are_seen_by_program_name(self):
        done = (0, json.dumps(["Finder", "SecurityAgent", "UserNotificationCenter", "SecurityAgent"]))
        with patch.object(setup.sys, "platform", "darwin"), patch.object(setup, "output", return_value=done):
            self.assertEqual(setup.popups(), ["SecurityAgent", "UserNotificationCenter"])
        with patch.object(setup.sys, "platform", "darwin"), patch.object(setup, "output", return_value=None):
            self.assertEqual(setup.popups(), [])


class RealItemsTests(Case):
    def test_every_item_can_be_checked_here(self):
        with patch.object(setup, "output", side_effect=lambda *argv, **more: (0, "2.1.358 (Claude Code)")):
            items = setup.status()["items"]
        self.assertTrue(all(item["status"] in ("ok", "todo", "unknown", "extra") for item in items))
        self.assertGreater(len(items), 12)


if __name__ == "__main__":
    unittest.main()
