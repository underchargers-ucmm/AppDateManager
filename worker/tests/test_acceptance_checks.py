"""The native acceptance helpers, with stand-ins for the Android tools. Only a run on the Mac proves a real build."""
import json
import os
import pathlib
import plistlib
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = pathlib.Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import acceptance_checks as checks

MANIFEST = ('<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.admacceptance" '
            'android:versionCode="1" android:versionName="1.0"><application/></manifest>')


def program(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def has_jdk():
    # macOS ships placeholder programs that exist but only ask for a JDK.
    return all(shutil.which(name) and subprocess.run([name, "-help"], capture_output=True).returncode == 0 for name in ("keytool", "javac"))


@unittest.skipUnless(has_jdk(), "needs a JDK")
class AndroidBuildTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = pathlib.Path(folder.name).resolve()
        self.sdk = self.base / "sdk"
        for version in ("android-35", "android-36", "android-99"):
            (self.sdk / "platforms" / version).mkdir(parents=True)
            (self.sdk / "platforms" / version / "android.jar").touch()
        self.gradle = self.base / "home/.gradle/wrapper/dists/gradle-8.14.3-bin/x/gradle-8.14.3/bin/gradle"
        program(self.gradle, 'mkdir -p app/build/outputs/apk/release\necho apk > app/build/outputs/apk/release/app-release.apk\n')
        program(self.sdk / "cmdline-tools/latest/bin/apkanalyzer", f"cat <<'X'\n{MANIFEST}\nX\n")
        self.work = self.base / "run"
        self.work.mkdir()

    def build(self, signer):
        program(self.sdk / "build-tools/36.0.0/apksigner", signer)
        env = {**os.environ, "ANDROID_HOME": str(self.sdk), "ADM_DATA_DIR": str(self.work / "state"), "ADM_NATIVE_TERMINAL": "off"}
        with patch.object(checks, "gradles", lambda: [((8, 14, 3), self.gradle)]), \
                patch.object(checks, "WORKER", pathlib.Path(__file__).with_name("alone.py")):  # Other builds on this Mac.
            return checks.android_build(self.work, env)

    def test_the_build_goes_through_the_real_queue_and_keeps_a_verified_artifact(self):
        signer = f"""keytool -list -v -keystore '{self.work}/throwaway.p12' -storepass acceptance | awk '
/SHA1:/ {{gsub(":","",$2); a=tolower($2)}} /SHA256:/ {{gsub(":","",$2); b=tolower($2)}}
END {{print "Signer #1 certificate SHA-256 digest: " b; print "Signer #1 certificate SHA-1 digest: " a}}'\n"""
        self.assertIn("Gradle 8.14.3, Android 36", self.build(signer))
        with sqlite3.connect(self.work / "state/jobs.sqlite") as db:
            self.assertEqual(db.execute("SELECT kind FROM artifacts").fetchall(), [("apk",)])

    def test_a_wrong_signature_fails_and_says_why(self):
        with self.assertRaisesRegex(ValueError, "signing certificate"):
            self.build('echo "Signer #1 certificate SHA-256 digest: aa"; echo "Signer #1 certificate SHA-1 digest: bb"\n')


class InstalledHealthTests(unittest.TestCase):
    def test_it_reports_causes_and_changes_nothing(self):
        import adm_host as host
        with tempfile.TemporaryDirectory() as folder:
            live = pathlib.Path(folder).resolve() / "live"
            enrolled = live.parent / "home"
            live.mkdir(), enrolled.mkdir()
            info = enrolled.stat()
            row = {"path": str(enrolled), "label": "home", "mode": "read", "dev": info.st_dev + 2, "ino": info.st_ino, "created": 9e9}
            db = sqlite3.connect(live / "jobs.sqlite")
            db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
            db.execute("INSERT INTO settings VALUES('host_file_roots:p',?)", (json.dumps({"r": row}),))
            db.commit(), db.close()
            with patch.object(host, "ROOT", live):
                host.audit("p", "command", command="secret words")
            agent = live.parent / "agent.plist"
            agent.write_bytes(plistlib.dumps({"RunAtLoad": True, "KeepAlive": True, "ProgramArguments": ["/usr/bin/true"]}))
            before = {path.name: path.read_bytes() for path in live.iterdir()}
            report = checks.installed_health(live, agent, host)
            self.assertEqual({path.name: path.read_bytes() for path in live.iterdir()}, before)
            for entry in report["folders"]:
                entry.pop("restarted_since_enrollment", None)  # Only macOS reports it.
            self.assertEqual(report["folders"], [{"path": str(enrolled), "device_number_changed": True, "folder_id_changed": False,
                                                  "created_after_enrollment": None if not hasattr(info, "st_birthtime") else False}])
            self.assertEqual(report["audit"]["host-audit.jsonl"]["status"], "intact")
            self.assertEqual((report["login_agent"]["file"], report["login_agent"]["starts_at_login"]), (True, True))
            self.assertNotIn("secret words", json.dumps(report))
