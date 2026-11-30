import pathlib
import sys
import tempfile
import unittest
from unittest import mock
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import adm_store
import adm_remote
import adm_device_lab as lab
import subprocess

class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.patch = mock.patch.object(adm_store, "ROOT", pathlib.Path(self.tmp.name))
        self.patch.start()
        self.addCleanup(self.patch.stop)
        with adm_store.database() as db:
            self.project = adm_store.save_project(db, {
                "name":"Test", "repo":self.tmp.name, "adapter":"expo",
                "commands":{"unit":["test"]}, "env":{"DEMO_BUILD_TARGET":"production","OTHER":"keep"},
                "ota":{"channel":"production","auto":False}
            })["id"]
            db.execute("UPDATE projects SET remote_sha=? WHERE id=?", ("a"*40,self.project))

    def patch_config(self, patch, approved=True, rev=None):
        return adm_remote.update_release_config(self.project, rev or adm_remote.get_release_config(self.project)["revision"], patch, approved)

    def test_scoped_merge_and_stale_revision(self):
        old = adm_remote.get_release_config(self.project)["revision"]
        next_config = self.patch_config({"android":{"package":"com.example.test","sha1":"a"*40,"sha256":"b"*64,"version_floor":1},
                                      "release_env":{"DEMO_PRODUCTION_ANDROID_PACKAGE":"com.example.test","DEMO_PRODUCTION_VERSION_CODE":"1","DEMO_PRODUCTION_VERSION_NAME":"1.0.0"}})
        self.assertNotEqual(old,next_config["revision"])
        with adm_store.database() as db:
            row=adm_store.project_row(db,self.project)
            self.assertEqual(row["env"]["OTHER"],"keep")
            self.assertEqual(row["commands"]["unit"],["test"])
            self.assertEqual(row["remote_sha"],"a"*40)
            self.assertFalse(row["ota"]["auto"])
        with self.assertRaisesRegex(ValueError,"changed"):
            self.patch_config({"android":{"version_floor":2}},rev=old)
        for bad in [{"android":{"package":"com.other.test"}},{"android":{"version_floor":0}},
                    {"android":{"keystore":"/tmp/key"}},{"release_env":{"PATH":"/tmp"}},
                    {"release_env":{"DEMO_PRODUCTION_VERSION_CODE":"0"}},{"commands":{"unit":["sh"]}},
                    {"release_env":{"OTHER_PRODUCTION_VERSION_CODE":"1"}}]:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.patch_config(bad)

    def test_grace_and_active_job_guards(self):
        with self.assertRaisesRegex(ValueError,"approval"):
            self.patch_config({"android":{"version_floor":1}},approved=False)
        with adm_store.database() as db:
            adm_store.queue(db,adm_store.project_row(db,self.project),"tests")
        with self.assertRaisesRegex(ValueError,"active jobs"):
            self.patch_config({"android":{"version_floor":1}})
        self.assertEqual(len(adm_remote.queue_status(self.project)["active_jobs"]),1)

    def test_credential_metadata_only(self):
        with adm_store.database() as db:
            db.execute("INSERT INTO credentials VALUES(?,?,?)",(self.project,"ADM_STORE_PASSWORD",0))
            db.execute("INSERT INTO credentials VALUES(?,?,?)",(self.project,"PRIVATE_CUSTOM_NAME",0))
        result=adm_remote.get_release_config(self.project)
        self.assertEqual(result["credential_status"]["ADM_STORE_PASSWORD"],{"registered":True})
        self.assertNotIn("PRIVATE_CUSTOM_NAME",str(result))
        self.assertNotIn("OTHER",result["release_env"])

    def test_sanitized_signing_diagnostics(self):
        key=pathlib.Path(self.tmp.name)/"key.jks"
        key.touch()
        p={"id":self.project,"android":{"package":"com.example.test","sha1":"a"*40,"sha256":"b"*64,"keystore":str(key),"alias":"release"}}
        with mock.patch.object(lab,"tool",return_value="/keytool"), mock.patch.object(lab.keychain,"resolve",return_value="private-test-password"), mock.patch.object(lab.subprocess,"run") as run:
            run.return_value=subprocess.CompletedProcess([],1,"secret text","Keystore was tampered with, or password was incorrect")
            result=lab.signing_preflight(p,{})
            self.assertEqual(result["code"],"store_password_rejected")
            self.assertNotIn("secret text",str(result))
            self.assertNotIn("private-test-password",str(run.call_args.args))
            run.side_effect=[subprocess.CompletedProcess([],0,"PrivateKeyEntry\nSHA1: "+"a"*40+"\nSHA256: "+"b"*64,""),subprocess.CompletedProcess([],0)]
            result=lab.signing_preflight(p,{})
            self.assertEqual(result["status"],"passed")
            self.assertEqual(result["key_password"],"passed")
            self.assertIn("-certreq",run.call_args.args[0])
