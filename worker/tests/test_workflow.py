import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import adm_store as store
import adm_worker as worker
import adm_workflow as workflow


class CheckBatchTests(unittest.TestCase):
    def test_pinned_sequence_passes_or_skips_after_preflight_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp).resolve()
            data = root / "state"
            source = root / "source"
            source.mkdir()
            git = ["git", "-C", str(source)]
            subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
            subprocess.run([*git, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                            "commit", "-q", "--allow-empty", "-m", "Source"], check=True)
            sha = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
            with mock.patch.object(store, "ROOT", data), mock.patch.object(worker, "ROOT", data), \
                    mock.patch.object(worker, "ensure_worker"):
                with store.database() as db:
                    base = {"repo": str(source), "adapter": "web", "commands": {"unit": [sys.executable, "-V"]}}
                    valid = store.save_project(db, {**base, "name": "Valid"})["id"]
                    invalid = store.save_project(db, {**base, "name": "Missing inputs", "required_env": ["BACKEND_URL"]})["id"]

                def run(project, steps):
                    result = worker.call("queue_project_checks", {"project": project, "sha": sha, "steps": steps})
                    for _ in steps:
                        worker.run_worker(once=True)
                    receipt = workflow.status(project, result["batch"])
                    self.assertTrue(receipt["finished"])
                    self.assertEqual(receipt["sha"], sha)
                    return receipt

                passed = run(valid, ["preflight", "tests"])
                self.assertEqual([item["state"] for item in passed["stages"]], ["success", "success"])
                failed = run(invalid, ["preflight", "tests", "build"])
                self.assertEqual([item["state"] for item in failed["stages"]], ["failed", "skipped", "skipped"])
                with self.assertRaisesRegex(ValueError, "not found"):
                    workflow.status(valid, failed["batch"])
                with store.database() as db:
                    jobs = db.execute("SELECT sha,attempt FROM jobs WHERE project=?", (invalid,)).fetchall()
                self.assertEqual([(item["sha"], item["attempt"]) for item in jobs], [(sha, 1), (sha, 0), (sha, 0)])
