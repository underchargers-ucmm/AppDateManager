import pathlib
import tempfile
import unittest
from unittest.mock import patch
import adm_ai_bridge as bridge
import adm_permissions as permissions
import adm_store as store


class SharedProjectSettings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        for module in (store, bridge):
            handle = patch.object(module, "ROOT", root)
            handle.start()
            self.addCleanup(handle.stop)
        with store.database() as db:
            self.a = store.save_project(db, {"name": "First", "repo": str(root)})["id"]
            self.b = store.save_project(db, {"name": "Second", "repo": str(root)})["id"]
        self.revisions = {self.a: 0, self.b: 0}

    def test_shared_editor_is_atomic_and_keeps_routes(self):
        with patch.object(bridge, "chrome_profiles", return_value=[{"id":"Profile 1","name":"QA"},{"id":"Profile 2","name":"QA2"}]):
            urls = ["https://chatgpt.com/c/11111111-1111-4111-8111-111111111111",
                    "https://chatgpt.com/c/22222222-2222-4222-8222-222222222222"]
            for ident,url in zip((self.a,self.b),urls):
                bridge.configure(ident, True, True, 12, ident, 0, True, "Profile 1", "chat", url, True)
            before = {p:bridge._config(p) for p in self.revisions}
            with self.assertRaises(ValueError):
                bridge.configure_all({self.a:1,self.b:0}, {"daily_limit":6}, True)
            self.assertEqual({p:bridge._config(p) for p in self.revisions}, before)
            with self.assertRaises(ValueError):
                bridge.configure_all({self.a:1,self.b:1}, {"chat_url":urls[0]}, True)
            with self.assertRaises(ValueError):
                bridge.configure_all({self.a:1}, {"enabled":False}, True)
            with self.assertRaises(ValueError):
                bridge.configure_all({self.a:1,self.b:1}, {"enabled":False}, False)
            result = bridge.configure_all({self.a:1,self.b:1}, {"rules":"Shared rule","daily_limit":9}, True)
            self.assertEqual([result[p]["chat_url"] for p in (self.a,self.b)], urls)
            self.assertTrue(all(result[p]["chat_send_enabled"] for p in result))
            self.assertTrue(all(result[p]["rules"] == "Shared rule" and result[p]["daily_limit"] == 9 for p in result))
            result = bridge.configure_all({self.a:2,self.b:2}, {"browser_profile":"Profile 2"}, True)
            self.assertTrue(all(not result[p]["chat_send_enabled"] for p in result))
            self.assertEqual([result[p]["chat_url"] for p in (self.a,self.b)], urls)

    def test_access_profile_requires_complete_current_scope(self):
        before = {p:permissions.development_status(p) for p in self.revisions}
        revisions = {p:before[p]["revision"] for p in before}
        with self.assertRaises(ValueError):
            permissions.set_development_all({self.a:revisions[self.a]}, "full_development", True)
        with self.assertRaises(ValueError):
            permissions.set_development_all({**revisions,self.b:99}, "full_development", True)
        with self.assertRaises(ValueError):
            permissions.set_development_all(revisions, "full_development", False)
        self.assertEqual({p:permissions.development_status(p) for p in before}, before)
        result = permissions.set_development_all(revisions, "standard_development", True)
        self.assertTrue(all(result[p]["profile"] == "standard_development" for p in result))

    def test_ai_individual_exception_survives_later_save_all(self):
        common = {"rules":"Shared", "daily_limit":12, "enabled":True}
        base = bridge.configure_all(self.revisions, common, True)
        before = base[self.a]
        bridge.configure(self.a, before["enabled"], before["browser_enabled"], 4,
                         before["rules"], before["revision"], True)
        self.assertEqual(bridge.shared_status(self.a)["overrides"], ["daily_limit"])
        versions = {p:bridge._config(p)["revision"] for p in self.revisions}
        result = bridge.configure_all(versions, {"rules":"New shared", "daily_limit":8}, True, 1)
        self.assertEqual(result[self.a]["daily_limit"],4)
        self.assertEqual(result[self.b]["daily_limit"],8)
        self.assertTrue(all(result[p]["rules"] == "New shared" for p in result))
        restored=bridge.inherit_shared(self.a,result[self.a]["revision"],2,True)
        self.assertEqual(restored["daily_limit"],8)
        self.assertEqual(bridge.shared_status(self.a)["overrides"],[])
        self.assertEqual(bridge._config(self.b),result[self.b])

    def test_profile_exception_survives_later_shared_default(self):
        initial={p:permissions.development_status(p)["revision"] for p in self.revisions}
        result=permissions.set_development_all(initial,"standard_development",True)
        a=permissions.set_development(self.a,"read_only",result[self.a]["revision"],True)
        self.assertTrue(a["shared"]["overridden"])
        result=permissions.set_development_all({p:permissions.development_status(p)["revision"] for p in initial},"full_development",True,1)
        self.assertEqual(result[self.a]["profile"],"read_only")
        self.assertEqual(result[self.b]["profile"],"full_development")
        again=permissions.set_development(self.a,"full_development",result[self.a]["revision"],True)
        self.assertFalse(again["shared"]["overridden"])

    def test_mcp_shared_defaults_and_individual_exceptions(self):
        ids=[self.a,self.b]
        p="fixture"
        base=permissions.save_scoped(p,0,"*",{},{"@member":True,"run_tests":True,"start_build":False},ids,True)
        self.assertTrue(all(base["projects"][x]==["run_tests"] for x in ids))
        # Project A explicitly denies run_tests. Other permissions still follow all-project settings.
        one=permissions.save_scoped(p,1,self.a,{self.a:[]},{},ids,True)
        self.assertEqual(one["shared"]["overrides"][self.a],{"run_tests": False})
        later=permissions.save_scoped(p,2,"*",{},{"run_tests":True,"start_build":True},ids,True)
        self.assertEqual(later["projects"][self.a],["start_build"])
        self.assertEqual(later["projects"][self.b],["run_tests","start_build"])
        with self.assertRaises(ValueError):
            permissions.save_scoped(p,2,"*",{},{"start_build":False},ids,True)
        with self.assertRaises(ValueError):
            permissions.save_scoped(p,3,"*",{},{"publish_ota":True},[self.a],True)
        self.assertEqual(permissions.grants(p),later)
        restored=permissions.save_scoped(p,3,self.a,{}, {}, ids, True, True)
        self.assertEqual(restored["projects"][self.a],restored["projects"][self.b])
        self.assertNotIn(self.a,restored["shared"]["overrides"])
        # Selectively excluding one project remains an exception after a shared Save All.
        removed=permissions.save_scoped(p,4,self.a,{}, {}, ids, True)
        self.assertNotIn(self.a,removed["projects"])
        again=permissions.save_scoped(p,5,"*",{},{"@member":True},ids,True)
        self.assertNotIn(self.a,again["projects"])
        self.assertIn(self.b,again["projects"])
