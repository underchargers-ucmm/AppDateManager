import unittest
from unittest.mock import patch

import adm_standalone_qa as qa


class StandaloneQATests(unittest.TestCase):
    def test_exact_target_and_no_shell_syntax(self):
        qa.target("usb123", "com.example.trif")
        for serial, package in [("-s", "com.example.trif"), ("usb123", "com.example;bad"), ("usb123", "single")]:
            with self.assertRaises(ValueError):
                qa.target(serial, package)

    def test_only_typed_actions(self):
        for action, fields in [("install", {}), ("tap", {"x": 1, "y": 2}),
                               ("text", {"text": "x; command"}), ("screenshot", {"serial": "other"}),
                               ("swipe", {"x": 1, "y": 2, "x2": 3, "y2": 4, "duration_ms": 5000,
                                          "screen_sha256": "a" * 64})]:
            with self.assertRaises(ValueError):
                qa.validate(action, fields)
        qa.validate("tap", {"x": 5, "y": 10, "screen_sha256": "a" * 64})

    def test_foreground_rejects_other_apps_and_ambiguous_state(self):
        for state in [b"topResumedActivity com.other.app/.Main", b"",
                      b"topResumedActivity com.example.trif/.Main\nmResumedActivity com.other.app/.Main"]:
            with patch.object(qa, "adb", return_value=state), self.assertRaises(ValueError):
                qa.foreground({}, ["-s", "usb123"], "com.example.trif")
        with patch.object(qa, "adb", side_effect=[b"topResumedActivity com.example.trif/.Main",
                                                 b"mCurrentFocus=Window{a u0 com.example.trif/.Main}"]):
            qa.foreground({}, ["-s", "usb123"], "com.example.trif")
        with patch.object(qa, "adb", side_effect=[b"topResumedActivity com.example.trif/.Main",
                                                 b"mCurrentFocus=Window{a u0 com.other.app/.Main}"]), self.assertRaises(ValueError):
            qa.foreground({}, ["-s", "usb123"], "com.example.trif")

    def test_approval_requires_local_confirmation_before_adb(self):
        with patch.object(qa, "adb") as adb, self.assertRaises(ValueError):
            qa.approve("project", "usb123", "com.example.trif", 10, False, {})
        adb.assert_not_called()


if __name__ == "__main__":
    unittest.main()
