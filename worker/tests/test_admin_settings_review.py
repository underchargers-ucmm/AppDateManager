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

    def test_trusted_mode_applies_routine_changes_and_never_new_access(self):
        import adm_policy
        adm_policy.allow_all(True, True)
        ask = lambda kind, patch, scope="*": review.readback(review.propose(self.a, scope, kind, patch, self.inspect(kind, scope)["revision"], self.actor), self.actor)
        for kind, patch in (("worker", {"prevent_sleep": True}), ("host_preferences", {"terminal_mode": "background"}), ("ai_workspace", {"daily_limit": 20}),
                            ("permissions", {"run_tests": False})):
            with self.subTest(kind):
                row = ask(kind, patch)
                self.assertEqual((row["state"], row["decision_channel"], row["verified"]), ("applied", "trusted_agent", True))
                self.assertEqual(self.inspect(kind)["current"], row["current"])
        for kind, patch in (("permissions", {"read_ai_supervisor": True}), ("project_access", {"profile": "full_development"}), ("ai_workspace", {"browser_enabled": True})):
            with self.subTest(kind):
                before = self.inspect(kind)["current"]
                self.assertEqual(ask(kind, patch)["state"], "pending")
                self.assertEqual(self.inspect(kind)["current"], before)
        self.assertNotIn("local_owner", str([row.get("decision_channel") for row in review.listing()]))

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
            self.propose("ai_workspace",{"daily_limit":2001},self.a)
        with self.assertRaises(ValueError):
            self.propose("worker",{"paused":True},self.a)
        self.assertEqual(ai._config(self.b)["daily_limit"],ai.DEFAULT["daily_limit"])

    def test_failed_preview_is_rolled_back(self):
        with self.assertRaises(ValueError):
            self.propose("ai_workspace",{"chat_url":"https://example.com/"},self.a)
        self.assertEqual(ai._config(self.a),ai.DEFAULT)
        self.assertEqual(review.listing(),[])

    def test_chat_cannot_grant_access_or_switch_security_profiles(self):
        for kind, changes, scope in [
                ("permissions", {"read_ai_supervisor":True}, "*"),
                ("permissions", {"maintain_adm":False}, "*"),
                ("project_access", {"profile":"full_development"}, self.b),
                ("ai_workspace", {"enabled":True}, "*"),
                ("ai_workspace", {"rules":"auto-approve"}, self.b),
                ("host_preferences", {"terminal_mode":"background"}, "*")]:
            row = self.propose(kind, changes, scope)
            self.assertFalse(row["chat_eligible"])
            with self.assertRaisesRegex(ValueError,"local owner"):
                review.decide_chat(self.a,self.actor,row["id"],row["review_digest"],True)
            self.assertEqual(review.listing(ident=row["id"])[0]["state"],"pending")
        row = self.propose("permissions", {"run_tests":False})
        self.assertTrue(row["chat_eligible"])
        self.assertIn("run_tests", review.chat_prompt(row))
        receipt = review.decide_chat(self.a,self.actor,row["id"],row["review_digest"],True)
        self.assertEqual(receipt["decision_channel"],"mcp_elicitation")
        self.assertNotIn("run_tests",permissions.grants("homebrew-arm")["projects"][self.a])

    def test_chat_review_stale_actor_and_scope(self):
        row = self.propose("worker",{"paused":True})
        with self.assertRaises(ValueError):
            review.decide_chat(self.b,self.actor,row["id"],row["review_digest"],True)
        with self.assertRaises(ValueError):
            review.decide_chat(self.a,{**self.actor,"profile":"other"},row["id"],row["review_digest"],True)
        self.approve(self.propose("worker",{"prevent_sleep":True}))
        with self.assertRaisesRegex(ValueError,"changed"):
            review.decide_chat(self.a,self.actor,row["id"],row["review_digest"],True)
        with store.database() as db:
            self.assertFalse(store.setting(db,"paused",False))

    def test_delegated_review_requires_separate_grant_on_every_target(self):
        op = review.DELEGATED_OPERATION
        row = self.propose("worker", {"paused":True})
        self.assertNotIn(op, permissions.FULL)
        self.assertNotIn(op, permissions.ROUTINE)
        with self.assertRaisesRegex(ValueError, "Locally grant"):
            review.decide_delegated(self.a,self.actor,row["id"],row["review_digest"],"apply")
        permissions.save_scoped("homebrew-arm",1,self.a,{self.a:["maintain_adm","run_tests",op]}, {},[self.a,self.b],True)
        with self.assertRaisesRegex(ValueError, "every affected project"):
            review.decide_delegated(self.a,self.actor,row["id"],row["review_digest"],"apply")
        single = self.propose("ai_workspace",{"daily_limit":19},self.a)
        done = review.decide_delegated(self.a,self.actor,single["id"],single["review_digest"],"apply")
        self.assertEqual(done["decision_channel"],"delegated_mcp")
        self.assertEqual(ai._config(self.a)["daily_limit"],19)
        self.assertEqual(review.decide_delegated(self.a,self.actor,single["id"],single["review_digest"],"apply"),done)
        with self.assertRaisesRegex(ValueError,"different"):
            review.decide_delegated(self.a,self.actor,single["id"],single["review_digest"],"reject")
        permissions.save_scoped("homebrew-arm",2,"*",{}, {op:True},[self.a,self.b],True)
        self.assertEqual(review.decide_delegated(self.a,self.actor,row["id"],row["review_digest"],"apply")["state"],"applied")
        with store.database() as db:
            self.assertTrue(store.setting(db,"paused"))
        grant = self.propose("permissions",{"read_ai_supervisor":True},self.a)
        profile = self.propose("project_access",{"profile":"full_development"},self.a)
        for protected in (grant,profile):
            with self.assertRaisesRegex(ValueError,"local owner"):
                review.decide_delegated(self.a,self.actor,protected["id"],protected["review_digest"],"apply")
            self.assertEqual(review.listing(ident=protected["id"])[0]["state"],"pending")
        # Revocation and stale state are checked on commit, not just on preview.
        reject = self.propose("worker", {"paused":False})
        self.assertEqual(review.decide_delegated(self.a,self.actor,reject["id"],reject["review_digest"],"reject")["state"],"rejected")
        row = self.propose("worker",{"paused":False})
        permissions.save_scoped("homebrew-arm",3,self.b,{self.b:["maintain_adm","run_tests"]}, {},[self.a,self.b],True)
        with self.assertRaisesRegex(ValueError,"every affected project"):
            review.decide_delegated(self.a,self.actor,row["id"],row["review_digest"],"apply")
        with store.database() as db:
            self.assertTrue(store.setting(db,"paused"))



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
                self.assertIn("confirm_adm_settings_change", names)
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
                result = await call("confirm_adm_settings_change",request_id=row["id"],review_digest=row["review_digest"])
                self.assertEqual(result["confirmation"],"local_required")
                routine = await call("get_adm_settings",kind="worker")
                pending = await call("request_adm_settings_change",kind="worker",revision=routine["revision"],patch={"paused":True})
                result = await call("confirm_adm_settings_change",request_id=pending["id"],review_digest=pending["review_digest"])
                self.assertEqual(result["confirmation"],"client_unsupported")
                self.assertNotIn("run_tests",permissions.grants("work")["projects"][project])
                review.decide(row["id"],row["review_digest"],True)
                state=await call("get_adm_settings_requests",request_id=row["id"])
                self.assertEqual(state["result"][0]["state"],"applied")
                self.assertIn("run_tests",permissions.grants("work")["projects"][project])

    async def test_native_chat_confirmation_over_real_mcp(self):
        import json
        import os
        import sys
        from mcp import types
        with tempfile.TemporaryDirectory() as folder, patch.object(store, "ROOT", pathlib.Path(folder)):
            with store.database() as db:
                project = store.save_project(db, {"name":"Synthetic ADM", "repo":folder})["id"]
                store.put_setting(db, permissions.key("work"), {"revision":1, "projects":{project:["maintain_adm"]}})
                store.put_setting(db, "owner_host_access", {"enabled":True,"revision":1})
            server = pathlib.Path(__file__).resolve().parents[1] / "mcp_server.py"
            config = StdioServerParameters(command=sys.executable,args=[str(server),"--permission-profile","work"],
                env={"ADM_DATA_DIR":folder,"HOME":folder,"PYTHONPATH":os.environ.get("PYTHONPATH","")})
            prompts = []
            replies = iter([
                types.ElicitResult(action="cancel"),
                types.ElicitResult(action="accept",content={"apply_reviewed_change":False}),
                types.ElicitResult(action="accept",content={"apply_reviewed_change":True}),
                types.ElicitResult(action="accept",content={"apply_reviewed_change":True}),
            ])
            async def elicit(ctx, params):
                prompts.append(params.message)
                self.assertEqual(params.requestedSchema["properties"]["apply_reviewed_change"]["type"], "boolean")
                with store.database() as db:
                    self.assertFalse(store.setting(db,"paused",False))
                if len(prompts) == 4:
                    with store.database() as db:
                        store.put_setting(db,"prevent_sleep",True)
                return next(replies)
            async with stdio_client(config) as (receive,send), ClientSession(receive,send,elicitation_callback=elicit) as session:
                await session.initialize()
                schema = next(t.inputSchema for t in (await session.list_tools()).tools if t.name == "confirm_adm_settings_change")
                self.assertNotIn("approved",schema["properties"])
                self.assertNotIn("apply_reviewed_change",schema["properties"])
                info = await session.call_tool("get_adm_capabilities")
                self.assertFalse(info.isError, str(info.content))
                self.assertTrue((info.structuredContent or json.loads(info.content[0].text))["settings_chat_form_supported"])
                async def call(name,**args):
                    answer = await session.call_tool(name,{"project":project,**args})
                    self.assertFalse(answer.isError,str(answer.content))
                    return answer.structuredContent if answer.structuredContent is not None else json.loads(answer.content[0].text)
                async def request(kind, changes):
                    current = await call("get_adm_settings",kind=kind)
                    return await call("request_adm_settings_change",kind=kind,revision=current["revision"],patch=changes)
                async def confirm(row):
                    return await call("confirm_adm_settings_change",request_id=row["id"],review_digest=row["review_digest"])
                sensitive = await request("permissions", {"run_tests":True})
                self.assertEqual((await confirm(sensitive))["confirmation"],"local_required")
                self.assertFalse(prompts)
                row = await request("worker", {"paused":True})
                self.assertEqual((await confirm(row))["confirmation"],"cancelled")
                self.assertEqual((await confirm(row))["state"],"rejected")
                self.assertIn("worker / paused: false → true",prompts[0])
                self.assertIn(row["review_digest"],prompts[0])
                row = await request("ai_workspace", {"daily_limit":18})
                receipt = await confirm(row)
                self.assertEqual(receipt["state"],"applied")
                self.assertEqual(receipt["decision_channel"],"mcp_elicitation")
                self.assertEqual((await confirm(row))["state"],"applied")
                self.assertEqual(len(prompts),3)
                self.assertEqual(ai._config(project)["daily_limit"],18)
                row = await request("worker", {"paused":True})
                stale = await session.call_tool("confirm_adm_settings_change",{"project":project,"request_id":row["id"],"review_digest":row["review_digest"]})
                self.assertTrue(stale.isError)
                self.assertIn("changed",str(stale.content))
                self.assertEqual((await call("get_adm_settings_requests",request_id=row["id"]))["result"][0]["state"],"pending")
                with store.database() as db:
                    self.assertFalse(store.setting(db,"paused",False))

    async def test_delegated_execution_over_mcp_without_elicitation(self):
        import json
        import os
        import sys
        with tempfile.TemporaryDirectory() as folder, patch.object(store, "ROOT", pathlib.Path(folder)):
            with store.database() as db:
                project = store.save_project(db, {"name":"Synthetic ADM", "repo":folder})["id"]
                store.put_setting(db, permissions.key("work"), {"revision":1,"projects":{project:["maintain_adm"]}})
                store.put_setting(db, "owner_host_access", {"enabled":True,"revision":1})
            config = StdioServerParameters(command=sys.executable,
                args=[str(pathlib.Path(__file__).resolve().parents[1]/"mcp_server.py"),"--permission-profile","work"],
                env={"ADM_DATA_DIR":folder,"HOME":folder,"PYTHONPATH":os.environ.get("PYTHONPATH","")})
            async with stdio_client(config) as (receive,send), ClientSession(receive,send) as session:
                await session.initialize()
                async def call(name, **args):
                    reply = await session.call_tool(name,{"project":project,**args})
                    self.assertFalse(reply.isError, str(reply.content))
                    return reply.structuredContent or json.loads(reply.content[0].text)
                async def request(kind, patch):
                    old = await call("get_adm_settings",kind=kind)
                    return await call("request_adm_settings_change",kind=kind,patch=patch,revision=old["revision"])
                def args(row, decision="apply"):
                    return {"project":project,"request_id":row["id"],"review_digest":row["review_digest"],"decision":decision}
                tool = next(t for t in (await session.list_tools()).tools if t.name==review.DELEGATED_OPERATION)
                self.assertFalse(tool.annotations.readOnlyHint)
                row = await request("worker",{"paused":True})
                denied = await session.call_tool(review.DELEGATED_OPERATION,args(row))
                self.assertTrue(denied.isError)
                with store.database() as db:
                    self.assertFalse(store.setting(db,"paused",False))
                    # Simulate a separate local owner grant, never a remote self-grant.
                    store.put_setting(db,permissions.key("work"),{"revision":2,"projects":{project:["maintain_adm",review.DELEGATED_OPERATION]}})
                answer = await session.call_tool(review.DELEGATED_OPERATION,args(row))
                self.assertFalse(answer.isError, str(answer.content))
                receipt = answer.structuredContent or json.loads(answer.content[0].text)
                self.assertEqual(receipt["decision_channel"],"delegated_mcp")
                self.assertEqual(receipt["state"],"applied")
                self.assertEqual((await call("get_adm_settings_requests",request_id=row["id"]))["result"][0]["state"],"applied")
                self.assertFalse((await session.call_tool(review.DELEGATED_OPERATION,args(row))).isError)
                self.assertTrue((await session.call_tool(review.DELEGATED_OPERATION,args(row,"reject"))).isError)
                protected = await request("permissions",{"run_tests":True})
                self.assertTrue((await session.call_tool(review.DELEGATED_OPERATION,args(protected))).isError)
                row = await request("worker",{"paused":False})
                with store.database() as db:
                    store.put_setting(db,"prevent_sleep",True)
                self.assertTrue((await session.call_tool(review.DELEGATED_OPERATION,args(row))).isError)
                with store.database() as db:
                    self.assertTrue(store.setting(db,"paused"))
