import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import adm_files as files
import adm_store as store
import adm_worker as worker


class WorkspaceFileTests(unittest.TestCase):
    def test_managed_checkout_and_revision_checked_edits_stay_scoped(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp).resolve()
            origin = root / "origin"
            origin.mkdir()
            (origin / "src").mkdir()
            (origin / "src/app.txt").write_text("initial")
            (origin / "src/private.txt").write_text('password = "private-test-value"')
            (origin / "other.txt").write_text("different scope")
            (origin / "src/linked.txt").symlink_to("../other.txt")
            def git(*args):
                return subprocess.check_output(["git", "-C", str(origin), *args], text=True).strip()
            git("init", "-q", "-b", "main")
            git("add", ".")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "Source")
            sha = git("rev-parse", "HEAD")
            state = root / "state"
            with mock.patch.object(store, "ROOT", state), mock.patch.object(worker, "ROOT", state), \
                    mock.patch.object(files, "ROOT", state), mock.patch.object(worker, "ensure_worker"):
                with store.database() as db:
                    project = store.save_project(db, {"name": "Files", "repo": str(origin), "workspace_paths": ["src/"]})["id"]
                request = {"project": project, "kind": "prepare_workspace", "sha": sha}
                job = worker.call("queue", request)
                worker.run_worker(once=True)
                self.assertEqual(worker.call("job_status", {"id": job})["state"], "success")
                self.assertEqual(files.status(project)["base_sha"], sha)
                self.assertEqual([item["name"] for item in files.browse(project)["entries"]], ["src"])
                for path in ("../other.txt", ".git/config", "other.txt", "src/private.txt", "src/linked.txt"):
                    with self.subTest(path=path), self.assertRaises(ValueError):
                        worker.call("workspace_read", {"project": project, "path": path})
                old = files.read(project, "src/app.txt")
                import adm_regression as guard
                state = guard.save(project, 0, {"name": "Login", "contract": "Keep working login",
                    "paths": ["src/app.txt"], "protection": "locked"}, True, local=True)
                with self.assertRaisesRegex(ValueError, "Regression Guard"):
                    files.write(project, "src/app.txt", "blocked", old["sha256"], True)
                with self.assertRaisesRegex(ValueError, "terminal recipes"):
                    guard.require_terminal_unlocked(project)
                self.assertEqual(guard.protected_rules(state), ["src/app.txt"])
                runner = mock.Mock()
                with self.assertRaisesRegex(ValueError, "pin"):
                    guard.check_commit(runner, origin, store.normalize({"name":"Files","repo":str(origin)},project), sha, mock.Mock(), mock.Mock())
                with store.database() as db:
                    db.execute("UPDATE projects SET remote_sha=? WHERE id=?", (sha,project))
                    current_project = store.project_row(db,project)
                guard.pin_baseline(project,sha,state["revision"],True)
                guard.check_commit(runner,origin,current_project,sha,mock.Mock(),mock.Mock())
                compare = mock.Mock(return_value="src/app.txt")
                with self.assertRaisesRegex(ValueError,"protected source changed"):
                    guard.check_commit(runner,origin,current_project,"a"*40,compare,mock.Mock())
                feature = dict(state["features"][0], protection="unlocked")
                with self.assertRaisesRegex(ValueError, "locally"):
                    guard.save(project, state["revision"], feature, True)
                guard.save(project, state["revision"], feature, True, local=True)
                change = files.write(project, "src/app.txt", "revised", old["sha256"], True)
                self.assertEqual(change["sha256"], files.read(project, "src/app.txt")["sha256"])
                patch = files.diff(project, "src/app.txt")
                self.assertEqual(patch["base_sha"], sha)
                self.assertIn("-initial\n", patch["diff"])
                self.assertIn("+revised\n", patch["diff"])
                with self.assertRaisesRegex(ValueError, "changed"):
                    files.write(project, "src/app.txt", "overwrite", old["sha256"], True)
                files.write(project, "src/new.txt", "new file", None, True)
                self.assertIn("+new file\n", files.diff(project, "src/new.txt")["diff"])
                page = files.browse(project, "src", limit=1)
                self.assertEqual(page["next_cursor"], "app.txt")
                self.assertEqual(files.browse(project, "src", after="app.txt")["entries"][0]["name"], "new.txt")
                worker.call("queue", request)
                worker.run_worker(once=True)
                self.assertEqual(files.read(project, "src/app.txt")["content"], "revised")
                self.assertEqual((origin / "src/app.txt").read_text(), "initial")
