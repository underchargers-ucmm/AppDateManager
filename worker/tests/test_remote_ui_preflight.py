"""Focused tests for ADM's scoped UI mailbox and Expo config preflight."""
import contextlib
import json
import pathlib
import sys
import sqlite3
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import adm_worker as worker
from adm_process import Failed


class UiMailboxTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        @contextlib.contextmanager
        def database():
            with self.db:
                yield self.db
        self.addCleanup(self.db.close)
        db_patch = patch.object(worker, "database", database)
        project_patch = patch.object(worker, "project_row", side_effect=lambda db, project: {"id": project})
        db_patch.start()
        project_patch.start()
        self.addCleanup(db_patch.stop)
        self.addCleanup(project_patch.stop)

    def call(self, action, project="p1", **data):
        return worker.ui_control("ui_control_" + action, {"project": project, **data})

    def connect(self):
        self.call("enable", enabled=True)
        self.call("poll", page="Dashboard", ready=True)

    def test_requires_local_authorization_and_active_desktop(self):
        with self.assertRaises(ValueError):
            self.call("submit", operation="navigate", value="Builds")
        self.call("enable", enabled=True)
        with self.assertRaises(ValueError):
            self.call("submit", operation="navigate", value="Builds")
        self.call("poll", page="Dashboard", ready=True)
        self.assertTrue(self.call("status")["connected"])

    def test_every_shared_page_opens_and_private_ones_need_the_mask(self):
        self.connect()
        for page in ("Browser", "AI Workspace", "Settings", "Testing"):
            with self.subTest(page):
                self.call("poll", page=page, ready=True)
                self.call("submit", operation="screenshot")
                command = self.call("poll", page=page, ready=True)["command"]
                with self.assertRaisesRegex(ValueError, "privacy mask"):
                    self.call("capture", id=command["id"], redacted=False)
                self.call("ack", id=command["id"], applied=False, page=page)
        for page in ("Accounts", "Terminal", "Files"):
            with self.subTest(page), self.assertRaisesRegex(ValueError, "stay with the owner"):
                self.call("submit", operation="navigate", value=page)
        self.assertEqual(worker.ui_interaction("click", "", {"target": "tab-ai-access"}), {"target": "tab-ai-access"})
        for target in ("tab-", "tab-A", "approve", "project-archive", "tab-x;y"):
            with self.subTest(target), self.assertRaises(ValueError):
                worker.ui_interaction("click", "", {"target": target})

    def test_trusted_agent_mode_opens_the_window_until_the_owner_closes_it(self):
        with patch("adm_policy.all_on", lambda db: True):
            self.assertTrue(self.call("poll", page="Settings", ready=True)["enabled"])
            self.assertTrue(self.call("submit", operation="hierarchy"))
            self.call("enable", enabled=False)
            self.assertFalse(self.call("poll", page="Settings", ready=True)["enabled"])

    def test_all_projects_mailbox_requires_every_project_grant(self):
        self.db.execute("CREATE TABLE projects(id TEXT PRIMARY KEY)")
        self.db.executemany("INSERT INTO projects VALUES(?)", [("p1",), ("p2",)])
        self.db.commit()
        self.call("enable", project="*", enabled=True)
        self.call("poll", project="*", page="Dashboard", ready=True)
        with self.assertRaisesRegex(ValueError, "every configured project"):
            self.call("submit", operation="navigate", value="Builds", covers=["p1"])
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            self.call("submit", project="*", operation="navigate", value="Builds")
        with self.assertRaisesRegex(ValueError, "Unsupported"):
            self.call("enable", project="*", enabled=True, _actor={"source": "mcp"})
        cmd = self.call("submit", operation="navigate", value="Builds", covers=["p1", "p2"])
        self.assertEqual(self.call("poll", project="*", page="Dashboard", ready=True)["command"]["id"], cmd["id"])
        self.call("ack", project="*", id=cmd["id"], applied=True)
        self.assertEqual(self.call("status", project="p2", covers=["p1", "p2"])["command"]["state"], "applied")
        # A live project-specific mailbox takes precedence over All Projects.
        self.connect()
        self.assertIsNone(self.call("status", covers=[])["command"])

    def test_dispatch_ack_and_project_isolation(self):
        self.connect()
        cmd = self.call("submit", operation="log_filter", value="error")
        with self.assertRaises(ValueError):
            self.call("submit", operation="navigate", value="Builds")
        self.assertIsNone(self.call("poll", project="p2", page="Dashboard", ready=True)["command"])
        self.assertIsNone(self.call("poll", page="Dashboard", ready=False)["command"])
        dispatched = self.call("poll", page="Dashboard", ready=True)["command"]
        self.assertEqual(dispatched["id"], cmd["id"])
        self.assertIsNone(self.call("poll", page="Dashboard", ready=True)["command"])
        self.call("ack", id=cmd["id"], applied=True)
        self.assertEqual(self.call("status")["command"]["state"], "applied")

    def test_projects_evidence_and_enrollment_interactions_keep_local_consent(self):
        self.connect()
        self.call("poll", page="Projects", ready=True)
        with self.assertRaises(ValueError):
            self.call("submit", operation="click", interaction={"target": "project-submit"})
        request = self.call("submit", operation="click", interaction={"target": "project-enroll"})
        self.assertIsNone(self.call("poll", page="Projects", ready=True, interactive=False)["command"])
        self.assertEqual(self.call("poll", page="Projects", ready=True, interactive=True)["command"]["id"], request["id"])
        self.call("ack", id=request["id"], applied=True, page="Projects")
        request = self.call("submit", operation="hierarchy")
        self.assertEqual(self.call("poll", page="Projects", ready=True, interactive=False)["command"]["id"], request["id"])
        self.call("ack", id=request["id"], applied=True, page="Projects")
        request = self.call("submit", operation="screenshot")
        self.call("poll", page="Projects", ready=True, interactive=False)
        with self.assertRaisesRegex(ValueError, "privacy mask"):
            self.call("capture", id=request["id"], redacted=False)

    def test_protected_screens_and_unknown_operations_are_denied(self):
        self.connect()
        for operation, value in [("navigate", "Credentials"), ("navigate", "Terminal"), ("shell", "ls"), ("log_filter", "x"*121)]:
            with self.assertRaises(ValueError):
                self.call("submit", operation=operation, value=value)

    def test_expiry_and_local_stop(self):
        with patch.object(worker.time, "time", return_value=1000):
            self.connect()
            self.call("submit", operation="navigate", value="Builds")
        with patch.object(worker.time, "time", return_value=1016):
            self.assertEqual(self.call("status")["command"]["state"], "expired")
            self.assertIsNone(self.call("poll", page="Dashboard", ready=True)["command"])
        self.call("enable", enabled=False)
        self.assertFalse(self.call("status")["enabled"])


class ExpoPreflightTests(unittest.TestCase):
    def setUp(self):
        self.runner = Mock()
        self.project = {"adapter": "expo", "commands": {"build": []}, "android": {"package": "com.example.app"}}

    def test_uses_actual_expo_config_without_logging_values(self):
        self.runner.text.return_value = json.dumps({"android": {"package": "com.example.app"}, "extra": {"sensitive": "secret-marker"}})
        worker.expo_config_preflight(self.runner, ".", self.project)
        self.assertTrue(self.runner.text.call_args.kwargs["quiet"])
        self.assertNotIn("secret-marker", str(self.runner.log.call_args))

    def test_bad_config_and_package_fail_closed(self):
        self.runner.text.side_effect = Failed("config error")
        with self.assertRaises(worker.ConfigurationBlocked):
            worker.expo_config_preflight(self.runner, ".", self.project)
        self.runner.text.side_effect = None
        self.runner.text.return_value = '{"android":{"package":"com.example.preview"}}'
        with self.assertRaises(worker.ConfigurationBlocked):
            worker.expo_config_preflight(self.runner, ".", self.project)

    def test_other_adapters_and_custom_build_commands_are_unchanged(self):
        worker.expo_config_preflight(self.runner, ".", {**self.project, "adapter": "web"})
        worker.expo_config_preflight(self.runner, ".", {**self.project, "commands": {"build": ["custom"]}})
        self.runner.text.assert_not_called()


if __name__ == "__main__":
    unittest.main()
