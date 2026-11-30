import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import adm_files
import adm_store
import adm_terminal
import adm_worker as worker


class ProjectTerminalTests(unittest.TestCase):
    def wait_until(self, criterion):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            outcome = criterion()
            if outcome:
                return outcome
            time.sleep(.05)
        self.fail("PTY state did not advance")

    def test_pty_prompt_receipt_scope_and_cancellation(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as scope:
            root = pathlib.Path(temp).resolve()
            data = root / "state"
            source = root / "source"
            source.mkdir()
            (source / "check.py").write_text(
                'import os, sys\n'
                'assert all(s.isatty() for s in (sys.stdin, sys.stdout, sys.stderr))\n'
                'assert "EXPO_TOKEN" not in os.environ\n'
                'print("Proceed? [y/N]", end="", flush=True)\n'
                'assert input() == "y"\n'
                'print("password=fixture-value")\n'
                'print("confirmed")\n'
            )
            (source / "wait.py").write_text('import time\nprint("ready")\ntime.sleep(30)\n')
            with_git = ["git", "-C", str(source)]
            subprocess.run([*with_git, "init", "-q", "-b", "main"], check=True)
            subprocess.run([*with_git, "add", "."], check=True)
            subprocess.run([*with_git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                            "commit", "-qm", "Terminal fixtures"], check=True)
            for module in (adm_store, adm_files, adm_terminal, worker):
                scope.enter_context(mock.patch.object(module, "ROOT", data))
            scope.enter_context(mock.patch.object(worker, "ensure_worker"))
            scope.enter_context(mock.patch.dict(os.environ, {"EXPO_TOKEN": "not-in-terminal"}))
            with adm_store.database() as db:
                project = adm_store.save_project(db, {"name": "Terminal", "repo": str(source), "terminal_recipes": {
                    "check": {"argv": ["python3", "check.py"], "timeout": 15, "prompts": ["yes"]},
                    "wait": {"argv": ["python3", "wait.py"], "timeout": 15},
                }})["id"]
                other = adm_store.save_project(db, {"name": "Other", "repo": str(source)})["id"]
            worker.call("queue", {"project": project, "kind": "prepare_workspace"})
            worker.run_worker(once=True)

            def run(recipe, marker):
                job = worker.call("queue", {"project": project, "kind": "terminal", "recipe": recipe, "approved": True})
                thread = threading.Thread(target=worker.run_worker, args=(True,), daemon=True)
                thread.start()
                self.wait_until(lambda: marker in "\n".join(x["message"] for x in adm_terminal.read(project, job)["output"]))
                return job, thread

            job, thread = run("check", "Proceed?")
            with self.assertRaisesRegex(ValueError, "unavailable"):
                adm_terminal.send(other, job, "yes")
            with self.assertRaisesRegex(ValueError, "approved"):
                adm_terminal.send(project, job, "no")
            adm_terminal.send(project, job, "yes")
            thread.join(6)
            self.assertFalse(thread.is_alive())
            receipt = adm_terminal.read(project, job)
            self.assertEqual((receipt["exit_code"], receipt["state"]), (0, "success"))
            self.assertIn("confirmed", str(receipt["output"]))
            self.assertNotIn("fixture-value", str(receipt["output"]))
            self.assertEqual(adm_terminal.read(project, job, after=receipt["cursor"])["output"], [])

            job, thread = run("wait", "ready")
            worker.call("cancel", {"id": job})
            thread.join(6)
            self.assertFalse(thread.is_alive())
            self.assertEqual(adm_terminal.read(project, job)["state"], "cancelled")

    def test_recipe_cannot_open_an_interactive_shell(self):
        for argv in (["bash", "-l"], ["sudo", "npm"], ["/bin/sh"]):
            with self.subTest(argv=argv), self.assertRaisesRegex(ValueError, "development executable"):
                adm_store.terminal_recipes({"example": {"argv": argv}})
