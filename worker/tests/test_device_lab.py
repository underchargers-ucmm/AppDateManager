import pathlib
import sys
import unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from adm_device_lab import parse_devices, validate_pair, verification_rows

class DeviceLabTests(unittest.TestCase):
    def test_profiles(self):
        pair = {"client": {"avd": "Client", "serial": "emulator-5554"}, "tasker": {"avd": "Tasker", "serial": "emulator-5556"}}
        self.assertEqual(validate_pair(pair), pair)
        pair["tasker"]["serial"] = pair["client"]["serial"]
        with self.assertRaises(ValueError):
            validate_pair(pair)
    def test_no_credentials(self):
        with self.assertRaises(ValueError):
            validate_pair({"client": {"avd": "a", "serial": "emulator-5554", "password": "x"}, "tasker": {"avd": "b", "serial": "emulator-5556"}})
    def test_inventory(self):
        self.assertEqual(parse_devices("List of devices attached\nemulator-5554\tdevice\n")[0]["serial"], "emulator-5554")
    def test_verification_requires_current_receipt_and_pins(self):
        config = {"package":"com.example.app", "sha1":"a"*40, "sha256":"b"*64, "version_floor":3}
        receipt = {"sha":"old","metadata":{**config,"version_code":4}}
        rows = verification_rows(config,"new",True,receipt,{"java":False})
        self.assertEqual([row["status"] for row in rows], ["passed","external","configured","configured","pending","blocked"])
        receipt["sha"] = "new"
        rows = verification_rows(config,"new",True,receipt,{"java":True})
        self.assertEqual([row["status"] for row in rows], ["passed","external","passed","passed","passed","passed"])
