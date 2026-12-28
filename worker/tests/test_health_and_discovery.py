"""Health findings from the 0.5.21 inspection: explained audit gaps, login service state, tool discovery."""
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import unittest
import unittest.mock
from unittest.mock import patch

import adm_host as host
import adm_store as store
import adm_worker as worker

try:
    import mcp_server
except ImportError:
    mcp_server = None


def old_last_hash(path):
    """The tail reader shipped before f26bfbe: a record over 8 KiB made the next one start a new chain."""
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 8192))
            return json.loads(stream.read().splitlines()[-1])["hash"]
    except (FileNotFoundError, ValueError, IndexError, KeyError):
        return None


class Isolated(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        for module in (store, host, worker):
            handle = patch.object(module, "ROOT", self.root)
            handle.start()
            self.addCleanup(handle.stop)
        self.log = self.root / "host-audit.jsonl"


class AuditReportTests(Isolated):
    def test_old_reader_gap_is_explained_but_not_called_intact(self):
        host.audit("p", "command", command="ls")
        with patch.object(host, "last_hash", old_last_hash):
            host.audit("p", "command", command="x" * 9000)
            host.audit("p", "command", command="after")
        host.audit("p", "command", command="linked again")
        report = host.audit_report()
        self.assertEqual((report["status"], report["records"], report["legacy_gaps"]), ("legacy_gaps", 4, 1))
        self.assertEqual((report["altered"], report["broken_links"], report["unreadable"]), (0, 0, 0))
        self.assertFalse(host.verify_audit())

    def test_edits_removals_and_damage_are_never_explained_away(self):
        for index in range(5):
            host.audit("p", "command", command=f"echo {index}")
        lines = self.log.read_text().splitlines()
        self.assertEqual(host.audit_report()["status"], "intact")
        self.log.write_text("\n".join(lines).replace("echo 2", "echo 9") + "\n")
        self.assertEqual((host.audit_report()["status"], host.audit_report()["altered"]), ("failed", 1))
        self.log.write_text("\n".join(lines[:2] + lines[3:]) + "\n")
        self.assertEqual((host.audit_report()["status"], host.audit_report()["broken_links"]), ("failed", 1))
        # A restarted chain after a short record is not the old defect.
        entry = {k: v for k, v in json.loads(lines[3]).items() if k != "hash"} | {"prev": None}
        entry["hash"] = hashlib.sha256(json.dumps(entry, sort_keys=True, default=str).encode()).hexdigest()
        self.log.write_text("\n".join([*lines[:3], json.dumps(entry)]) + "\n")
        self.assertEqual(host.audit_report()["status"], "failed")
        self.log.write_text("\n".join(lines) + "\n{truncated")
        self.assertEqual((host.audit_report()["status"], host.audit_report()["unreadable"]), ("failed", 1))


    def test_the_report_locates_problems_without_repeating_commands(self):
        for index in range(4):
            host.audit("p", "command", command=f"echo private-{index}")
        self.log.write_text(self.log.read_text().replace("private-2", "private-9"))
        report = host.audit_report()
        self.assertEqual([(row["record"], row["problem"], row["operation"]) for row in report["problems"]], [(3, "altered", "command")])
        self.assertNotIn("private", json.dumps(report))
        copy = self.root / "copy.jsonl"
        copy.write_text(self.log.read_text())
        self.log.unlink()
        self.assertEqual(host.audit_report(copy)["altered"], 1)


class LoginServiceTests(Isolated):
    def service(self, installed, state):
        plist = self.root / "worker.plist"
        plist.unlink(missing_ok=True)
        if installed:
            plist.write_text("synthetic")
        with patch.object(worker, "launch_agent_path", return_value=plist), patch.object(host, "launchd", return_value=state):
            return host.login_service()

    def test_off_by_choice_differs_from_enabled_but_unloaded(self):
        self.assertEqual(self.service(False, "not_loaded")["status"], "off")
        broken = self.service(True, "not_loaded")
        self.assertEqual(broken["status"], "needs_reload")
        self.assertIn("Restart", broken["next_step"])
        self.assertEqual(self.service(True, "running")["status"], "running")

    def test_worker_restart_reloads_only_an_enabled_service(self):
        plist = self.root / "worker.plist"
        with patch.object(worker, "launch_agent_path", return_value=plist), patch.object(host, "launchd", return_value="not_loaded"), \
                patch.object(host.sys, "platform", "darwin"), patch.object(worker, "launch_agent") as load, \
                patch.object(worker, "shutdown_worker") as stop, patch.object(worker, "call", return_value=True) as restart:
            host.restart_service("p", "worker")
            load.assert_not_called()
            restart.assert_called_once()
            plist.write_text("synthetic")
            self.assertTrue(host.restart_service("p", "worker")["login_service_reloaded"])
            load.assert_called_once_with(True)
            stop.assert_called_once()
            order = unittest.mock.Mock()
            stop.side_effect, load.side_effect = order.stop, order.load
            host.restart_service("p", "worker")
            self.assertEqual([call[0] for call in order.mock_calls], ["stop", "load"])
            load.side_effect = ValueError("launchd refused")
            with patch.object(worker, "ensure_worker") as fallback, self.assertRaisesRegex(ValueError, "running without it"):
                host.restart_service("p", "worker")
            fallback.assert_called_once()

    def test_the_service_never_moves_to_a_python_that_cannot_check_an_update(self):
        plist = self.root / "worker.plist"

        def python(name, usable):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"#!/bin/sh\nexit {0 if usable else 1}\n")
            path.chmod(0o755)
            return str(path)
        bare, good, venv = python("homebrew/python3", False), python("good/python", True), python(".adm-mcp/bin/python", True)
        launchctl = unittest.mock.Mock(return_value=unittest.mock.Mock(returncode=0, stdout=b""))
        with patch.object(worker, "launch_agent_path", return_value=plist), patch.object(worker.sys, "executable", bare), patch.object(worker.sys, "platform", "darwin"), \
                patch.object(worker.pathlib.Path, "home", return_value=self.root), patch.object(worker, "DEFAULT_ROOT", worker.ROOT), patch.object(worker, "launchctl", launchctl):
            for before, after in ((good, good), (bare, venv), (str(self.root / "gone"), venv), (None, venv)):
                with self.subTest(before=before):
                    plist.unlink(missing_ok=True)
                    if before:
                        plist.write_bytes(worker.plistlib.dumps({"ProgramArguments": [before, "adm_worker.py"]}))
                    worker.launch_agent(True)  # What the desktop app does after a restart of the Mac.
                    self.assertEqual(worker.plistlib.loads(plist.read_bytes())["ProgramArguments"][0], after)
                    self.assertEqual(worker.service_python(), after)

    def test_reload_waits_for_the_active_job(self):
        plist = self.root / "worker.plist"
        plist.write_text("synthetic")
        with store.database() as db:
            project = store.save_project(db, {"name": "P", "repo": str(self.root)})
            number = store.queue(db, project, "tests")
            db.execute("UPDATE jobs SET state='running' WHERE id=?", (number,))
        with patch.object(worker, "launch_agent_path", return_value=plist), patch.object(host, "launchd", return_value="not_loaded"), \
                patch.object(host.sys, "platform", "darwin"), patch.object(worker, "launch_agent") as load:
            with self.assertRaisesRegex(ValueError, "active job"):
                host.restart_service("p", "worker")
            load.assert_not_called()


@unittest.skipUnless(mcp_server, "MCP package is not installed")
class DiscoveryTests(unittest.TestCase):
    def test_reads_are_annotated_and_changes_are_not(self):
        tools = {tool.name: tool for tool in mcp_server.mcp._tool_manager.list_tools()}
        read = {name for name, tool in tools.items() if tool.annotations and tool.annotations.readOnlyHint}
        for name in ("list_projects", "get_adm_capabilities", "get_adm_health", "get_ai_supervisor", "host_read", "host_list",
                     "get_build_logs", "read_project_file", "wait_for_project_job", "host_job_read"):
            self.assertIn(name, read)
        changes = ("run_", "start_", "write", "delete", "remove", "install", "queue_", "send_", "submit_", "control_", "update_",
                   "host_run", "host_shell", "host_write", "host_file", "host_job_start", "host_job_cancel", "native_terminal",
                   "restart_", "register_", "request_", "apply_", "confirm_", "open_", "ask_", "publish", "rollback", "rollout",
                   "distribute", "reconcile", "cancel", "retry", "stop_", "execute", "prepare", "standalone")
        self.assertEqual([], [n for n in read if n.startswith(changes) and n != "native_terminal_screenshot"])

    def test_catalog_lets_a_client_notice_missing_tools(self):
        catalog = mcp_server.tool_catalog()
        self.assertEqual(catalog["tools"], sorted(tool.name for tool in mcp_server.mcp._tool_manager.list_tools()))
        self.assertTrue({"get_ai_supervisor", "ask_ai_supervisor", "submit_ai_decision"} <= set(catalog["tools"]))
        self.assertIn("Refresh", catalog["if_missing"])
        self.assertEqual(catalog["revision"], mcp_server.tool_catalog()["revision"])


if __name__ == "__main__":
    unittest.main()
