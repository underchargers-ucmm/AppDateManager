import unittest
from unittest.mock import patch

import adm_standalone_appium as a
import adm_standalone_qa as qa


class AppiumBridgeTests(unittest.TestCase):
    def test_exact_target(self):
        caps = dict(udid="usb123", appPackage="trif.app", automationName="UiAutomator2",
                    platformName="Android", noReset=True)
        with patch.object(a, "get", side_effect=[{"capabilities": caps}, "trif.app"]):
            a.verify("session", "usb123", "trif.app")
        for changes in ({"udid": "other"}, {"appPackage": "other.app"},
                        {"fullReset": True}, {"appium:udid": "other"}, {"noReset": False}):
            with patch.object(a, "get", return_value={"capabilities": {**caps, **changes}}), self.assertRaises(ValueError):
                a.verify("session", "usb123", "trif.app")
        with patch.object(a, "get", side_effect=[{"capabilities": caps}, "other.app"]), self.assertRaises(ValueError):
            a.verify("session", "usb123", "trif.app")

    def test_invalid_capability_envelope(self):
        for value in (None, {}, {"capabilities": None}, {"capabilities": []},
                      {"udid": "usb123", "appPackage": "trif.app"}):
            with patch.object(a, "get", return_value=value), self.assertRaises(ValueError):
                a.verify("session", "usb123", "trif.app")

    def test_scoped_hierarchy_and_tap(self):
        xml = """<hierarchy><node package="trif.app" class="Button" text="Search"
                  bounds="[0,0][100,100]" clickable="true" enabled="true"/>
                  <node package="other.app" text="private" bounds="[0,0][100,100]"/>
                  <node package="trif.app" class="android.widget.EditText" text="secret"
                  content-desc="secret" bounds="[0,100][100,200]"/></hierarchy>"""
        result = a.parse_nodes(xml, "trif.app")
        self.assertEqual(len(result["nodes"]), 2)
        self.assertEqual(result["nodes"][1]["text"], "")
        self.assertEqual(result["nodes"][1]["description"], "")
        self.assertEqual(a.tap_point(result, 0, result["hierarchy_sha256"]), (50, 50))
        with self.assertRaises(ValueError):
            a.tap_point(result, 0, "a" * 64)
        with self.assertRaises(ValueError):
            a.tap_point(result, 1, result["hierarchy_sha256"])

    def test_reject_dtd_and_untyped_actions(self):
        with self.assertRaises(ValueError):
            a.parse_nodes("<!DOCTYPE x><x/>", "trif.app")
        with self.assertRaises(ValueError):
            a.get("../status", "source")
        with self.assertRaises(ValueError):
            a.get("session", "execute")
        qa.validate("appium_hierarchy", {})
        qa.validate("appium_tap", dict(index=0, hierarchy_sha256="a"*64, screen_sha256="b"*64))
        with self.assertRaises(ValueError):
            qa.validate("appium_hierarchy", {"session_id": "other"})

    def test_local_approval_required(self):
        with patch.object(qa, "adb") as adb, self.assertRaises(ValueError):
            qa.approve("project", "usb123", "trif.app", 10, False, {}, "session")
        adb.assert_not_called()
