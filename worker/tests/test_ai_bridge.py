import json
import pathlib
import tempfile
import time
import unittest
import uuid
from unittest.mock import patch

import adm_ai_bridge as bridge
import adm_permissions as permissions
import adm_store as store


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = pathlib.Path(self.tmp.name)
        for module in (store, bridge):
            handle = patch.object(module, "ROOT", self.root)
            handle.start()
            self.addCleanup(handle.stop)
        with store.database() as db:
            self.a = store.save_project(db, {"name": "Synthetic TRIF", "repo": str(self.root)})["id"]
            self.b = store.save_project(db, {"name": "Synthetic TSKR", "repo": str(self.root)})["id"]
        self.model = lambda *args: bridge.outcome("proceed_within_scope", "Run local smoke checks.", ["Record the result."])

    def enable(self, project, limit=12):
        return bridge.configure(project, True, True, limit, "", bridge._config(project)["revision"], True)

    def ask(self, project, question="Test local screen layout?", kind="qa_plan", owner=False, ident=None):
        return bridge.submit(project, ident or str(uuid.uuid4()), kind, question, "Synthetic QA only.",
                             owner, "a"*40, spawn=False)

    def test_default_disabled_and_local_confirmation(self):
        with self.assertRaises(ValueError):
            self.ask(self.a)
        with self.assertRaises(ValueError):
            bridge.configure(self.a,True,True,12,"",0,False)
        self.enable(self.a)
        with self.assertRaises(ValueError):
            bridge.configure(self.a,True,True,12,"",0,True)
        self.assertFalse(bridge._config(self.b)["enabled"])
        self.assertNotIn("ask_ai_supervisor", permissions.profile_operations("full_development"))

    def test_two_projects_running_isolated(self):
        self.enable(self.a); self.enable(self.b)
        ident = str(uuid.uuid4())
        first = self.ask(self.a,ident=ident)
        second = self.ask(self.b,ident=ident)
        self.assertEqual(first["state"], "running")
        self.assertEqual(second["state"], "running")
        self.assertEqual(bridge.review(self.a,ident,self.model)["state"], "answered")
        self.assertEqual(bridge.status(self.b,ident)["state"], "running")
        self.assertEqual(bridge.review(self.b,ident,self.model)["state"], "answered")
        self.assertEqual(len(bridge.status(self.a)["requests"]),1)
        with self.assertRaises(ValueError):
            bridge.status(self.a,str(uuid.uuid4()))

    def test_retry_and_duplicate_are_not_inference(self):
        self.enable(self.a)
        first = self.ask(self.a)
        self.assertEqual(self.ask(self.a,ident=first["request_id"])["request_id"],first["request_id"])
        self.assertEqual(self.ask(self.a)["request_id"],first["request_id"])
        with self.assertRaises(ValueError):
            self.ask(self.a,"Changed question",ident=first["request_id"])
        retry = str(uuid.uuid4())
        self.assertEqual(self.ask(self.a,"Second local layout",ident=retry)["state"],"busy")
        bridge.review(self.a,first["request_id"],self.model)
        self.assertEqual(self.ask(self.a,"Second local layout",ident=retry)["state"],"running")

    def test_owner_cases_skip_model_and_exact_note(self):
        self.enable(self.a)
        for kind, question, owner in [
            ("qa_plan","Apply migration 1200?",False),
            ("qa_build","Submit TestFlight build?",False),
            ("qa_plan","Approve a new business rule?",True),
            ("unknown","Unknown",False),
            ("qa_plan","Rotate key now?",False)
        ]:
            item=self.ask(self.a,question,kind,owner)
            self.assertEqual(item["state"],"deferred")
            self.assertEqual(item["response"]["recommendation"],"defer_owner")
            self.assertEqual(bridge.review(self.a,item["request_id"],lambda *args:self.fail("model must not run"))["state"],"deferred")
        with self.assertRaises(ValueError):
            bridge.owner_note(self.a,item["request_id"],"bad-digest","Hold for review",True)
        with self.assertRaises(ValueError):
            bridge.owner_note(self.a,item["request_id"],item["request_sha256"],"Hold",False)
        note=bridge.owner_note(self.a,item["request_id"],item["request_sha256"],"Hold",True)
        self.assertEqual(note["state"],"owner_reviewed")
        self.assertTrue(note["advisory_only"])

    def test_no_secrets_and_budget(self):
        self.enable(self.a,1)
        with self.assertRaises(ValueError):
            self.ask(self.a,"password=abcdefghij")
        one=self.ask(self.a)
        bridge.review(self.a,one["request_id"],lambda *args:bridge.defer("Need owner input"))
        self.assertEqual(self.ask(self.a,"Second local layout")["state"],"deferred")

    def test_invalid_output_and_permission_revocation(self):
        self.enable(self.a)
        one=self.ask(self.a)
        self.assertEqual(bridge.review(self.a,one["request_id"],lambda *args:{"approve":True})["state"],"failed")
        two=self.ask(self.a,"Second local layout")
        bridge.configure(self.a,False,False,12,"",1,True)
        self.assertEqual(bridge.review(self.a,two["request_id"],lambda *args:self.fail("revoked"))["state"],"failed")

    def test_stale_recovery(self):
        self.enable(self.a)
        one=self.ask(self.a)
        with bridge.ledger() as db:
            db.execute("UPDATE requests SET updated=? WHERE id=?",(time.time()-1000,one["request_id"]))
        self.assertEqual(bridge.status(self.a,one["request_id"])["state"],"deferred")

    def test_browser_scope(self):
        with self.assertRaises(ValueError):
            bridge.open_browser(self.a,"chatgpt")
        self.enable(self.a)
        with self.assertRaises(ValueError):
            bridge.open_browser(self.a,"https://arbitrary.invalid")
        with patch.object(bridge.sys,"platform","darwin"), patch.object(pathlib.Path,"is_dir",return_value=True), \
                patch.object(bridge.subprocess,"run") as run:
            bridge.open_browser(self.a,"chatgpt")
            argv=run.call_args.args[0]
            self.assertEqual(argv[-1],"https://chatgpt.com/")
            self.assertTrue(any(self.a in arg and arg.startswith("--user-data-dir=") for arg in argv))
            self.assertFalse(any("remote-debugging" in arg for arg in argv))

    def test_owner_selected_existing_profile_launch_and_privacy(self):
        chrome = self.root / "Chrome"
        chrome.mkdir()
        (chrome / "Profile 3").mkdir()
        (chrome / "Default").mkdir()
        (chrome / "Profile 8").symlink_to(chrome / "Default")
        metadata = {
            "profile": {"info_cache": {
                "Profile 3": {"name": "IT", "user_name": "private@example.test"},
                "Default": {"name": "Personal"},
                "Profile 8": {"name": "Symlink"},
                "../outside": {"name": "Invalid"},
                "Profile 9": {"name": "Missing folder"}
            }}
        }
        (chrome / "Local State").write_text(json.dumps(metadata))
        self.enable(self.a); self.enable(self.b)
        with patch.object(bridge,"chrome_root",return_value=chrome):
            profiles=bridge.chrome_profiles()
            self.assertEqual(profiles,[{"id":"Profile 3","name":"IT"},{"id":"Default","name":"Personal"}])
            self.assertNotIn("private@example.test",json.dumps(profiles))
            with self.assertRaises(ValueError):
                bridge.configure(self.a,True,True,12,"",1,False,"Profile 3")
            with self.assertRaises(ValueError):
                bridge.configure(self.a,True,True,12,"",1,True,"../outside")
            bridge.configure(self.a,True,True,12,"",1,True,"Profile 3")
            self.assertEqual(bridge._config(self.a)["browser_profile"],"Profile 3")
            self.assertEqual(bridge._config(self.b)["browser_profile"],"")
            bridge.configure(self.b,True,True,12,"",1,True,"Profile 3")
            with patch.object(bridge.sys,"platform","darwin"), patch.object(bridge.subprocess,"Popen") as popen, \
                    patch.object(pathlib.Path,"is_dir",autospec=True,side_effect=lambda p: True):
                for project in (self.a,self.b):
                    receipt = bridge.open_browser(project,"chatgpt")
                    self.assertEqual(receipt["browser_mode"],"existing")
                    argv=popen.call_args.args[0]
                    self.assertEqual(argv[1:],["--profile-directory=Profile 3","https://chatgpt.com/"])
                    self.assertFalse(any("user-data-dir" in arg or "remote-debugging" in arg for arg in argv))
                with self.assertRaises(ValueError):
                    bridge.open_browser(self.a,"claude")
            (chrome / "Profile 3").rmdir()
            with self.assertRaises(ValueError):
                bridge.existing_chrome_profile("Profile 3")

    def test_actor_revoked_before_inference(self):
        self.enable(self.a)
        with store.database() as db:
            actor={"source":"mcp","profile":None,"legacy":[self.a],"allowed":["ask_ai_supervisor"]}
        item=bridge.submit(self.a,str(uuid.uuid4()),"qa_plan","Local QA plan","",False,actor=actor,spawn=False)
        permissions.set_development(self.a,"read_only",0,True)
        self.assertEqual(bridge.review(self.a,item["request_id"],lambda *args:self.fail("grant revoked"))["state"],"failed")


    def test_duplicate_reviewer_process_claim(self):
        self.enable(self.a)
        item=self.ask(self.a)
        # Nested call during review must not invoke model a second time.
        def first(*args):
            nested=bridge.review(self.a,item["request_id"],lambda *args:self.fail("duplicate reviewer"))
            self.assertEqual(nested["state"],"running")
            return self.model()
        self.assertEqual(bridge.review(self.a,item["request_id"],first)["state"],"answered")

    def test_old_recommendation_stale_after_owner_policy_edit(self):
        self.enable(self.a)
        item=self.ask(self.a)
        bridge.review(self.a,item["request_id"],self.model)
        bridge.configure(self.a,True,True,12,"New owner scope",1,True)
        self.assertFalse(bridge.status(self.a,item["request_id"])["policy_current"])
        with self.assertRaises(ValueError):
            self.ask(self.a,ident=item["request_id"])
        self.assertEqual(self.ask(self.a)["state"],"running")
