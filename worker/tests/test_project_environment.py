import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import adm_project_env
import adm_store as store


class ProjectEnvironmentTests(unittest.TestCase):
    def test_status_patch_restore_and_conflict_keep_credentials_private(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(store, "ROOT", pathlib.Path(temp)):
            file = pathlib.Path(temp) / ".env.local"
            file.write_text("BACKEND_SECRET=private-fixture\n")
            with store.database() as db:
                project = store.save_project(db, {
                    "name": "Project", "repo": temp, "required_env": ["BACKEND_URL", "BACKEND_SECRET", "APP_TOKEN"],
                    "build_env_file": str(file), "public_inputs": {"BACKEND_URL": ["https://backend.example"]},
                })["id"]
                db.execute("UPDATE projects SET remote_sha=? WHERE id=?", ("a" * 40, project))
                db.execute("INSERT INTO credentials VALUES(?,?,?)", (project, "APP_TOKEN", 0))
                stale_editor = store.project_row(db, project)
            before = adm_project_env.status(project, {})
            self.assertEqual(before["missing"], ["BACKEND_URL"])
            self.assertEqual(before["inputs"]["BACKEND_SECRET"]["source"], "selected_dotenv")
            self.assertEqual(before["inputs"]["APP_TOKEN"]["source"], "credential_registered")
            self.assertNotIn("private-fixture", str(before))

            for changes in ({"BACKEND_URL": "https://unapproved.example"}, {"PATH": "/tmp/bin"}, {"BACKEND_SECRET": "x"}):
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "locally approved"):
                    adm_project_env.update(project, before["revision"], changes, False, True)

            after = adm_project_env.update(project, before["revision"], {"BACKEND_URL": "https://backend.example"}, False, True)
            self.assertEqual(after["fields"], ["BACKEND_URL"])
            with store.database() as db:
                with self.assertRaisesRegex(ValueError, "changed"):
                    store.save_project(db, stale_editor)
                self.assertEqual(store.project_row(db, project)["remote_sha"], "a" * 40)
            with self.assertRaisesRegex(ValueError, "changed"):
                adm_project_env.update(project, before["revision"], None, True, True)

            restored = adm_project_env.update(project, after["revision"], None, True, True)
            self.assertTrue(restored["restored"])
            self.assertEqual(adm_project_env.status(project, {})["missing"], ["BACKEND_URL"])
            with self.assertRaisesRegex(ValueError, "unavailable"):
                adm_project_env.update(project, restored["revision"], None, True, True)

    def test_remote_input_manifest_rejects_privileged_names_and_secret_values(self):
        for name, value in (("GIT_CONFIG_COUNT", "0"), ("AUTH_TOKEN", "abc"),
                            ("MODE", "sb_secret_test"), ("MODE", "value;command")):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                store.public_input_choices({name: [value]})
