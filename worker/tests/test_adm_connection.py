import pathlib
import tempfile
import time
import unittest
from unittest.mock import patch

import adm_host as host
import adm_store as store
import adm_worker as worker
import adm_permissions as permissions


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for mod in (store,host):
            handle=patch.object(mod,"ROOT",pathlib.Path(tmp.name));handle.start();self.addCleanup(handle.stop)
        for mod,name,value in ((host,"installed_version","0.5.18"),(worker,"worker_active",True),(permissions,"service_running",False),(host,"launchd","running")):
            handle=patch.object(mod,name,return_value=value);handle.start();self.addCleanup(handle.stop)
            if name=="service_running": self.homebrew=handle
        with store.database() as db:
            store.put_setting(db,"worker",{"bundle_version":"0.5.18"})
            store.put_setting(db,"self_update_health",{"finished":time.time()-10})
            store.put_setting(db,"mcp_seen:test",{"at":time.time()-20,"protocol":permissions.PROTOCOL,"version":"0.5.17"})

    def test_local_update_success_not_remote(self):
        result,tunnel=host.connection_status()
        self.assertEqual(result["local_worker"],"running")
        self.assertIsNone(result["mcp_initialized"])
        self.assertEqual(result["tunnel_service"],"running")
        self.assertEqual(result["remote"],"not_yet_verified")
        self.assertFalse(tunnel["homebrew_running"])
        with store.database() as db:
            store.put_setting(db,"mcp_seen:test",{"at":time.time(),"protocol":permissions.PROTOCOL,"version":"0.5.18"})
        self.assertEqual(host.connection_status()[0]["remote"],"verified")
        with patch.object(host,"launchd",return_value="not_loaded"):
            self.assertEqual(host.connection_status()[0]["remote"],"service_not_running")

    def test_homebrew_tunnel_is_found_under_its_new_and_old_launchd_name(self):
        """Homebrew renamed its services. ADM missed the running tunnel, so an update left it on the old bridge."""
        self.homebrew.stop()
        for running in ("sh.brew.tunnel-client", "homebrew.mxcl.tunnel-client", None):
            with patch.object(permissions.sys, "platform", "darwin"), \
                    patch.object(host, "launchd", side_effect=lambda label: "running" if label == running else "not_loaded"):
                self.assertEqual(permissions.service_running(), running is not None, running)

    def test_idle_last_call_is_not_current_reachability(self):
        with store.database() as db:
            store.put_setting(db,"self_update_health",{"finished":time.time()-500})
            store.put_setting(db,"mcp_seen:test",{"at":time.time()-400,"protocol":permissions.PROTOCOL,"version":"0.5.18"})
        self.assertEqual(host.connection_status()[0]["remote"],"last_verified_idle")
