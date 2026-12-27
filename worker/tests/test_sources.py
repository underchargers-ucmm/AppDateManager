"""Exercise the project source contract with disposable repositories and real worker jobs."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch
import zipfile

import adm_artifacts as artifacts
import adm_files as files
import adm_permissions as permissions
import adm_resources as resources
import adm_sources as sources
import adm_store as store
import adm_worker as worker
import mcp_server as mcp


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / "state"
        for module in (store, worker, files, artifacts):
            self.stack.enter_context(patch.object(module, "ROOT", self.state))
        self.stack.enter_context(patch.object(worker, "ensure_worker"))
        self.stack.enter_context(patch.object(resources, "processes", return_value=""))  # Other builds on this Mac.
        self.stack.enter_context(patch.object(resources, "BUILD_GIB", 0))  # And its free space.
        self.source = self.root / "source"
        self.source.mkdir()
        self.write_source("initial")

    def write_source(self, text):
        (self.source / "app.py").write_text(f"print({text!r})\n")
        (self.source / "pyproject.toml").write_text('[project]\nname = "fixture"\nversion = "1.2.3"\n')

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
                                       cwd=self.source, text=True).strip()

    def commit(self, text):
        self.write_source(text)
        self.git("add", "app.py", "pyproject.toml")
        self.git("commit", "-qm", text)
        return self.git("rev-parse", "HEAD")

    def init_git(self):
        self.git("init", "-qb", "main")
        return self.commit("initial")

    def bundle(self, name, *revs):
        path = self.root / name
        self.git("bundle", "create", str(path), *revs)
        return path

    def zip(self, name, text="initial"):
        self.write_source(text)
        path = self.root / name
        with zipfile.ZipFile(path, "w") as archive:
            for file in self.source.iterdir():
                if file.is_file():
                    archive.write(file, "handoff/" + file.name)
        return path

    def call(self, action, project, **fields):
        return worker.call(action, {"project": project, **fields})

    def enroll(self, source_type, path=None, **fields):
        data = {"name": "Synthetic fixture", "adapter": "custom", "source_type": source_type,
                "repo": str(path or self.source), "branch": "main",
                "artifacts": ["output.txt"], "workspace_paths": ["app.py"], "retries": 0,
                "commands": {"unit": [sys.executable, "app.py"], "build": [sys.executable, "-c",
                    "from pathlib import Path; Path('output.txt').write_bytes(Path('app.py').read_bytes())"]},
                **fields}
        return self.call("enroll_project", data, confirmed=True)

    def status(self, project):
        return self.call("source_status", project)

    def approve(self, project, sha):
        self.call("source_approve", project, sha=sha, confirmed=True)

    def run_job(self, project, kind, **fields):
        number = self.call("queue", project, kind=kind, **fields)
        worker.run_worker(once=True)
        result = worker.call("job_status", {"id": number})
        self.assertEqual(result["state"], "success", result)
        return result

    def test_remote_and_legacy_enrollment_remain_compatible(self):
        remote = self.enroll("remote_git", "https://github.com/example/app", auto=True, build_environment="staging")
        self.assertEqual(remote["source_type"], "remote_git")
        self.assertTrue(remote["auto"])
        with store.database() as db:
            self.assertEqual(store.setting(db, "environment_profile:" + remote["id"]), "staging")
            legacy = store.save_project(db, {"name": "Legacy", "repo": "https://github.com/example/legacy"})
            self.assertNotIn("source_type", store.project_row(db, legacy["id"]))
            self.assertEqual(sources.kind(store.project_row(db, legacy["id"])), "remote_git")
        with self.assertRaisesRegex(ValueError, "already enrolled"):
            self.enroll("remote_git", "https://github.com/Example/app.git")
        self.assertEqual(len(worker.call("overview", {})["projects"]), 2)

    def test_local_git_refresh_keeps_the_original_and_development_checkout(self):
        first = self.init_git()
        p = self.enroll("local_git", branch="")["id"]
        self.assertEqual(self.git("remote"), "")
        self.assertEqual(self.status(p)["source_head"], first)
        with self.assertRaisesRegex(ValueError, "Approve execution"):
            self.call("queue", p, kind="build", sha=first)
        self.run_job(p, "prepare_workspace", sha=first)
        development = files.directory(p)
        (development / "app.py").write_text("print('development change')\n")
        newest = self.commit("new")
        self.run_job(p, "fetch")
        self.assertEqual(self.status(p)["head"], newest)
        self.assertEqual(self.status(p)["previous"], first)
        self.assertEqual({r["sha"] for r in self.status(p)["revisions"]}, {first, newest})
        self.approve(p, first)
        job = self.run_job(p, "build", sha=first)
        self.assert_artifact(job, p, "local_git", first, "initial")
        self.assertEqual((development / "app.py").read_text(), "print('development change')\n")
        self.assertEqual(self.git("rev-parse", "HEAD"), newest)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.git("switch", "--detach", first)
        self.git("branch", "-f", "main", first)
        with store.database() as db:
            with self.assertRaisesRegex(ValueError, "older or unrelated"):
                sources.refresh(store.project_row(db, p))
        self.assertEqual(self.status(p)["head"], newest)

    def test_remote_build_only_accepts_tracked_history(self):
        first = self.init_git()
        self.git("switch", "-qc", "side")
        side = self.commit("side")
        self.git("switch", "-q", "main")
        self.commit("new")
        url = "https://github.com/example/synthetic.git"
        p = self.enroll("remote_git", url)["id"]
        config = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "url." + self.source.as_uri() + ".insteadOf",
                  "GIT_CONFIG_VALUE_0": url}
        with patch.object(worker, "git_credentials", return_value=config):
            self.run_job(p, "fetch")
            self.assertEqual(self.run_job(p, "build", sha=first)["sha"], first)
            number = self.call("queue", p, kind="build", sha=side)
            worker.run_worker(once=True)
            result = worker.call("job_status", {"id": number})
            self.assertEqual(result["state"], "failed", result)
            self.assertIn("configured branch", result["detail"])

    def test_full_development_migrates_local_history_and_rechecks_access(self):
        first = self.init_git()
        p = self.enroll("local_git")["id"]
        self.approve(p, first)
        permissions.set_development(p, "full_development", 0, True)
        self.git("switch", "-qc", "side")
        side = self.commit("side")
        self.git("switch", "-q", "main")
        second = self.commit("second")
        self.run_job(p, "fetch")
        # Simulate the last 0.5.8 receipt with an unapproved tip.
        with store.database() as db:
            project = store.project_row(db, p)
            current = sources.head(db, project)
            current.pop("git_identity")
            sources.receipt(db, project, current, first)
        self.run_job(p, "fetch")
        self.assertTrue(next(r["approved"] for r in self.status(p)["revisions"] if r["sha"] == second))
        with self.assertRaisesRegex(ValueError, "Approve execution"):
            self.call("queue", p, kind="tests", sha=side)
        self.assertEqual(self.run_job(p, "build")["sha"], second)
        third = self.commit("third")
        self.run_job(p, "fetch")
        self.assertEqual(self.run_job(p, "build")["sha"], third)
        permissions.set_development(p, "standard_development", 1, True)
        with self.assertRaisesRegex(ValueError, "Approve execution"):
            self.call("queue", p, kind="tests", sha=third)

    def test_replaced_git_directory_needs_review(self):
        self.init_git()
        p = self.enroll("local_git")["id"]
        permissions.set_development(p, "full_development", 0, True)
        self.replace_repository()
        with self.assertRaisesRegex(ValueError, "Approve execution"):
            self.call("queue", p, kind="tests")
        with store.database() as db:
            project = store.project_row(db, p)
        with self.assertRaisesRegex(ValueError, "repository changed"):
            sources.refresh(project)

    def replace_repository(self, name="old"):
        """Swap the enrolled directory for an equivalent copy with a different Git directory identity."""
        self.source.rename(self.root / name)
        shutil.copytree(self.root / name, self.source)

    def blocked(self, **fields):
        first = self.init_git()
        p = self.enroll("local_git", **fields)["id"]
        self.replace_repository()
        self.git("branch", "batch-1", first)
        newest = self.commit("newest")
        number = self.call("queue", p, kind="fetch")
        worker.run_worker(once=True)
        self.assertEqual(worker.call("job_status", {"id": number})["state"], "failed")
        self.assertIn("Choose Review repository replacement", self.project(p)["poll_error"])
        return p, first, newest

    def project(self, p):
        with store.database() as db:
            return store.project_row(db, p)

    def stage(self, p, head):
        return self.call("source_stage", p, confirmed=True, expected_sha=head)

    def apply(self, p, pending, **fields):
        return self.call("source_apply", p, **{"confirmed": True, "expected_sha": pending["previous"], "sha": pending["sha"],
                                               "checksum": pending["sha256"], "review": pending["review"], **fields})

    def test_replacement_review_applies_refreshes_and_preserves_the_project(self):
        p, first, newest = self.blocked(directory=".", env={"FIXTURE": "kept"})
        permissions.set_development(p, "full_development", 0, True)
        with store.database() as db:
            store.put_setting(db, "environment_profile:" + p, "staging")
        before = self.project(p)
        config = {k: v for k, v in before.items() if k not in ("remote_sha", "poll_error")}
        self.assertTrue(self.status(p)["replaced"])
        staged = self.stage(p, first)
        self.assertEqual(staged["head"], first)
        self.assertIn("repository changed", self.project(p)["poll_error"])  # Staging never unblocks.
        review = staged["pending"]["replacement"]
        self.assertEqual((review["commits"], len(review["log"])), (1, 1))
        self.assertNotEqual(review["before"], review["after"])
        self.assertIn("different Git folder", review["warnings"][0])
        applied = self.apply(p, staged["pending"])
        self.assertEqual((applied["head"], applied["previous"], applied["pending"]), (newest, first, None))
        self.assertFalse(applied["replaced"])
        self.assertEqual(applied["replacements"][0]["to_sha"], newest)
        worker.run_worker(once=True)  # Applying queues the ordinary refresh.
        job = worker.call("overview", {})["jobs"][0]
        self.assertEqual((job["kind"], job["state"], job["sha"]), ("fetch", "success", newest))
        after = self.project(p)
        self.assertIsNone(after["poll_error"])
        self.assertEqual({k: v for k, v in after.items() if k not in ("remote_sha", "poll_error")}, config)
        self.assertEqual(self.status(p)["branches"], ["batch-1", "main"])
        with store.database() as db:
            self.assertEqual(store.setting(db, "environment_profile:" + p), "staging")
        self.assertEqual(self.run_job(p, "build")["sha"], newest)
        with self.assertRaisesRegex(ValueError, "has not been replaced"):
            self.stage(p, newest)

    def test_replacement_rejected_or_stale_never_applies(self):
        p, first, newest = self.blocked()
        pending = self.stage(p, first)["pending"]
        for fields, message in (({"confirmed": False}, "locally"), ({"_actor": {"source": "mcp"}}, "locally"),
                                ({"review": None}, "after this review"), ({"review": "0" * 64}, "after this review"),
                                ({"sha": first}, "changed"), ({"expected_sha": newest}, "changed")):
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, message):
                self.apply(p, pending, **fields)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("source_reject", p, confirmed=True, review="0" * 64)
        rejected = self.call("source_reject", p, confirmed=True, review=pending["review"])
        self.assertIsNone(rejected["pending"])
        self.assertEqual(rejected["head"], first)
        self.assertIn("repository changed", self.project(p)["poll_error"])
        with self.assertRaisesRegex(ValueError, "changed"):
            self.apply(p, pending)
        # Staging the same commit again is a new review; the earlier approval stays stale.
        again = self.stage(p, first)["pending"]
        self.assertEqual(again["sha"], pending["sha"])
        with self.assertRaisesRegex(ValueError, "after this review"):
            self.apply(p, pending)
        self.assertEqual(self.apply(p, again)["head"], newest)

    def test_replacement_changed_after_review_needs_a_new_review(self):
        p, first, _ = self.blocked()
        with self.subTest("new commit"):
            pending = self.stage(p, first)["pending"]
            self.commit("later")
            with self.assertRaisesRegex(ValueError, "after this review"):
                self.apply(p, pending)
        with self.subTest("another repository swap"):
            pending = self.stage(p, first)["pending"]
            self.replace_repository("second")
            with self.assertRaisesRegex(ValueError, "after this review"):
                self.apply(p, pending)
        with self.subTest("project configuration"):
            pending = self.stage(p, first)["pending"]
            with store.database() as db:
                store.save_project(db, {**store.project_row(db, p), "name": "Renamed fixture"})
            with self.assertRaisesRegex(ValueError, "configuration changed"):
                self.apply(p, pending)
        self.assertEqual(self.status(p)["head"], first)

    def test_replacement_with_unrelated_history_or_path_is_refused(self):
        first = self.init_git()
        self.git("branch", "side")
        p = self.enroll("local_git")["id"]
        self.source.rename(self.root / "old")
        self.source.mkdir()
        self.git("init", "-qb", "main")
        self.commit("unrelated")
        with self.assertRaisesRegex(ValueError, "branch main with older or unrelated"):
            self.stage(p, first)
        with self.assertRaisesRegex(ValueError, "enrolled repository path"):
            self.call("source_stage", p, confirmed=True, expected_sha=first, path=str(self.root / "old"))
        self.assertIsNone(self.status(p)["pending"])
        self.assertEqual(self.status(p)["head"], first)
        folder = self.root / "folder"
        folder.mkdir()
        (folder / "Makefile").write_text("all:\n")
        other = self.enroll("local_folder", folder, name="Folder")["id"]
        with self.assertRaisesRegex(ValueError, "Refresh the approved local path"):
            self.stage(other, self.status(other)["head"])

    def test_attention_lists_owner_work_and_clears_when_handled(self):
        import adm_ai_bridge as bridge
        self.stack.enter_context(patch.object(bridge, "ROOT", self.state))
        p, first, _ = self.blocked()
        titles = lambda: [(item["project"], item["kind"]) for item in worker.call("attention", {})]
        self.assertEqual(titles(), [(p, "source")])
        bridge.configure(p, True, True, 12, "", 0, True)
        for question, owner in (("Which screens next?", False), ("Approve one paid build?", True)):
            bridge.submit(p, str(uuid.uuid4()), "qa_plan", question, "", owner)
        # Without ChatGPT the owner gets both. After a day only the one that nobody else may answer is left.
        self.assertEqual(titles(), [(p, "source"), (p, "question"), (p, "question")])
        with bridge.ledger() as db:
            db.execute("UPDATE requests SET created=created-90000")
        self.assertEqual([item["title"] for item in worker.call("attention", {}) if item["kind"] == "question"], ["Approve one paid build?"])
        self.apply(p, self.stage(p, first)["pending"])
        self.assertEqual(titles(), [(p, "question")])
        with self.assertRaisesRegex(ValueError, "local to ADM"):
            worker.call("attention", {"_actor": {"source": "mcp"}})

    def test_restart_does_not_look_like_a_replacement(self):
        first = self.init_git()
        real = sources.git_stat
        device, born = 100, 1797000000.25
        def fake(repo):
            return born, device, real(repo)[2]
        with patch.object(sources, "git_stat", fake):
            p = self.enroll("local_git")["id"]
            permissions.set_development(p, "full_development", 0, True)
            device = 200  # The Mac restarted: same folder, new volume number.
            self.run_job(p, "fetch")
            self.assertEqual(self.run_job(p, "tests")["sha"], first)
            born += 1  # Same inode, recreated directory.
            with store.database() as db, self.assertRaisesRegex(ValueError, "repository changed"):
                sources.refresh(store.project_row(db, p))
            with self.assertRaisesRegex(ValueError, "Approve execution"):
                self.call("queue", p, kind="tests")
            self.call("queue", p, kind="fetch")  # Already waiting when the owner approves.
            pending = self.stage(p, first)["pending"]
            self.assertIn("different Git folder", pending["replacement"]["warnings"][0])
            self.assertEqual(self.apply(p, pending)["head"], first)

    def test_device_number_receipts_upgrade_only_on_an_exact_match(self):
        first = self.init_git()
        real = sources.git_stat
        device = 100
        def fake(repo):
            return 1797000000.25, device, real(repo)[2]
        with patch.object(sources, "git_stat", fake):
            p = self.enroll("local_git")["id"]
            permissions.set_development(p, "full_development", 0, True)
            def record(number):
                with store.database() as db:
                    project = store.project_row(db, p)
                    current = sources.head(db, project)
                    current["git_identity"][1] = number
                    sources.receipt(db, project, current, None)
            record(100)
            self.assertFalse(self.status(p)["replaced"])
            self.assertEqual(self.run_job(p, "tests")["sha"], first)  # Accepted before the upgrade.
            self.run_job(p, "fetch")
            device = 200
            self.run_job(p, "fetch")  # The refreshed receipt survives a restart.
            record(100)  # A 0.5.20 receipt from before the restart, as on TRIF: the owner reviews it once.
            with store.database() as db, self.assertRaisesRegex(ValueError, "repository changed"):
                sources.refresh(store.project_row(db, p))
            pending = self.stage(p, first)["pending"]
            self.assertIn("only the volume number differs", pending["replacement"]["warnings"][0])
            self.apply(p, pending)
            worker.run_worker(once=True)
            self.assertFalse(self.status(p)["replaced"])
            self.assertEqual(self.run_job(p, "tests")["sha"], first)

    def test_replacement_details_stay_local(self):
        p, first, _ = self.blocked()
        self.stage(p, first)
        with patch.object(mcp, "PROJECTS", {p}):
            remote = json.dumps([mcp.list_source_revisions(p), mcp.detect_changes(p), mcp.list_projects()])
        self.assertNotIn(str(self.source), remote)
        self.assertNotIn("replace", remote)
        self.assertNotIn('"review"', remote)

    def test_qa_apk_is_scoped_to_job(self):
        sha = self.init_git()
        p = self.enroll("local_git")["id"]
        permissions.set_development(p, "full_development", 0, True)
        with store.database() as db:
            project = {**store.project_row(db, p), "adapter": "expo"}
            number = store.queue(db, project, "build", {"format": "qa-apk"})
            row = db.execute("SELECT * FROM jobs WHERE id=?", (number,)).fetchone()
            self.assertEqual(row["sha"], sha)
            self.assertEqual(json.loads(row["snapshot"])["env"]["EXPO_PUBLIC_TEST_LISTINGS"], "1")
            self.assertNotEqual(sources.checkout(self.state, project), sources.checkout(self.state, json.loads(row["snapshot"])))
            self.assertNotIn("EXPO_PUBLIC_TEST_LISTINGS", project["env"])
            self.assertNotIn("EXPO_PUBLIC_TEST_LISTINGS", store.project_row(db, p)["env"])
            with self.assertRaisesRegex(ValueError, "approved public"):
                store.queue(db, project, "tests", {"qa_overrides": {"OTHER": "1"}})
            store.put_setting(db, "environment_profile:" + p, "production")
            with self.assertRaisesRegex(ValueError, "non-production"):
                store.queue(db, project, "build", {"format": "qa-apk"})

    def test_stale_bridge_cannot_confirm_connection(self):
        seen = {"version": "0.5.9", "protocol": permissions.PROTOCOL}
        self.assertTrue(permissions.compatible_bridge(seen, "0.5.9"))
        self.assertFalse(permissions.compatible_bridge(seen, "0.5.8"))
        self.assertFalse(permissions.compatible_bridge({**seen, "protocol": 0}, "0.5.9"))

    def test_incremental_bundle_verification_and_review(self):
        first = self.init_git()
        full = self.bundle("full.bundle", "--all")
        p = self.enroll("git_bundle", full, source_checksum=store.digest_file(full))["id"]
        newest = self.commit("new")
        delta = self.bundle("update.bundle", "main", "^" + first)
        with self.assertRaisesRegex(ValueError, "prerequisites"):
            self.enroll("git_bundle", delta, name="Missing base")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.call("source_stage", p, confirmed=True, expected_sha=first, path=str(delta), checksum="0" * 64)
        staged = self.call("source_stage", p, confirmed=True, expected_sha=first, path=str(delta), checksum=store.digest_file(delta))
        self.assertEqual(staged["head"], first)
        self.assertEqual(staged["pending"]["sha"], newest)
        self.assertFalse(any(r["sha"] == newest for r in staged["revisions"]))
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("source_apply", p, confirmed=True, expected_sha=first, sha=newest, checksum="1" * 64)
        applied = self.call("source_apply", p, confirmed=True, expected_sha=first, sha=newest, checksum=store.digest_file(delta))
        self.assertEqual(applied["head"], newest)
        self.assertEqual(applied["previous"], first)
        self.approve(p, newest)
        job = self.run_job(p, "build", sha=newest)
        self.assert_artifact(job, p, "git_bundle", newest, "new")
        with self.assertRaisesRegex(ValueError, "older or unrelated"):
            self.call("source_stage", p, confirmed=True, expected_sha=newest, path=str(full))

    def test_folder_snapshots_are_persistent_isolated_and_reproducible(self):
        (self.source / ".env").write_text("SOURCE_PRIVATE=synthetic-value")
        (self.source / ".gitignore").write_text("local-notes.txt\n")
        (self.source / "local-notes.txt").write_text("local only")
        (self.source / "node_modules").mkdir()
        (self.source / "node_modules/cache").write_text("generated")
        project = self.enroll("local_folder")
        p, first = project["id"], project["remote_sha"]
        self.assertFalse((self.source / ".git").exists())
        self.assertEqual(self.status(p)["detected_adapter"], "custom")
        self.run_job(p, "fetch")
        self.assertEqual(self.status(p)["head"], first)
        self.assertIsNone(self.status(p)["previous"])
        self.write_source("new")
        self.approve(p, first)
        self.run_job(p, "fetch")
        self.assertNotEqual(self.status(p)["head"], first)
        self.assertEqual(self.status(p)["previous"], first)
        job = self.run_job(p, "build", sha=first)
        self.assert_artifact(job, p, "local_folder", first, "initial")
        self.run_job(p, "prepare_workspace", sha=first)
        checkout = files.directory(p)
        for name in (".env", "node_modules", "local-notes.txt"):
            self.assertFalse((checkout / name).exists())
        self.assertEqual(files.status(p)["base_sha"], first)
        result = subprocess.run([sys.executable, str(Path(worker.__file__)), "call"], input=json.dumps(
            {"action": "source_status", "data": {"project": p}}), capture_output=True, text=True, check=True,
            env={**os.environ, "ADM_DATA_DIR": str(self.state)}, timeout=15)
        self.assertEqual(json.loads(result.stdout)["ok"]["previous"], first)
        self.write_source("initial")
        with store.database() as db, self.assertRaisesRegex(ValueError, "older source revision"):
            sources.refresh(store.project_row(db, p))

    def test_zip_import_checksum_root_review_and_unsafe_entry_rejection(self):
        first_zip = self.zip("first.zip")
        p = self.enroll("zip_archive", first_zip, source_checksum=store.digest_file(first_zip))["id"]
        first = self.status(p)["head"]
        self.approve(p, first)
        self.assert_artifact(self.run_job(p, "build", sha=first), p, "zip_archive", first, "initial")
        second_zip = self.zip("second.zip", "new")
        staged = self.call("source_stage", p, confirmed=True, expected_sha=first, path=str(second_zip))
        self.assertIn("file changed", staged["pending"]["changes"])
        self.call("source_apply", p, confirmed=True, expected_sha=first, sha=staged["pending"]["sha"],
                  checksum=staged["pending"]["sha256"])
        current = self.status(p)["head"]
        self.assertNotEqual(first, current)
        with self.assertRaisesRegex(ValueError, "older source revision"):
            self.call("source_stage", p, confirmed=True, expected_sha=current, path=str(first_zip))
        for name, mode in (("../outside-fixture.txt", 0), ("link", stat.S_IFLNK), ("C:\\file.txt", 0)):
            with self.subTest(name=name):
                bad = self.root / "unsafe.zip"
                with zipfile.ZipFile(bad, "w") as archive:
                    info = zipfile.ZipInfo(name)
                    info.create_system = 3
                    info.external_attr = mode << 16
                    archive.writestr(info, "synthetic")
                with self.assertRaisesRegex(ValueError, "unsafe"):
                    self.enroll("zip_archive", bad, name="Rejected ZIP")
        with patch.object(sources, "MAX_FILE", 5):
            with self.assertRaisesRegex(ValueError, "oversized"):
                self.enroll("zip_archive", first_zip, name="Oversized")
        self.assertFalse((self.root / "outside-fixture.txt").exists())
        self.assertEqual(len(worker.call("overview", {})["projects"]), 1)

    def test_local_consent_invalid_paths_and_mcp_scoping(self):
        with self.assertRaisesRegex(ValueError, "locally"):
            self.call("enroll_project", {}, confirmed=False)
        with self.assertRaisesRegex(ValueError, "does not exist"):
            self.enroll("local_folder", self.root / "missing")
        with self.assertRaisesRegex(ValueError, "self-contained"):
            self.enroll("local_git")
        link = self.root / "link"
        link.symlink_to(self.source, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "redirected"):
            self.enroll("local_folder", link)
        p = self.enroll("local_folder")["id"]
        with self.assertRaisesRegex(ValueError, "already enrolled"):
            self.enroll("local_folder")
        with self.assertRaisesRegex(ValueError, "locally"):
            self.call("source_approve", p, sha=self.status(p)["head"], confirmed=True, _actor={"source": "mcp"})
        with patch.object(mcp, "PROJECTS", {p}), patch.object(mcp, "ALLOWED", {"read_project_files"}):
            self.assertEqual(mcp.get_project(p)["source_type"], "local_folder")
            self.assertIsNone(mcp.get_project(p)["repo"])
            self.assertNotIn(str(self.source), json.dumps(mcp.list_source_revisions(p)))
            with self.assertRaisesRegex(ValueError, "scope"):
                mcp.list_source_revisions("another")
            with self.assertRaisesRegex(ValueError, "Grant"):
                mcp.start_build(p)
        with store.database() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 3)
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_automatic_refresh_does_not_build_unapproved_source(self):
        p = self.enroll("local_folder", source_refresh="automatic")["id"]
        worker.run_worker(once=True)
        self.assertEqual([job["kind"] for job in worker.call("overview", {})["jobs"]], ["fetch"])
        self.assertFalse(self.status(p)["revisions"][0]["approved"])

    def assert_artifact(self, job, project, source_type, sha, content):
        self.assertEqual(job["sha"], sha)
        item = next(item for item in worker.call("overview", {})["artifacts"] if item["job"] == job["id"])
        path = Path(item["path"])
        self.assertEqual(path.read_text(), f"print({content!r})\n")
        metadata = json.loads(item["metadata"])
        self.assertEqual(metadata["source_revision"], sha)
        self.assertEqual(metadata["project_id"], project)
        self.assertEqual(metadata["source_type"], source_type)
        self.assertEqual(metadata["application_version"], "1.2.3")
        self.assertEqual(metadata["checksum_sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        inspected = worker.call("inspect_artifact", {"id": item["id"], "project": project})
        self.assertEqual(inspected["provenance"]["source_revision"], sha)
        self.assertEqual(inspected["provenance"]["checksum_sha256"], inspected["sha256"])
        self.assertEqual(metadata["build_configuration"]["adapter"], "custom")
        self.assertEqual(metadata["signing_status"], "unverified")
        self.assertGreater(metadata["build_timestamp"], 0)


if __name__ == "__main__":
    unittest.main()
