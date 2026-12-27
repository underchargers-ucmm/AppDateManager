"""An update of ADM must not end the connection of a client that is already talking to it."""
import json
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import mcp  # noqa: F401
except ImportError:
    mcp = None

WORKER = Path(__file__).resolve().parents[1]


@unittest.skipUnless(mcp, "MCP package is not installed")
class ReconnectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.contents = Path(folder.name).resolve() / "ADM.app/Contents"
        self.worker = self.contents / "Resources/worker"
        shutil.copytree(WORKER, self.worker, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        self.version("1.0.0")
        self.data = Path(folder.name).resolve() / "data"
        self.data.mkdir(mode=0o700)
        self.server = subprocess.Popen([sys.executable, str(self.worker / "mcp_server.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       env={"ADM_DATA_DIR": str(self.data), "PATH": "/usr/bin:/bin", "HOME": folder.name, "PYTHONDONTWRITEBYTECODE": "1"})
        self.addCleanup(lambda: (self.server.stdin.close(), self.server.wait(20), self.server.stdout.close()))
        self.send(id=0, method="initialize", params={"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ñ client", "version": "1"}})
        self.assertTrue(self.read()["result"]["capabilities"]["tools"]["listChanged"])
        self.send(method="notifications/initialized")

    def version(self, value):
        with (self.contents / "Info.plist").open("wb") as stream:
            plistlib.dump({"CFBundleShortVersionString": value}, stream)

    def send(self, **message):
        self.server.stdin.write(json.dumps({"jsonrpc": "2.0", **message}).encode() + b"\n")
        self.server.stdin.flush()

    def read(self):
        return json.loads(self.server.stdout.readline())

    def ask(self, ident, name="get_adm_capabilities"):
        self.send(id=ident, method="tools/call", params={"name": name, "arguments": {}})

    def seen(self, reply):
        content = json.loads(reply["result"]["content"][0]["text"])
        return reply["id"], content["bundle_version"], content["restart_required"]

    def test_the_same_connection_goes_on_with_the_new_version(self):
        self.ask(1)
        self.assertEqual(self.seen(self.read()), (1, "1.0.0", False))
        self.version("1.0.1")
        for ident in (2, 3, 4):  # Sent together: what already waits in the pipe is not lost, and every call is answered once.
            self.ask(ident)
        replies = [self.read() for _ in range(4)]
        self.assertEqual([row.get("method") for row in replies if "id" not in row], ["notifications/tools/list_changed"])
        self.assertEqual(sorted(self.seen(row) for row in replies if "id" in row), [(2, "1.0.1", False), (3, "1.0.1", False), (4, "1.0.1", False)])
        self.assertIsNone(self.server.poll())  # The same process, so its parent is still the client.
        self.version("1.0.2")
        self.ask(5)
        self.assertEqual([self.read().get("method"), self.seen(self.read())], ["notifications/tools/list_changed", (5, "1.0.2", False)])

    def test_a_version_that_cannot_take_over_does_not_end_the_connection(self):
        (self.worker / "adm_reconnect.py").unlink()  # Back to an ADM from before this.
        self.version("0.9.0")
        self.ask(1)
        self.assertEqual(self.seen(self.read()), (1, "1.0.0", True))
        (self.contents / "Info.plist").unlink()  # In the middle of being replaced.
        self.ask(2)
        self.assertEqual(self.read()["id"], 2)


@unittest.skipUnless(mcp, "MCP package is not installed")
class PipeTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_running_call_is_never_cut_off(self):
        import os
        import adm_reconnect
        source, feed = os.pipe()
        shown, target = os.pipe()
        for number in (source, feed, shown, target):
            self.addCleanup(os.close, number)
        pipe, moved = adm_reconnect.Pipe(lambda: True, source, target), []
        pipe.hand_over = moved.append
        for message in ({"id": 0, "method": "initialize"}, {"method": "notifications/initialized"}, {"id": 1, "method": "a"}, {"id": 2, "method": "b"}, {"id": 3, "method": "c"}):
            os.write(feed, json.dumps(message).encode() + b"\n")
        await anext(pipe)
        await pipe.write('{"id":0,"result":{}}\n')
        await anext(pipe)
        await anext(pipe)
        self.assertEqual(len(moved), 1)
        await anext(pipe)  # 1 is still running.
        self.assertEqual(len(moved), 1)
        await pipe.write('{"id":1,"result":{}}\n')
        await pipe.write('{"id":2,"error":{}}\n')
        await anext(pipe)
        self.assertEqual(json.loads(moved[1])["id"], 3)
        await pipe.write('{"id":3,"result":{}}\n')
        for message in ({"id": 8, "method": "initialize"}, {"method": "notifications/initialized"}, {"id": 9, "method": "d"}):  # A tunnel's next session.
            os.write(feed, json.dumps(message).encode() + b"\n")
        await anext(pipe)
        await pipe.write('{"id":8,"result":{}}\n')
        await anext(pipe)
        await anext(pipe)
        self.assertEqual((json.loads(moved[2])["id"], json.loads(pipe.greeting[0])["id"], len(pipe.greeting)), (9, 8, 2))


if __name__ == "__main__":
    unittest.main()
