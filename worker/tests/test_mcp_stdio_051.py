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
                self.assertTrue({"ask_ai_supervisor","get_ai_supervisor","open_ai_browser"} <= tools)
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
