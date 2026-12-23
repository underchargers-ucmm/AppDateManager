"""Exercise the actual MCP stdio transport against isolated state."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import adm_permissions as permissions
import adm_store as store

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


@unittest.skipUnless(ClientSession is not None, "MCP package is not installed")
class McpStdioTests(unittest.IsolatedAsyncioTestCase):
    def unpack(self, reply):
        self.assertFalse(reply.isError, str(reply.content))
        return reply.structuredContent if reply.structuredContent is not None else json.loads(reply.content[0].text)

    async def test_full_profile_refresh_and_local_release_boundary(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(store, "ROOT", Path(folder).resolve()):
            with store.database() as db:
                project = store.save_project(db, {"name": "Authorized", "repo": folder,
                                                  "ota": {"channel": "preview"}})["id"]
                other = store.save_project(db, {"name": "Other", "repo": folder})["id"]
            server = Path(__file__).resolve().parents[1] / "mcp_server.py"
            configuration = StdioServerParameters(
                command=sys.executable, args=[str(server), "--project", project, "--allow", "publish_ota"],
                env={"ADM_DATA_DIR": folder, "PYTHONPATH": os.environ.get("PYTHONPATH", "")},
            )
            async with stdio_client(configuration) as (receive, send), ClientSession(receive, send) as session:
                await session.initialize()
                tools = {entry.name for entry in (await session.list_tools()).tools}
                self.assertTrue({"run_device_diagnostic","get_diagnostic_timeline","get_diagnostic_history",
                                 "compare_device_network","start_iphone_monitor","read_iphone_monitor",
                                 "stop_runtime_monitor"} <= tools)
                schemas = {entry.name:entry.inputSchema for entry in (await session.list_tools()).tools}
                self.assertIn("runtime_start",schemas["run_device_diagnostic"]["properties"]["action"]["enum"])
                for name,params in (("start_iphone_monitor",dict(device="other",artifact=1,approved=True)),
                                    ("get_diagnostic_history",dict(role="client")),
                                    ("run_device_diagnostic",dict(role="bad",action="runtime_start")),
                                    ("compare_device_network",dict(role="client",artifact=1,probe="ping_test",profile="slow"))):
                    self.assertTrue((await session.call_tool(name,dict(project=project,**params))).isError)
                denied = await session.call_tool("run_device_diagnostic", {"project":project, "role":"client","action":"display_state","approved":True})
                self.assertTrue(denied.isError)
                self.assertTrue({"classify_project_ota", "open_project_shell", "get_project_keys",
                                 "recover_built_apk", "run_physical_devices",
                                 "validate_project_environment", "request_project_release"} <= tools)
                info = self.unpack(await session.call_tool("get_adm_capabilities"))
                self.assertEqual(info["protocol_revision"], 6)
                self.assertNotIn("recover_artifact", info["project_grants"][project])
                target = {"sha": "a" * 40, "channel": "preview"}
                direct = await session.call_tool("publish_ota", {"project": project, **target, "approved": True})
                self.assertTrue(direct.isError)

                permissions.set_development(project, "full_development", 0, True)
                info = self.unpack(await session.call_tool("get_adm_capabilities"))
                self.assertEqual(info["granted_projects"], [project])
                self.assertTrue({"classify_ota", "interactive_terminal", "read_project_keys", "recover_artifact",
                                 "run_assigned_device", "validate_project_keys"} <= set(info["project_grants"][project]))
                self.assertTrue((await session.call_tool("get_project_keys", {"project": other})).isError)
                self.assertFalse((await session.call_tool("backup_project_environment", {"project": project})).isError)
                proposed = await session.call_tool("request_project_release",
                                                   {"project": project, "operation": "publish", "target": target})
                self.assertEqual(self.unpack(proposed)["state"], "pending")
                with store.database() as db:
                    self.assertIsNone(db.execute("SELECT 1 FROM jobs").fetchone())
                    store.put_setting(db,"device_lab_enabled:"+project,True)
                history = self.unpack(await session.call_tool("get_diagnostic_history",{"project":project,"role":"client"}))
                self.assertEqual(history,{"role":"client","runs":[]})
                self.assertTrue((await session.call_tool("get_diagnostic_history",{"project":other,"role":"client"})).isError)
                self.assertTrue((await session.call_tool("run_device_diagnostic",{
                    "project":project,"role":"client","action":"gsm_signal","asu":99,"seconds":3})).isError)

    async def test_owner_rule_binds_one_approval_to_one_real_call(self):
        import adm_host
        import adm_policy as policy
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as folder, \
                patch.object(store, "ROOT", Path(folder).resolve()), patch.object(adm_host, "ROOT", Path(folder).resolve()):
            with store.database() as db:
                project = store.save_project(db, {"name": "Rules", "repo": folder})["id"]
                store.put_setting(db, "owner_host_access", {"enabled": True, "revision": 1})
            permissions.save("homebrew-arm", {project: ["host_terminal", "host_files"]}, 0)
            policy.save_rule({"mode": "ask", "project": project, "operation": "host_terminal"}, True)
            server = Path(__file__).resolve().parents[1] / "mcp_server.py"
            config = StdioServerParameters(command=sys.executable, args=[str(server), "--permission-profile", "homebrew-arm"],
                env={"ADM_DATA_DIR": folder, "PYTHONPATH": os.environ.get("PYTHONPATH", ""), "HOME": home,
                     "PATH": os.environ["PATH"]})
            marker = Path(home) / "ran"
            call = {"project": project, "command": f"echo once >> {marker}", "shell": "bash", "mode": "background"}
            async with stdio_client(config) as (receive, send), ClientSession(receive, send) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                self.assertNotIn("policy_decide", tools)
                self.assertTrue(tools["get_permission_requests"].annotations.readOnlyHint)
                self.assertEqual(set(self.unpack(await session.call_tool("get_adm_capabilities"))["tool_catalog"]["tools"]), set(tools))
                blocked = await session.call_tool("host_run", call)
                self.assertIn("Waiting for the owner", blocked.content[0].text)
                self.assertFalse(marker.exists())
                row = policy.requests()[0]
                self.assertEqual((row["tool"], row["arguments"]["command"]), ("host_run", call["command"]))
                policy.decide(row["id"], row["review_digest"], "once", "local_owner")
                changed = await session.call_tool("host_run", {**call, "command": call["command"] + "; true"})
                self.assertIn("Waiting for the owner", changed.content[0].text)
                ran = await session.call_tool("host_run", call)
                self.assertFalse(ran.isError, ran.content)
                self.assertTrue((await session.call_tool("host_run", call)).isError)
                self.assertEqual(marker.read_text(), "once\n")
                mine = self.unpack(await session.call_tool("get_permission_requests", {"project": project, "request_id": row["id"]}))
                self.assertEqual(mine["result"][0]["receipt"]["result"], "succeeded")
                asked = self.unpack(await session.call_tool("request_permission", {"project": project, "operation": "run_tests", "reason": "QA"}))
                self.assertEqual(asked["state"], "pending")
                self.assertTrue((await session.call_tool("run_tests", {"project": project})).isError)

    async def test_ai_bridge_explicit_scope_and_deferred_owner(self):
        import uuid
        import adm_ai_bridge as bridge
        with tempfile.TemporaryDirectory() as folder, patch.object(store, "ROOT", Path(folder).resolve()):
            with store.database() as db:
                project = store.save_project(db, {"name": "Synthetic TRIF", "repo": folder})["id"]
                other = store.save_project(db, {"name": "Synthetic TSKR", "repo": folder})["id"]
            bridge.configure(project, True, False, 12, "", 0, True)
            server = Path(__file__).resolve().parents[1] / "mcp_server.py"
            args = [str(server), "--project", project, "--allow", "ask_ai_supervisor", "--allow", "read_ai_supervisor"]
            config = StdioServerParameters(command=sys.executable, args=args,
                env={"ADM_DATA_DIR": folder,"PYTHONPATH":os.environ.get("PYTHONPATH","")})
            async with stdio_client(config) as (receive, send), ClientSession(receive, send) as session:
                await session.initialize()
                tools = {entry.name for entry in (await session.list_tools()).tools}
                self.assertTrue({"ask_ai_supervisor","get_ai_supervisor","open_ai_browser","send_ai_chat_prompt","submit_ai_decision"} <= tools)
                self.assertNotIn("ai_bridge_owner_note", tools)
                ident = str(uuid.uuid4())
                request = {"project":project,"request_id":ident,"kind":"qa_plan","question":"Apply migration 1200?",
                           "requires_owner":True}
                response = self.unpack(await session.call_tool("ask_ai_supervisor", request))
                self.assertEqual(response["state"],"deferred")
                self.assertTrue(response["advisory_only"])
                self.assertEqual(self.unpack(await session.call_tool("get_ai_supervisor", {"project":project,
                    "request_id":ident}))["request_sha256"], response["request_sha256"])
                self.assertTrue((await session.call_tool("ask_ai_supervisor",{**request,"project":other})).isError)
                self.assertTrue((await session.call_tool("open_ai_browser",{"project":project,"target":"chatgpt"})).isError)


    async def test_chat_advisory_roundtrip_between_separate_mcp_clients(self):
        import uuid
        import adm_ai_bridge as bridge
        with tempfile.TemporaryDirectory() as folder, patch.object(store,"ROOT",Path(folder).resolve()):
            with store.database() as db:
                project=store.save_project(db,{"name":"Synthetic chat QA","repo":folder})["id"]
                other=store.save_project(db,{"name":"Other project","repo":folder})["id"]
            bridge.configure(project,True,True,12,"local synthetic QA",0,True,
                             chat_url="https://chatgpt.com/c/"+str(uuid.uuid4()))
            server=Path(__file__).resolve().parents[1]/"mcp_server.py"
            def config(ops):
                return StdioServerParameters(command=sys.executable,
                    args=[str(server),"--project",project]+[arg for op in ops for arg in ["--allow",op]],
                    env={"ADM_DATA_DIR":folder,"PYTHONPATH":os.environ.get("PYTHONPATH","")})
            claude=config(["ask_ai_supervisor","read_ai_supervisor"])
            gpt=config(["submit_ai_decision"])
            async with stdio_client(claude) as (cr,cs), ClientSession(cr,cs) as c:
                await c.initialize()
                ident=str(uuid.uuid4())
                item=self.unpack(await c.call_tool("ask_ai_supervisor",{"project":project,"request_id":ident,
                    "kind":"qa_plan","question":"Which local layout smoke test next?","requires_owner":False}))
                self.assertEqual(item["state"],"awaiting_chat")
                args={k:item[k] for k in ("project","request_id","request_sha256","policy_revision")}
                response={**args,"recommendation":"proceed_within_scope","reason":"Run the local synthetic layout smoke test.",
                          "next_safe_steps":["Record the result."]}
                self.assertTrue((await c.call_tool("submit_ai_decision",response)).isError)
                self.assertTrue((await c.call_tool("send_ai_chat_prompt",args)).isError)
                async with stdio_client(gpt) as (gr,gs), ClientSession(gr,gs) as g:
                    await g.initialize()
                    self.assertTrue((await g.call_tool("submit_ai_decision",{**response,"project":other})).isError)
                    self.assertTrue((await g.call_tool("submit_ai_decision",{**response,"request_sha256":"bad"})).isError)
                    self.assertEqual(self.unpack(await g.call_tool("submit_ai_decision",response))["state"],"answered")
                final=self.unpack(await c.call_tool("get_ai_supervisor",{"project":project,"request_id":ident}))
                self.assertTrue(final["advisory_only"])
                self.assertEqual(final["response"]["reason"],response["reason"])
                self.assertNotIn("chat_prompt",final)
