"""The desktop bundle copies an explicit file list, so a module missing from it breaks only the installed app."""
import json
import pathlib
import unittest

WORKER = pathlib.Path(__file__).resolve().parents[1]


class BundleTests(unittest.TestCase):
    def test_every_worker_module_ships(self):
        config = json.loads((WORKER.parent / "src-tauri/tauri.conf.json").read_text())
        shipped = {pathlib.Path(source).name: target for source, target in config["bundle"]["resources"].items()}
        self.assertEqual([], [path.name for path in WORKER.glob("*.py") if shipped.get(path.name) != "worker/" + path.name])

    def test_all_version_files_agree(self):
        root = WORKER.parent
        version = json.loads((root / "package.json").read_text())["version"]
        self.assertEqual(json.loads((root / "src-tauri/tauri.conf.json").read_text())["version"], version)
        lock = json.loads((root / "package-lock.json").read_text())
        self.assertEqual({lock["version"], lock["packages"][""]["version"]}, {version})
        for name in ("Cargo.toml", "Cargo.lock"):
            self.assertIn(f'name = "appdatemanager"\nversion = "{version}"', (root / "src-tauri" / name).read_text())


if __name__ == "__main__":
    unittest.main()
