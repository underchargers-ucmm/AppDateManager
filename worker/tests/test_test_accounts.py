import pathlib
import sys
import tempfile
import unittest
from unittest import mock
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
import adm_store as store
import adm_test_accounts as accounts

class TestAccountTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        patch=mock.patch.object(store,"ROOT",pathlib.Path(temp.name))
        patch.start()
        self.addCleanup(patch.stop)
        self.secrets={}
        def change(project,name,value=None):
            if value is None:
                self.secrets.pop((project,name),None)
            else:
                self.secrets[project,name]=value
        for name,impl in (("change",change),("get",lambda project,name:self.secrets[project,name])):
            patch=mock.patch.object(accounts.keychain,name,side_effect=impl)
            patch.start()
            self.addCleanup(patch.stop)
        with store.database() as db:
            self.project=store.save_project(db,{"name":"Lab","repo":temp.name,"adapter":"android"})["id"]
            store.put_setting(db,"device_lab:"+self.project,{"client":{"avd":"A","serial":"emulator-5554"},"tasker":{"avd":"B","serial":"emulator-5556"}})
    def run_op(self,op,**data):
        return accounts.run(self.project,op,data)
    def create(self):
        return self.run_op("save",label="Dedicated",email="fixture@example.invalid",password="synthetic-secret")["accounts"][0]["id"]
    def test_vault_and_scoped_assignment(self):
        a=self.create()
        self.assertNotIn("synthetic-secret",str(self.run_op("list")))
        self.assertEqual(self.secrets[accounts.scope(self.project),a],"synthetic-secret")
        self.run_op("assign",role="client",account=a)
        with self.assertRaises(ValueError):self.run_op("assign",role="tasker",account=a)
        with store.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM credentials").fetchone()[0],0)
            store.put_setting(db,"device_lab_identities:"+self.project,{"client":{"confirmed_at":1}})
        self.run_op("save",account=a,label="Changed",email="fixture@example.invalid",password="different")
        with store.database() as db:
            self.assertEqual(store.setting(db,"device_lab_identities:"+self.project),{})
            self.assertNotIn("different",str(store.setting(db,accounts.store_key(self.project))))
        self.run_op("delete",account=a)
        self.assertEqual(self.run_op("list"),{"accounts":[],"assignments":{}})
        self.assertEqual(self.secrets,{})
    def test_copy_requires_approval_and_uses_stdin(self):
        a=self.create()
        with self.assertRaises(ValueError):self.run_op("copy",account=a,field="password",approved=False)
        with mock.patch.object(accounts.subprocess,"run",return_value=mock.Mock(returncode=0)) as proc:
            self.assertIs(self.run_op("copy",account=a,field="password",approved=True),True)
            self.assertEqual(proc.call_args.args[0],["/usr/bin/pbcopy"])
            self.assertEqual(proc.call_args.kwargs["input"],b"synthetic-secret")
    def test_duplicate_email_and_invalid_password(self):
        self.create()
        with self.assertRaises(ValueError):self.run_op("save",label="Duplicate",email="FIXTURE@example.invalid",password="another")
        with self.assertRaises(ValueError):self.run_op("save",label="Invalid",email="new@example.invalid",password="a\x00b")
