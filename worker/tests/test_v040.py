"""Regression coverage for local profiles, private inputs and new scoped operations."""
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import adm_device_lab as lab
import adm_permissions as permissions
import adm_preflight as preflight
from adm_process import Failed
import adm_store
import adm_worker as worker


class PermissionTests(unittest.TestCase):
    def test_all_permission_catalog_includes_development_operations(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(adm_store, "ROOT", pathlib.Path(root)):
            with adm_store.database() as db:
                project = adm_store.save_project(db, {"name": "All grants", "repo": root})["id"]
            status = permissions.status("test-all")
            self.assertEqual(set(status["available_operations"]), permissions.OPERATIONS)
            self.assertIn("interactive_terminal", status["available_operations"])
            self.assertIn("publish_ota", status["available_operations"])
            self.assertFalse(permissions.grants("test-all"))
            saved = permissions.save("test-all", {project: status["available_operations"]}, 0)
            self.assertEqual(set(saved["projects"][project]), permissions.OPERATIONS)
            self.assertEqual(set(permissions.status("test-all")["project_diagnostics"][project]["granted"]), permissions.OPERATIONS)
            permissions.set_development(project, "read_only", 0, True)
            self.assertEqual(set(permissions.status("test-all")["project_diagnostics"][project]["granted"]), permissions.READ)
            permissions.set_development(project, "full_development", 1, True)
            self.assertEqual(set(permissions.status("test-all")["project_diagnostics"][project]["granted"]), permissions.OPERATIONS)

    def test_attachment_preserves_existing_configuration(self):
        previous = ('token: fake-secret\r\n'
                    'command: "/venv/bin/python \'/Applications/ADM.app/mcp_server.py\' '
                    '--allow fetch_repository --project test-id"\r\n')
        result, projects, operations, attached = permissions.edit_config(previous, "homebrew-arm")
        self.assertFalse(attached)
        self.assertEqual(projects, ["test-id"])
        self.assertEqual(operations, ["fetch_repository"])
        self.assertEqual(result.replace("--permission-profile homebrew-arm ", ""), previous)
        self.assertTrue(permissions.edit_config(result, "homebrew-arm")[3])
        with self.assertRaises(ValueError):
            permissions.edit_config(result + result, "homebrew-arm")

    def test_profile_changes_are_scoped_and_preset_keeps_approval_boundary(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(adm_store, "ROOT", pathlib.Path(temp)):
            with adm_store.database() as db:
                first = adm_store.save_project(db, {"name": "One", "repo": temp})["id"]
                second = adm_store.save_project(db, {"name": "Two", "repo": temp})["id"]
            permissions.save("test", {first: ["publish_ota"]}, 0)
            policy = permissions.save("test", {second: ["publish_ota"]}, 1, routine=True, selected=[first, second])
            self.assertIn("publish_ota", policy["projects"][first])
            self.assertNotIn("publish_ota", policy["projects"][second])
            self.assertIn("provision_emulators", policy["projects"][second])
            with self.assertRaisesRegex(ValueError, "changed"):
                permissions.save("test", {}, 1)

    def test_upgrade_diagnostics_preserve_grants_without_authorizing_new_tools(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(adm_store, "ROOT", pathlib.Path(temp)):
            with adm_store.database() as db:
                first = adm_store.save_project(db, {"name": "One", "repo": temp})["id"]
                second = adm_store.save_project(db, {"name": "Two", "repo": temp})["id"]
                adm_store.put_setting(db, permissions.key("test"), {
                    "revision": 7, "projects": {first: ["fetch_repository", "publish_ota"]},
                    "known_operations": ["fetch_repository", "publish_ota"],
                })
            before = permissions.status("test")
            self.assertEqual(before["projects"][first], ["fetch_repository", "publish_ota"])
            self.assertNotIn(second, before["project_diagnostics"])
            self.assertIn("prepare_project_workspace", before["new_routine"])
            self.assertIn("install_project_node", before["new_approval"])
            self.assertIn("prepare_project_workspace", before["project_diagnostics"][first]["missing_routine"])
            self.assertEqual(permissions.grants("test")["revision"], 7)
            current = permissions.save("test", {first: ["fetch_repository", "publish_ota", "prepare_project_workspace"]}, 7)
            self.assertEqual(current["revision"], 8)
            self.assertNotIn("install_project_node", current["projects"][first])
            self.assertEqual(permissions.status("test")["new_operations"], [])
            self.assertNotIn(second, current["projects"])

    def test_retired_grants_are_not_effective(self):
        result = permissions.operation_diagnostics({"fetch_repository", "retired_operation"}, {"fetch_repository"})
        self.assertEqual(result["granted"], ["fetch_repository"])
        self.assertEqual(result["unsupported"], ["retired_operation"])
        self.assertIn("install_project_node", result["missing_approval"])


class DesktopUpdateTests(unittest.TestCase):
    def test_manual_bundle_upgrade_reloads_old_worker_at_next_claim(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(adm_store, "ROOT", pathlib.Path(temp)), \
                mock.patch.object(worker, "START_WORKER_VERSION", "0.4.0"), \
                mock.patch.object(worker, "worker_active", return_value=True), \
                mock.patch.object(worker, "launch_agent_path", return_value=pathlib.Path(temp) / "none.plist"), \
                mock.patch.object(worker, "ensure_worker"):
            with mock.patch.object(worker.sys, "platform", "darwin"), mock.patch.object(worker, "launchctl", side_effect=AssertionError("The owner's login service")):
                for on in (True, False):  # A run with its own state never touches it.
                    with self.assertRaisesRegex(ValueError, "isolated state"):
                        worker.launch_agent(on)
            with adm_store.database() as db:
                adm_store.put_setting(db, "worker", {"pid": 123, "updated": 0})
                adm_store.put_setting(db, "paused", True)
            worker.call("desktop_start", {"current": "0.4.0"})
            self.assertEqual(worker.claim(once=True), "restart")
            with adm_store.database() as db:
                self.assertTrue(adm_store.setting(db, "paused", False))


class PreflightTests(unittest.TestCase):
    def test_file_inputs_are_literal_and_configured_env_wins(self):
        runner = mock.Mock(env={"BACKEND_URL": "https://pinned.example"})
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "local.env"
            path.write_text('BACKEND_URL=https://other.example\nKEY="fixture-only"\nIGNORED=skip\n')
            config = {"build_env_file": str(path), "required_env": ["BACKEND_URL", "KEY"]}
            self.assertEqual(preflight.file_environment(runner, config), {"KEY": "fixture-only"})
            runner.add_secret.assert_called_once_with("fixture-only")
            path.write_text("KEY=$(touch ./never)\n")
            with self.assertRaisesRegex(preflight.Blocked, "KEY"):
                preflight.file_environment(runner, config)

    def test_only_supported_transient_failures_retry(self):
        self.assertTrue(preflight.failure(Failed("Fetch", "connection reset"))["retryable"])
        self.assertFalse(preflight.failure(Failed("Fetch", "authentication failed"))["retryable"])
        self.assertFalse(preflight.failure(Failed("Test", "assertion failed"))["retryable"])
        self.assertEqual(preflight.expo_hint(Failed("Config", "Configure the reviewed production Supabase URL. One secret"))[0],
                         "backend_identity")
        self.assertNotIn("One secret", str(preflight.expo_hint(Failed("Config", "Configure the reviewed production Supabase URL. One secret"))))


class DeviceAndDesktopTests(unittest.TestCase):
    def test_synthetic_evidence_and_logcat_scope(self):
        self.assertEqual(lab.screen_size(lab.fixture_png("color-bars")), (320, 320))
        log = ("11-29 01:02:03.456  123  140 E App: IllegalStateException: secret\n"
               "11-29 01:02:03.457  321  140 I Unrelated: private\n")
        events = lab.logcat_events(log, "123", 200)
        self.assertEqual(events, [{"timestamp": "11-29 01:02:03.456", "level": "E",
                                   "tag": "App", "exception": "IllegalStateException"}])
        self.assertEqual(lab.network_status("Upload speed: 14400 bits/s\nDownload speed: 57600 bits/s\n"
                                             "Minimum latency: 50 ms\nMaximum latency: 125 ms"),
                         ("14.4:57.6", "50:125"))

    def test_input_vocabulary_blocks_os_targets_and_unbounded_routes(self):
        self.assertEqual(worker.ui_interaction("drag", "", {"source": "job-20", "target": "nav-builds"})["source"], "job-20")
        for operation, details in (("click", {"target": "nav-credentials"}), ("click", {"x": 400, "y": 20}),
                                   ("drag", {"source": "/tmp/file", "target": "nav-builds"}),
                                   ("scroll", {"region": "content", "pixels": 10000})):
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                worker.ui_interaction(operation, "", details)
        with self.assertRaisesRegex(ValueError, "120 seconds"):
            lab.validate_steps([{"role": "client", "action": "gps_route",
                                 "points": [{"latitude": 14, "longitude": 120, "seconds": 10}] * 13}])


if __name__ == "__main__":
    unittest.main()
