import pathlib
import tempfile
import unittest
from unittest.mock import patch

import adm_ai_bridge as ai
import adm_host
import adm_permissions as permissions
import adm_settings_review as review
import adm_store as store
import adm_worker


class AdminReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = pathlib.Path(tmp.name)
        for module in (store, ai, adm_host):
            handle = patch.object(module, "ROOT", root)
            handle.start()
            self.addCleanup(handle.stop)
        with store.database() as db:
            self.a,self.b = [store.save_project(db, {"name": p, "repo": str(root)})["id"] for p in ("ADM","QA")]
            store.put_setting(db, "owner_host_access", {"enabled": True, "revision": 1})
        self.actor = {"source":"mcp", "profile":"homebrew-arm", "legacy":[], "allowed":[]}
        permissions.save_scoped("homebrew-arm",0,"*",{}, {"@member":True,"maintain_adm":True,"run_tests":True},[self.a,self.b],True)

    def inspect(self, kind, scope="*"):
        return review.inspect(self.a, scope, kind, self.actor)

    def propose(self, kind, patch, scope="*"):
        old = self.inspect(kind,scope)
        row = review.propose(self.a, scope, kind, patch, old["revision"], self.actor)
        self.assertEqual(self.inspect(kind,scope),old)
        return row

    def approve(self, row):
        return review.decide(row["id"],row["review_digest"],True)

    def test_shared_grants_preview_atomic_and_duplicate(self):
        # Explicit project exception must survive the shared default.
        permissions.save_scoped("homebrew-arm",1,self.b,{self.b:["maintain_adm","run_tests","ask_ai_supervisor"]},{},[self.a,self.b],True)
        row=self.propose("permissions",{"ask_ai_supervisor":False,"read_ai_supervisor":True})
        self.assertEqual(row["id"], self.propose("permissions",row["patch"])["id"])
        self.assertNotIn("read_ai_supervisor", permissions.grants("homebrew-arm")["projects"][self.a])
        self.assertEqual(self.approve(row)["state"],"applied")
        self.assertEqual(self.inspect("permissions")["current"],row["after"])
        self.assertIn("ask_ai_supervisor", permissions.grants("homebrew-arm")["projects"][self.b])
        with self.assertRaises(ValueError):
            self.approve(row)

    def test_project_override_and_stale_request(self):
        row=self.propose("permissions",{"read_ai_supervisor":True},self.b)
        permissions.save_scoped("homebrew-arm",1,self.b,{self.b:["maintain_adm"]},{},[self.a,self.b],True)
        with self.assertRaisesRegex(ValueError,"changed"):
            self.approve(row)
        self.assertNotIn("read_ai_supervisor",permissions.grants("homebrew-arm")["projects"][self.b])
        fresh=self.propose("permissions",{"read_ai_supervisor":True},self.b)
        self.approve(fresh)
        self.assertNotIn("read_ai_supervisor",permissions.grants("homebrew-arm")["projects"][self.a])
        self.assertIn("read_ai_supervisor",permissions.grants("homebrew-arm")["projects"][self.b])

    def test_local_only_reject_and_wrong_digest(self):
        row=self.propose("worker",{"paused":True})
        with self.assertRaisesRegex(ValueError,"locally"):
            adm_worker.call("admin_settings_decide", {"id":row["id"],"review_digest":row["review_digest"],
                                                     "approved":True,"_actor":self.actor})
        with self.assertRaises(ValueError):
            review.decide(row["id"],"bad",True)
        self.assertEqual(review.decide(row["id"],row["review_digest"],False)["state"],"rejected")
        with store.database() as db:
            self.assertFalse(store.setting(db,"paused",False))

    def test_access_ai_and_worker_preferences(self):
        row=self.propose("project_access",{"profile":"full_development"},self.b)
        self.approve(row)
        self.assertEqual(permissions.development_status(self.b)["profile"],"full_development")
        row=self.propose("ai_workspace",{"daily_limit":20})
        self.approve(row)
        self.assertEqual(ai._config(self.b)["daily_limit"],20)
        self.approve(self.propose("worker",{"prevent_sleep":True}))
        self.approve(self.propose("host_preferences",{"terminal_mode":"background"}))
        with store.database() as db:
            self.assertTrue(store.setting(db,"prevent_sleep"))
            self.assertEqual(store.setting(db,"owner_host_access")["terminal_mode"],"background")

    def test_scope_and_revocation_and_validation(self):
        row=self.propose("ai_workspace",{"daily_limit":22},self.b)
        permissions.save_scoped("homebrew-arm",1,self.b,{}, {},[self.a,self.b],True)
        with self.assertRaises(ValueError):
            self.approve(row)
        with self.assertRaises(ValueError):
            self.inspect("permissions")
        with self.assertRaises(ValueError):
            self.propose("permissions",{"@member":True},self.a)
        with self.assertRaises(ValueError):
            self.propose("ai_workspace",{"daily_limit":31},self.a)
        with self.assertRaises(ValueError):
            self.propose("worker",{"paused":True},self.a)
        self.assertEqual(ai._config(self.b)["daily_limit"],ai.DEFAULT["daily_limit"])

    def test_failed_preview_is_rolled_back(self):
        with self.assertRaises(ValueError):
            self.propose("ai_workspace",{"chat_url":"https://example.com/"},self.a)
        self.assertEqual(ai._config(self.a),ai.DEFAULT)
        self.assertEqual(review.listing(),[])

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


@unittest.skipUnless(ClientSession is not None, "MCP package is not installed")
class ReviewTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_review_receipt_over_real_mcp(self):
        import json
        import os
        import sys
        with tempfile.TemporaryDirectory() as folder, patch.object(store, "ROOT", pathlib.Path(folder)):
            with store.database() as db:
                project = store.save_project(db, {"name":"ADM", "repo":folder})["id"]
                store.put_setting(db, permissions.key("work"), {"revision":1, "projects":{project:["maintain_adm"]}})
                store.put_setting(db, "owner_host_access", {"enabled":True,"revision":1})
            pathlib.Path(folder,"worker-output.log").write_text("synthetic diagnostic\nPASSWORD=must-not-leak\n")
            server = pathlib.Path(__file__).resolve().parents[1] / "mcp_server.py"
            config = StdioServerParameters(command=sys.executable,args=[str(server),"--permission-profile","work"],
                env={"ADM_DATA_DIR":folder,"HOME":folder,"PYTHONPATH":os.environ.get("PYTHONPATH","")})
            async with stdio_client(config) as (receive,send), ClientSession(receive,send) as session:
                await session.initialize()
                names={t.name for t in (await session.list_tools()).tools}
                self.assertTrue({"get_adm_logs","get_adm_settings","request_adm_settings_change","get_adm_settings_requests"} <= names)
                self.assertNotIn("admin_settings_decide",names)
                async def call(name,**args):
                    answer=await session.call_tool(name,{"project":project,**args})
                    self.assertFalse(answer.isError,str(answer.content))
                    return answer.structuredContent if answer.structuredContent is not None else json.loads(answer.content[0].text)
                data=await call("get_adm_logs",source="worker",offset=0)
                self.assertIn("synthetic diagnostic",data["output"])
                self.assertNotIn("must-not-leak",data["output"])
                current=await call("get_adm_settings",kind="permissions")
                row=await call("request_adm_settings_change",kind="permissions",revision=current["revision"],patch={"run_tests":True})
                self.assertEqual(row["state"],"pending")
                self.assertNotIn("run_tests",permissions.grants("work")["projects"][project])
                review.decide(row["id"],row["review_digest"],True)
                state=await call("get_adm_settings_requests",request_id=row["id"])
                self.assertEqual(state["result"][0]["state"],"applied")
                self.assertIn("run_tests",permissions.grants("work")["projects"][project])
