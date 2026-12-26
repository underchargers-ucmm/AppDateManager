"""The owner runs this script by hand, so every line of it runs here first, with stand-ins for the Mac's own tools."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import plistlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts/before-install.py"
ADB = """#!/bin/sh
on="$(dirname "$0")/on"
case "$*" in
  devices) echo "List of devices attached"; [ -f "$on" ] && printf 'emulator-%s\\tdevice\\n' "$(cat "$on")";;
  *getprop*) [ -f "$on" ] && echo 1;;
  *"avd name"*) printf 'Pixel_QA\\r\\nOK\\r\\n';;
  *"emu kill"*) rm -f "$on";;
esac
exit 0
"""
EMULATOR = """#!/bin/sh
on="$(dirname "$0")/../platform-tools/on"
echo "$4" > "$on"
%s
while [ -f "$on" ]; do sleep 0.1; done
"""


class BeforeInstall(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = pathlib.Path(folder.name)
        spec = importlib.util.spec_from_file_location("before_install", SCRIPT)
        self.script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.script)
        self.avd = self.home / "avd/Pixel_QA.avd"
        self.avd.mkdir(parents=True)
        (self.home / "avd/Pixel_QA.ini").write_text("path=x")
        (self.avd / "userdata-qemu.img").write_text("signed in")
        app = self.home / "App.app"
        (app / "Contents").mkdir(parents=True)
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": "0.5.22"}))
        data = self.home / "data"
        data.mkdir()
        (data / "host-audit.jsonl").write_text("{}\n")
        with contextlib.closing(sqlite3.connect(data / "jobs.sqlite")) as db:
            for table in ("projects(id,config)", "settings(key,value)", "credentials(a)", "key_entries(a)", "key_assignments(a)"):
                db.execute("CREATE TABLE " + table)
            db.execute("INSERT INTO projects VALUES('p','{}')")
            db.execute("INSERT INTO settings VALUES('devices:p','[]')")
            db.commit()
        for name, value in {"HOME": self.home, "DATA": data, "APP": app, "SDK": self.home / "sdk", "AVD": self.home / "avd", "ROOT": self.home / "checkout", "PYTHON": pathlib.Path(sys.prefix)}.items():
            setattr(self.script, name, value)
        (self.home / "checkout").mkdir()
        self.emulator()
        real = self.script.run
        copy = lambda *a: subprocess.run(["cp", "-R", str(a[-2]), str(a[-1])], capture_output=True, text=True)
        nothing = subprocess.CompletedProcess([], 0, "", "")
        self.script.run = lambda *a, **k: copy(*a) if str(a[0]) in ("/usr/bin/ditto", "/bin/cp") else nothing if str(a[0]).startswith("/usr/") else real(*a, **k)
        self.script.tests = lambda: (True, "Ran 1 test OK", [])

    def emulator(self, extra=""):
        for path, text in (("platform-tools/adb", ADB), ("emulator/emulator", EMULATOR % extra)):
            path = self.home / "sdk" / path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            path.chmod(0o755)

    def go(self, *argv):
        self.script.results.clear()
        mask = os.umask(0)
        self.addCleanup(os.umask, mask)
        with mock.patch.object(sys, "platform", "darwin"), mock.patch.object(sys, "argv", ["x", *argv]), contextlib.redirect_stdout(io.StringIO()):
            code = self.script.main()
        return code, json.loads((self.home / f"checkout/validation/{'after' if argv else 'before'}-install.json").read_text())["checks"]

    def test_backs_up_tests_beside_a_real_emulator_and_leaves_it_as_it_was(self):
        code, checks = self.go()
        self.assertEqual((code, [c["passed"] for c in checks]), (0, [True] * 6), checks)
        self.assertFalse((self.home / "sdk/platform-tools/on").exists(), "the emulator is off again")
        self.assertEqual([p.name for p in (self.home / "avd").iterdir() if "safety" in p.name], [])
        self.assertEqual((self.avd / "userdata-qemu.img").read_text(), "signed in")

    def test_refuses_another_python_before_doing_anything(self):
        self.script.PYTHON = self.home / ".adm-mcp"
        with self.assertRaisesRegex(SystemExit, "Use ADM's own Python: ~/.adm-mcp/bin/python"):
            self.go()
        self.assertEqual(list(self.home.glob("ADM-backup-*")), [])

    def test_compares_with_the_backup_after_the_update(self):
        self.go()
        self.assertEqual(self.go("compare")[0], 0)
        with contextlib.closing(sqlite3.connect(self.home / "data/jobs.sqlite")) as db:
            db.execute("DELETE FROM projects")
            db.commit()
        code, checks = self.go("compare")
        self.assertEqual((code, [c["check"] for c in checks if not c["passed"]]), (1, ["projects are the same as before the update"]))

    def test_an_emulator_that_is_already_on_stays_on(self):
        on = self.home / "sdk/platform-tools/on"
        on.write_text("5554")
        code, checks = self.go()
        self.assertEqual((code, len(checks), on.exists()), (0, 5, True), checks)

    def test_changed_data_keeps_the_safety_copy(self):
        self.emulator(f"echo changed > '{self.avd}/userdata-qemu.img'")
        code, checks = self.go()
        self.assertEqual((code, checks[-1]["passed"]), (1, False))
        self.assertEqual((pathlib.Path(checks[-1]["untouched_copy"]) / "userdata-qemu.img").read_text(), "signed in")

    def test_a_safety_copy_left_by_an_interrupted_run_goes_only_when_it_is_identical(self):
        left = self.home / "avd/.adm-safety-Pixel_QA"
        left.mkdir()
        (left / "userdata-qemu.img").write_text("signed in")
        self.assertEqual(self.go()[0], 0)
        next(self.home.glob("ADM-backup-*")).rename(self.home / "first")  # Two runs within one second share a name.
        left.mkdir()
        (left / "userdata-qemu.img").write_text("something else")
        self.assertEqual(self.go()[0], 1)
        self.assertTrue(left.exists())


if __name__ == "__main__":
    unittest.main()
