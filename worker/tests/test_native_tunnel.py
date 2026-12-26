"""The Mac check for the tunnel, without ChatGPT: a real ADM connection through a program named like the tunnel."""
import importlib.util
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import adm_full as full
import adm_store as store

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts/native-full-terminal.py"
spec = importlib.util.spec_from_file_location("native_full_terminal", SCRIPT)
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


@unittest.skipUnless(importlib.util.find_spec("mcp"), "MCP package is not installed")
class TunnelTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = pathlib.Path(folder.name).resolve()
        (self.base / "home").mkdir()  # The tool server makes a work folder for a chat there.
        for target, name, value in ((native, "HOME", self.base / "home"), (store, "ROOT", self.base / "state"), (full, "ROOT", self.base / "state"), (native, "results", []),
                                    (full.sandbox, "require", lambda kind: None)):
            handle = patch.object(target, name, value)
            handle.start()
            self.addCleanup(handle.stop)

    def test_through_the_tunnel_chatgpt_uses_the_terminal_the_owner_opened(self):
        names, answers, left = native.through_tunnel(self.base)
        self.assertEqual(names, ["tunnel"])
        self.assertIn("unavailable", answers["host_shell"])  # A tab it did not open.
        self.assertEqual(left, ["job.txt", "keep.txt", "ran.txt"])

    def test_the_same_connection_from_an_unknown_program_waits_for_the_owner(self):
        """Shows that the check above can fail: only the answer to "who is it" is different here."""
        server = self.base / "server.py"
        worker = SCRIPT.parents[1] / "worker"
        server.write_text(f"import runpy, sys\nsys.path.insert(0, {str(worker)!r})\nimport adm_caller\nadm_caller.identify = lambda pid=None: 'unknown'\n"
                          f"sys.argv[0] = {str(worker / 'mcp_server.py')!r}\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
        _, answers, left = native.through_tunnel(self.base, server)
        self.assertIn("Waiting for the owner", answers["host_run"])
        self.assertEqual(left, ["keep.txt"])

    def test_a_running_tunnel_must_not_carry_anthropics_signature(self):
        import adm_caller
        table = {9: (1, "/opt/homebrew/bin/tunnel-client run --profile x"), 10: (1, "/bin/zsh -c echo tunnel-client")}
        with patch.object(adm_caller, "processes", return_value=table), patch.object(native, "through_tunnel", return_value=(["tunnel"], {"host_run": "ran"}, ["job.txt", "keep.txt", "ran.txt"])):
            for status, expected in ((-67050, True), (0, False)):
                native.results.clear()
                with patch.object(adm_caller, "signed", return_value=status):
                    native.tunnel(self.base)
                self.assertEqual(all(row["passed"] for row in native.results), expected, native.results)
            native.results.clear()
            table.clear()
            native.tunnel(self.base)
            self.assertFalse(all(row["passed"] for row in native.results))


if __name__ == "__main__":
    unittest.main()
