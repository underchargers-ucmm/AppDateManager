import pathlib
import sys
import tempfile
import unittest
import uuid
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import adm_cloud as cloud
import adm_store as store


class CloudClientTests(unittest.TestCase):
    def test_offline_queue_preserved_and_scoped(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store, "ROOT", pathlib.Path(tmp)):
            owner = str(uuid.uuid4())
            with store.database() as db:
                first = store.save_project(db, {"name":"One", "repo":"https://github.com/example/one"})["id"]
                second = store.save_project(db, {"name":"Two", "repo":"https://github.com/example/two"})["id"]
                store.put_setting(db, "cloud_owner", owner)
            cloud.set_enabled(first, True, True)
            cloud.queue_project(first, True)
            with self.assertRaisesRegex(ValueError, "Enable"):
                cloud.queue_project(second, True)
            with store.database() as db:
                queued = cloud.state(db, owner)["outbox"]
                self.assertEqual(len(queued), 2)
                self.assertTrue(all(x["project"] == first for x in queued))
            with mock.patch.object(cloud, "token", return_value="fixture"), mock.patch.object(cloud, "request", side_effect=ValueError("offline")):
                with self.assertRaisesRegex(ValueError, "offline"):
                    cloud.sync(first, True)
            with store.database() as db:
                self.assertEqual(cloud.state(db, owner)["outbox"], queued)
            self.assertFalse(cloud.status(second)["enabled"])

    def test_recorded_job_history_requires_synced_identity(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store, "ROOT", pathlib.Path(tmp)):
            owner = str(uuid.uuid4())
            with store.database() as db:
                project = store.save_project(db, {"name":"One", "repo":"https://github.com/example/one"})["id"]
                store.put_setting(db, "cloud_owner", owner)
            cloud.set_enabled(project, True, True)
            with self.assertRaisesRegex(ValueError, "Synchronize"):
                cloud.queue_job_history(project, True)

    def test_account_isolation_and_stable_operations(self):
        owner = str(uuid.uuid4())
        record = str(uuid.uuid4())
        data = {"mirror": {}, "outbox": []}
        op = cloud.enqueue(data, "one", "adm_projects", record, {"name":"One"})
        self.assertEqual(op, cloud.enqueue(data, "one", "adm_projects", record, {"name":"One"}))
        with self.assertRaisesRegex(ValueError, "pending edit"):
            cloud.enqueue(data, "one", "adm_projects", record, {"name":"Changed"})
        self.assertNotEqual(cloud.state_key(owner), cloud.state_key(str(uuid.uuid4())))
