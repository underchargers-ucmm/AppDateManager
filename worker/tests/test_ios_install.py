import pathlib
import tempfile
import unittest
from unittest.mock import patch, Mock
import json

import adm_ios


class IosConfigurationTests(unittest.TestCase):
    def project(self):
        return {"adapter": "expo", "env": {
            "IOS_BUNDLE_IDENTIFIER": "com.example.qa",
            "IOS_DEVELOPMENT_TEAM": "ABCD123456",
            "IOS_DEVICE_UDID": "12345678-1234567890ABCDEF",
            "IOS_SCHEME": "Example",
        }}

    def test_configuration(self):
        cfg = adm_ios.configuration(self.project())
        self.assertEqual(cfg["bundle"], "com.example.qa")
        self.assertFalse(cfg["provision"])

    def test_android_rejected(self):
        p = self.project()
        p["adapter"] = "android"
        with self.assertRaises(ValueError):
            adm_ios.configuration(p)

    def test_missing_device(self):
        p = self.project()
        del p["env"]["IOS_DEVICE_UDID"]
        with self.assertRaises(adm_ios.Blocked):
            adm_ios.configuration(p)

    def test_invalid_provisioning_flag(self):
        p = self.project()
        p["env"]["IOS_ALLOW_PROVISIONING_UPDATES"] = "yes"
        with self.assertRaises(ValueError):
            adm_ios.configuration(p)

    def test_workspace_precedence(self):
        with tempfile.TemporaryDirectory() as d:
            native = pathlib.Path(d)
            (native / "Example.xcodeproj").mkdir()
            (native / "Example.xcworkspace").mkdir()
            self.assertEqual(adm_ios.native_target(native)[0], "-workspace")
            (native / "Other.xcworkspace").mkdir()
            with self.assertRaises(adm_ios.Blocked):
                adm_ios.native_target(native)

    def test_install_requires_explicit_approval(self):
        with self.assertRaisesRegex(ValueError, "Approve"):
            adm_ios.install_request(None, self.project(), {"artifact": 1, "device": "12345678-1234567890ABCDEF"})

    def test_install_rejects_unassigned_device(self):
        with self.assertRaisesRegex(ValueError, "Approve"):
            adm_ios.install_request(None, self.project(), {"approved": True, "artifact": 1, "device": "12345678-1234567890ABCDE0"})

    @patch("adm_artifacts.checked_path")
    @patch("adm_artifacts.select")
    def test_install_binds_exact_artifact(self, select, checked):
        p = self.project()
        p["id"] = "test-project"
        cfg = adm_ios.configuration(p)
        row = {"kind": "ios-app", "state": "success", "id": 3, "sha": "a"*40,
               "sha256": "b"*64, "metadata": json.dumps({"bundle_identifier": cfg["bundle"],
               "team": cfg["team"], "device": cfg["device"]})}
        select.return_value = row
        data = {"artifact": 3, "device": cfg["device"], "approved": True}
        receipt = adm_ios.install_request(Mock(), p, data)
        self.assertEqual(receipt["artifact_sha256"], "b"*64)
        checked.assert_called_once_with(row)
        row["kind"] = "apk"
        with self.assertRaisesRegex(ValueError, "verified iOS"):
            adm_ios.install_request(Mock(), p, data)

    @patch("adm_artifacts.select")
    def test_install_rejects_mismatched_signing_team(self, select):
        p = self.project()
        p["id"] = "test-project"
        cfg = adm_ios.configuration(p)
        select.return_value = {"kind": "ios-app", "state": "success",
                               "metadata": json.dumps({"bundle_identifier": cfg["bundle"],
                               "team": "OTHER12345", "device": cfg["device"]})}
        with self.assertRaisesRegex(ValueError, "locally assigned"):
            adm_ios.install_request(None, p, {"artifact": 1, "device": cfg["device"], "approved": True})


if __name__ == "__main__":
    unittest.main()
