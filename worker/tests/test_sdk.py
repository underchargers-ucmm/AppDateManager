import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import adm_sdk as sdk
import adm_store as store
import adm_worker as worker


class AndroidSdkTests(unittest.TestCase):
    def test_catalog_and_install_use_dedicated_sdk_and_verify_files(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(store, "ROOT", pathlib.Path(temp)), \
                mock.patch.object(worker, "ROOT", pathlib.Path(temp)), mock.patch.object(worker, "ensure_worker"), \
                mock.patch("adm_avd.platform.machine", return_value="x86_64"), \
                mock.patch("adm_sdk.shutil.disk_usage", return_value=mock.Mock(free=20 * 1024**3)):
            root = pathlib.Path(temp).resolve() / "sdk"
            manager = root / "cmdline-tools" / "latest" / "bin" / "sdkmanager"
            manager.parent.mkdir(parents=True)
            image = "system-images;android-36;google_apis;x86_64"
            marker = root / image.replace(";", "/")
            manager.write_text(f"""#!{sys.executable}
import os, pathlib, sys
assert os.environ["ANDROID_HOME"] == {str(root)!r}
assert "EXPO_TOKEN" not in os.environ
assert "--channel=0" in sys.argv
if "--list" in sys.argv:
    print("Available Packages:")
    for package in ("platform-tools", "platforms;android-35", "system-images;android-36;google_apis;arm64-v8a", {image!r}):
        print(package + " | 1 | Package")
else:
    assert sys.argv[-1] == {image!r}
    folder = pathlib.Path({str(marker)!r})
    folder.mkdir(parents=True)
    (folder / "source.properties").write_text("Pkg.Revision=1")
    (folder / "system.img").touch()
""")
            manager.chmod(0o700)
            with store.database() as db:
                project = store.save_project(db, {"name": "Android fixture", "repo": temp, "adapter": "android",
                    "android": {"sdk_platform": 36}, "env": {"ANDROID_HOME": str(root), "ANDROID_SDK_ROOT": str(root)}})["id"]
            with mock.patch.dict(os.environ, {"EXPO_TOKEN": "fixture-token"}):
                refresh = worker.call("queue", {"project": project, "kind": "refresh_android_sdk"})
                worker.run_worker(once=True)
                self.assertEqual(worker.call("job_status", {"id": refresh})["state"], "success")
                info = worker.call("android_sdk", {"project": project})
                self.assertEqual(info["available"], ["platform-tools", image])
                job = {"project": project, "kind": "install_android_sdk", "packages": [image],
                       "expected_revision": info["revision"]}
                with self.assertRaisesRegex(ValueError, "Approve"):
                    worker.call("queue", job)
                with self.assertRaisesRegex(ValueError, "offered"):
                    worker.call("queue", {**job, "packages": ["../../outside"], "approved": True})
                queued = worker.call("queue", {**job, "approved": True})
                worker.run_worker(once=True)
                self.assertEqual(worker.call("job_status", {"id": queued})["state"], "success")
                self.assertEqual(worker.call("android_sdk", {"project": project})["installed"], [image])

    def test_mismatched_android_roots_cannot_install(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            self.assertIsNone(sdk.sdk_root({"ANDROID_HOME": first, "ANDROID_SDK_ROOT": second}))
