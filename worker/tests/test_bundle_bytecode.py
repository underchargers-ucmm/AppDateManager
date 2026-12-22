"""Direct launches must not mutate the signed worker resources."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class BundleBytecodeTests(unittest.TestCase):
    def test_direct_worker_and_mcp_do_not_write_bytecode(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            worker = Path(folder) / "worker"
            worker.mkdir()
            for path in source.glob("*.py"):
                shutil.copy2(path, worker / path.name)
            env = dict(os.environ, ADM_DATA_DIR=str(Path(folder) / "data"))
            env.pop("PYTHONDONTWRITEBYTECODE", None)
            scripts = ["adm_worker.py"]
            if importlib.util.find_spec("mcp") is not None:
                scripts.append("mcp_server.py")
            for name in scripts:
                with self.subTest(script=name):
                    result = subprocess.run(
                        [sys.executable, str(worker / name), "--help"],
                        env=env, capture_output=True, text=True, timeout=20,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertFalse(list(worker.rglob("*.pyc")))
