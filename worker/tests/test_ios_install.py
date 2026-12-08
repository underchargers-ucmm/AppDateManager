import pathlib
import tempfile
import unittest

import adm_ios


class IosConfigurationTests(unittest.TestCase):
    def project(self):
        return {"adapter": "expo", "env": {
            "IOS_BUNDLE_IDENTIFIER": "com.example.qa",
            "IOS_DEVELOPMENT_TEAM": "ABCD123456",
            "IOS_DEVICE_UDID": "00008140-001115841A13801C",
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


if __name__ == "__main__":
    unittest.main()
