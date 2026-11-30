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

    def test_automatic_sync_opt_in_and_backoff(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store,"ROOT",pathlib.Path(tmp)):
            owner = str(uuid.uuid4())
            with store.database() as db:
                project = store.save_project(db, {"name":"One","repo":"https://github.com/example/one"})["id"]
                store.put_setting(db,"cloud_owner",owner)
            cloud.set_enabled(project, True, True)
            with mock.patch.object(cloud,"sync",side_effect=ValueError("offline")) as send:
                cloud.automatic_tick()
                send.assert_not_called()
                cloud.set_automatic(project,True,True)
                with mock.patch.object(cloud,"capacity",return_value={"database_bytes":1}):
                    cloud.automatic_tick()  # Daily capacity check gets its own bounded turn.
                cloud.automatic_tick()
                send.assert_called_once_with(project,True,automatic=True,expected_owner=owner)
                cloud.automatic_tick()
                self.assertEqual(send.call_count,1)
                self.assertEqual(cloud.status(project)["automatic_status"]["status"],"retrying")
                cloud.set_enabled(project,False,True)
                cloud.automatic_tick()
                self.assertEqual(send.call_count,1)

    def test_account_isolation_and_stable_operations(self):
        owner = str(uuid.uuid4())
        record = str(uuid.uuid4())
        data = {"mirror": {}, "outbox": []}
        op = cloud.enqueue(data, "one", "adm_projects", record, {"name":"One"})
        self.assertEqual(op, cloud.enqueue(data, "one", "adm_projects", record, {"name":"One"}))
        with self.assertRaisesRegex(ValueError, "pending edit"):
            cloud.enqueue(data, "one", "adm_projects", record, {"name":"Changed"})
        self.assertNotEqual(cloud.state_key(owner), cloud.state_key(str(uuid.uuid4())))

    def test_cloud_merge_does_not_import_protection(self):
        import adm_regression as guard
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store,"ROOT",pathlib.Path(tmp)):
            with store.database() as db:
                project=store.save_project(db,{"name":"One","repo":"https://github.com/example/one"})["id"]
                row={"id":str(uuid.uuid4()),"parent_id":None,"name":"Login","contract":"Keep sign in","protection":"locked"}
                result=guard.merge_cloud_feature(db,project,row,0)
                self.assertEqual(result["features"][0]["protection"],"unlocked")
                self.assertEqual(result["features"][0]["paths"],[])
            saved=guard.status(project)
            guard.save(project,saved["revision"],dict(saved["features"][0],protection="locked",paths=["src/"]),True,local=True)
            with store.database() as db:
                with self.assertRaisesRegex(ValueError,"Protected"):
                    guard.merge_cloud_feature(db,project,row,2)

    def test_capacity_alert_thresholds(self):
        for used,level in ((69,"normal"),(70,"warning"),(85,"high"),(95,"critical")):
            self.assertEqual(cloud.capacity_level(used,100),level)

    def test_workspace_policy_fails_closed_when_signed_out(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(store,"ROOT",pathlib.Path(tmp)):
            with store.database() as db:
                project=store.save_project(db,{"name":"One","repo":"https://github.com/example/one"})["id"]
                store.put_setting(db,"cloud_require_workspace_lease:"+project,True)
            with self.assertRaises(ValueError):
                with cloud.workspace_lease(project,None,None):
                    self.fail("Unsigned coordinated workspace must not allow writes")
            cloud.set_coordination(project,False,True)
            with cloud.workspace_lease(project,None,None):
                pass
