import pathlib
import tempfile
import unittest
from unittest.mock import patch

import adm_logs as logs


class LogTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=pathlib.Path(tmp.name)
        self.paths={name:self.root/name for name in ("worker","tunnel_stderr","audit_0")}
        m=patch.object(logs,"sources",return_value=self.paths)
        m.start()
        self.addCleanup(m.stop)

    def test_catalog_page_search_redaction_and_rotation(self):
        path=self.paths["worker"]
        path.write_text("PASSWORD=example-secret\n"+"normal log line\n"*300+"last line\n")
        first=logs.page("worker",0,limit=1024)
        self.assertNotIn("example-secret",first["output"])
        self.assertFalse(first["eof"])
        count=first["output"].count("normal log line")
        page=first
        while not page["eof"]:
            page=logs.page("worker",page["next_offset"],page["generation"],limit=1024)
            count+=page["output"].count("normal log line")
        self.assertEqual(count,300)
        self.assertIn("last line",page["output"])
        self.assertEqual(logs.page("worker",query="last line")["output"],"last line")
        path.rename(self.root/"old")
        path.write_text("new\n")
        self.assertTrue(logs.page("worker",first["next_offset"],first["generation"])["reset_required"])

    def test_tunnel_and_audit_omit_payload(self):
        self.paths["tunnel_stderr"].write_text('{"level":"error","message":"lookup api.openai.com: no such host","secret":"never disclose"}\n')
        value=logs.page("tunnel_stderr",0)["output"]
        self.assertIn("dns_resolution_failure",value)
        self.assertNotIn("never disclose",value)
        self.paths["audit_0"].write_text('{"at":1,"operation":"host_run","command":"private stuff"}\n')
        self.assertNotIn("private stuff",logs.page("audit_0",0)["output"])

    def test_incomplete_lines_oversized_and_invalid_paths(self):
        path=self.paths["worker"]
        path.write_text("ok\nunfinished")
        page=logs.page("worker",0)
        self.assertEqual(page["output"],"ok")
        self.assertEqual(page["next_offset"],3)
        with path.open("a") as out: out.write("\n")
        self.assertEqual(logs.page("worker",3)["output"],"unfinished")
        with self.assertRaises(ValueError): logs.page("worker",1)
        with self.assertRaises(ValueError): logs.page("../private")
        path.unlink()
        path.symlink_to(self.root/"other")
        with self.assertRaises(ValueError): logs.page("worker",0)
        path.unlink()
        path.write_text("x"*70000+"\n")
        self.assertIn("blocked",logs.page("worker",0))

