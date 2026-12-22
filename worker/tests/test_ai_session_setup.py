import pathlib
import tempfile
import unittest
from unittest.mock import patch

import adm_ai_bridge as bridge
import adm_permissions as permissions
import adm_store as store


class SessionSetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        for module in (store, bridge):
            handle = patch.object(module, "ROOT", root)
            handle.start()
            self.addCleanup(handle.stop)
        profiles = patch.object(bridge, "chrome_profiles", return_value=[{"id": "Profile 3", "name": "QA"}])
        profiles.start()
        self.addCleanup(profiles.stop)
        with store.database() as db:
            self.ids = [store.save_project(db, {"name": name, "repo": str(root)})["id"]
                        for name in ("TRIF", "TSKR", "Other")]
        self.a, self.b, self.c = self.ids
        self.profile = "homebrew-arm"
        self.urls = {p: f"https://chatgpt.com/c/{i:08d}-1111-4111-8111-111111111111"
                     for i,p in enumerate(self.ids,1)}
        self.shared = bridge.configure_all({p:0 for p in self.ids},
            {"enabled":True,"browser_enabled":True,"browser_profile":"Profile 3","daily_limit":20},True)
        self.grants = permissions.save_scoped(self.profile,0,"*",{},
            {"@member":True,"run_tests":True,"submit_ai_decision":False},self.ids,True)
        self.sessions = {p:{"revision":bridge._config(p)["revision"],"chat_url":self.urls[p]} for p in (self.a,self.b)}

    def snapshot(self):
        return ([bridge._config(p) for p in self.ids],
                [bridge.shared_status(p) for p in self.ids],permissions.grants(self.profile))

    def test_atomic_exact_two_projects_and_no_extra_permission(self):
        before = self.snapshot()
        result = bridge.setup_sessions(self.profile,1,self.sessions,True)
        self.assertEqual(set(result["projects"]),{self.a,self.b})
        after = self.snapshot()
        self.assertEqual(before[1], after[1])
        self.assertEqual(before[0][2], after[0][2])
        self.assertEqual(before[2]["shared"]["defaults"],after[2]["shared"]["defaults"])
        self.assertEqual(before[2]["projects"][self.c],after[2]["projects"][self.c])
        for p in (self.a,self.b):
            config = bridge._config(p)
            self.assertEqual(config["chat_url"],self.urls[p])
            self.assertTrue(config["chat_send_enabled"])
            self.assertEqual(config["daily_limit"],20)
            self.assertEqual(set(after[2]["projects"][p])-set(before[2]["projects"][p]),bridge.SESSION_GRANTS)
        # A repeated save with fresh versions is a no-op.
        sessions = {p:{"revision":bridge._config(p)["revision"],"chat_url":self.urls[p]} for p in (self.a,self.b)}
        bridge.setup_sessions(self.profile,2,sessions,True)
        self.assertEqual(self.snapshot(),after)

    def test_two_projects_share_one_conversation_only_when_chosen(self):
        shared = {p:{**entry,"chat_url":self.urls[self.a]} for p,entry in self.sessions.items()}
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError,"Choose to share it"):
            bridge.setup_sessions(self.profile,1,shared,True)
        self.assertEqual(self.snapshot(),before)
        bridge.setup_sessions(self.profile,1,shared,True,True)
        self.assertEqual(bridge._config(self.a)["chat_url"],bridge._config(self.b)["chat_url"])
        # Saving an unrelated project later does not require choosing again, but joining the chat does.
        entry = {"revision":bridge._config(self.c)["revision"],"chat_url":self.urls[self.c]}
        bridge.setup_sessions(self.profile,2,{self.c:entry},True)
        entry = {"revision":bridge._config(self.c)["revision"],"chat_url":self.urls[self.a]}
        with self.assertRaisesRegex(ValueError,"Choose to share it"):
            bridge.setup_sessions(self.profile,3,{self.c:entry},True)

    def test_refuses_bad_confirmation_stale_duplicate_and_nonmember(self):
        before = self.snapshot()
        cases = [
            (1,self.sessions,False),
            (0,self.sessions,True),
            (1,{**self.sessions,self.b:{"revision":99,"chat_url":self.urls[self.b]}},True),
            (1,{**self.sessions,self.b:{"revision":self.sessions[self.b]["revision"],"chat_url":self.urls[self.a]}},True),
            (1,{**self.sessions,self.b:{"revision":self.sessions[self.b]["revision"],"chat_url":"https://example.com/"}},True),
            (1,{**self.sessions,"missing":{"revision":0,"chat_url":self.urls[self.c]}},True),
        ]
        for rev,sessions,confirmed in cases:
            with self.subTest(rev=rev,sessions=sessions,confirmed=confirmed):
                with self.assertRaises(ValueError):
                    bridge.setup_sessions(self.profile,rev,sessions,confirmed)
                self.assertEqual(self.snapshot(),before)
        permissions.save_scoped(self.profile,1,self.b,{}, {},self.ids,True)
        before=self.snapshot()
        with self.assertRaises(ValueError):
            bridge.setup_sessions(self.profile,2,self.sessions,True)
        self.assertEqual(self.snapshot(),before)

    def test_access_restriction_and_unselected_route_duplicate(self):
        permissions.set_development(self.b,"read_only",0,True)
        before=self.snapshot()
        with self.assertRaises(ValueError):
            bridge.setup_sessions(self.profile,1,self.sessions,True)
        self.assertEqual(self.snapshot(),before)
        permissions.set_development(self.b,"full_development",1,True)
        c=bridge._config(self.c)
        bridge.configure(self.c,True,True,c["daily_limit"],c["rules"],c["revision"],True,"Profile 3","chat",self.urls[self.a],True)
        before=self.snapshot()
        with self.assertRaises(ValueError):
            bridge.setup_sessions(self.profile,1,self.sessions,True)
        self.assertEqual(self.snapshot(),before)

    def test_worker_rejects_remote_setup(self):
        import adm_worker
        with self.assertRaisesRegex(ValueError,"locally"):
            adm_worker.call("ai_bridge_setup_sessions",{"_actor":{"profile":self.profile},
                "profile":self.profile,"permission_revision":1,"sessions":self.sessions,"confirmed":True})
