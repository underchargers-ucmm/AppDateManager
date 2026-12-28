"""The desktop bundle copies an explicit file list, so a module missing from it breaks only the installed app."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

WORKER = pathlib.Path(__file__).resolve().parents[1]


class BundleTests(unittest.TestCase):
    def test_every_worker_module_ships(self):
        config = json.loads((WORKER.parent / "src-tauri/tauri.conf.json").read_text())
        shipped = {pathlib.Path(source).name: target for source, target in config["bundle"]["resources"].items()}
        self.assertEqual([], [path.name for path in WORKER.glob("*.py") if shipped.get(path.name) != "worker/" + path.name])
        import adm_touch
        self.assertEqual(shipped.get(adm_touch.READER.name), adm_touch.READER.relative_to(WORKER.parent).as_posix())
        self.assertTrue(adm_touch.READER.is_file())

    def test_no_program_writes_into_the_signed_app(self):
        """Python's cache files beside the sources make the signature of the installed app invalid."""
        late = []
        for path in WORKER.glob("*.py"):
            text = path.read_text()
            first = re.search(r"^(?:import|from) (?:adm_|mcp_server)", text, re.M)
            if "__main__" in text and first and "sys.dont_write_bytecode = True" not in text[:first.start()]:
                late.append(path.name)
        self.assertEqual([], late)
        with tempfile.TemporaryDirectory() as folder:
            copy = shutil.copytree(WORKER, pathlib.Path(folder) / "worker", ignore=shutil.ignore_patterns("__pycache__", "tests"))
            for name in ("adm_shell.py", "adm_process.py"):  # The project shell and terminal start these without the settings of ADM.
                subprocess.run([sys.executable, str(copy / name), "x"], env={"PATH": os.environ["PATH"], "ADM_DATA_DIR": folder + "/state"},
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
            self.assertFalse((copy / "__pycache__").exists())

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
