"""Interpreter discovery in scripts/bootstrap-0.5.8.sh, with fake interpreters (no real Python or macOS needed)."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "scripts" / "bootstrap-0.5.8.sh"


@unittest.skipUnless(shutil.which("bash") and SCRIPT.is_file(), "needs bash and the repository scripts")
class BootstrapPythonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="adm-bootstrap-test-")
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.bin = self.home / "bin"
        self.bin.mkdir()

    def interpreter(self, path, usable):
        """A stand-in that answers the script's 'Python 3.11+ with mcp' probe with success or failure."""
        path = pathlib.Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"#!/bin/sh\nexit {0 if usable else 1}\n")
        path.chmod(0o755)
        return str(path)

    def find(self, **env):
        # Only fake interpreters on PATH; discovery uses shell builtins alone.
        result = subprocess.run([shutil.which("bash"), str(SCRIPT), "--find-python"], capture_output=True, text=True,
                                timeout=30, env={"HOME": str(self.home), "PATH": str(self.bin), **env})
        return result.returncode, result.stdout.strip(), result.stderr

    def test_missing_launch_agent_uses_the_adm_venv_without_diagnostic_text(self):
        self.interpreter(self.bin / "python3", usable=False)  # e.g. system Python without mcp
        venv = self.interpreter(self.home / ".venvs/adm-qa/bin/python", usable=True)
        code, out, _ = self.find()
        self.assertEqual((code, out), (0, venv))  # exactly one path, no PlistBuddy output mixed in

    def test_override_wins_and_an_invalid_override_fails_clearly(self):
        self.interpreter(self.home / ".venvs/adm-qa/bin/python", usable=True)
        chosen = self.interpreter(self.home / "custom/python", usable=True)
        self.assertEqual(self.find(ADM_PYTHON=chosen)[:2], (0, chosen))
        broken = self.interpreter(self.home / "broken/python", usable=False)
        code, out, err = self.find(ADM_PYTHON=broken)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("ADM_PYTHON", err)
        self.assertEqual(self.find(ADM_PYTHON=str(self.home / "missing"))[0], 1)

    def test_path_fallback_and_nothing_usable(self):
        path_python = self.interpreter(self.bin / "python3.12", usable=True)
        self.assertEqual(self.find()[:2], (0, path_python))
        os.chmod(path_python, 0o644)  # not executable: skipped
        code, out, err = self.find()
        if code == 0:  # only the fixed system locations remain, which a real machine may provide
            self.assertIn(out, ("/opt/homebrew/bin/python3", "/usr/local/bin/python3"))
        else:
            self.assertEqual(out, "")
            self.assertIn("ADM_PYTHON", err)
            self.assertIn(".venvs/adm-qa/bin/python", err)


if __name__ == "__main__":
    unittest.main()
