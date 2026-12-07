import pathlib
import tempfile
import unittest
from unittest.mock import patch

import adm_android


class QAToolInventoryTests(unittest.TestCase):
    def test_known_apps_and_cli_presence_are_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            postman = root / "Postman.app" / "Contents"
            postman.mkdir(parents=True)
            (postman / "Info.plist").write_text("placeholder")
            (root / "Appium Inspector.app").mkdir()
            with patch.object(adm_android, "tool", side_effect=lambda env, name, required: "/mock/scrcpy" if name == "scrcpy" else None) as probe:
                inventory = adm_android.qa_tool_inventory({"PATH": ""}, [root])
            self.assertTrue(inventory["desktop"]["Postman"])
            self.assertFalse(inventory["desktop"]["Appium Inspector"])
            self.assertTrue(inventory["cli"]["scrcpy"])
            self.assertFalse(inventory["cli"]["postman"])
            self.assertEqual(set(inventory["cli"]), set(adm_android.QA_CLI_TOOLS))
            self.assertTrue(all(call.kwargs == {"required": False} for call in probe.call_args_list))
            self.assertNotIn("/mock/", str(inventory))

    def test_empty_inventory_is_safe(self):
        with patch.object(adm_android, "tool", return_value=None):
            inventory = adm_android.qa_tool_inventory({"PATH": ""}, [])
        self.assertFalse(any(inventory["cli"].values()))
        self.assertFalse(any(inventory["desktop"].values()))


if __name__ == "__main__":
    unittest.main()
