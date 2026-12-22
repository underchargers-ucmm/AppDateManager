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
