"""The link between ADM and its Chrome extension, with a stand-in for Chrome on the host's two pipes."""
import base64
import hashlib
import json
import os
import pathlib
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import adm_chrome as chrome

HERE = pathlib.Path(chrome.__file__).resolve()


class ChromeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="adm-c")
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        handle = patch.object(chrome, "ROOT", self.root)
        handle.start()
        self.addCleanup(handle.stop)

    def browser(self, reply):
        """One Chrome profile. reply(message) gives the extension's code, or None for silence."""
        process = subprocess.Popen([sys.executable, str(HERE), "host"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   env={**os.environ, "ADM_DATA_DIR": str(self.root)})
        self.seen = []

        def extension():
            while message := chrome.read(process.stdout):
                self.seen.append(message)
                if code := reply(message):
                    data = json.dumps({"id": message["id"], "result": code}).encode()
                    process.stdin.write(struct.pack("=I", len(data)) + data)
                    process.stdin.flush()

        threading.Thread(target=extension, daemon=True).start()

        def stop():
            process.stdin.close()
            process.wait(5)
            process.stdout.close()

        self.addCleanup(stop)
        path = self.root / f"chrome-{process.pid}.sock"
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with socket.socket(socket.AF_UNIX) as probe:
                if path.exists() and probe.connect_ex(str(path)) == 0:
                    return path
            time.sleep(.02)
        self.fail("The host did not start.")

    def test_a_message_reaches_the_extension_and_only_a_known_code_returns(self):
        path = self.browser(lambda message: {"a": "CLICKED", "b": "page text"}[message["prompt"]])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(chrome.send("https://chatgpt.com/c/1", "a"), "CLICKED")
        self.assertEqual((self.seen[0]["url"], self.seen[0]["find"]), ("https://chatgpt.com/c/1", chrome.FIND))
        self.assertEqual(chrome.send("https://chatgpt.com/c/1", "b"), "UNCERTAIN")

    def test_the_profile_with_the_conversation_gets_it(self):
        self.browser(lambda message: "NO_TAB")
        self.assertEqual(chrome.send("u", "a"), "NO_TAB")
        self.browser(lambda message: "CLICKED")
        self.assertEqual(chrome.send("u", "a"), "CLICKED")

    def test_silence_is_uncertain_and_no_chrome_is_none(self):
        self.assertIsNone(chrome.send("u", "a"))
        with socket.socket(socket.AF_UNIX) as gone:
            gone.bind(str(self.root / "chrome-1.sock"))
        self.assertIsNone(chrome.send("u", "a"))
        self.assertFalse((self.root / "chrome-1.sock").exists())
        self.browser(lambda message: None)
        with patch.object(chrome, "WAIT", 1):
            self.assertEqual(chrome.send("u", "a"), "UNCERTAIN")

    def test_chrome_is_told_only_about_our_extension(self):
        chrome.install(self.root / "Chrome")
        saved = json.loads((self.root / "Chrome/NativeMessagingHosts" / (chrome.NAME + ".json")).read_text())
        self.assertEqual(saved["allowed_origins"], [f"chrome-extension://{chrome.EXTENSION}/"])
        self.assertEqual(pathlib.Path(saved["path"]).stat().st_mode & 0o777, 0o700)
        manifest = json.loads((HERE.parents[1] / "chrome-extension/manifest.json").read_text())
        ident = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
        self.assertEqual("".join(chr(ord("a") + int(digit, 16)) for digit in ident), chrome.EXTENSION)
        self.assertEqual(manifest["host_permissions"], ["https://chatgpt.com/*"])


if __name__ == "__main__":
    unittest.main()
