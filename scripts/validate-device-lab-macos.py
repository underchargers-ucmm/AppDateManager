#!/usr/bin/env python3
"""Local macOS source/build and isolated bundled-worker smoke; no installation."""
import json
import pathlib
import platform
import subprocess
import sys
import tempfile
import os

ROOT = pathlib.Path(__file__).resolve().parents[1]

def run(args, **kwargs):
    return subprocess.run(args, cwd=ROOT, check=True, **kwargs)

def main():
    if platform.system() != "Darwin":
        raise SystemExit("Run on the Mac that hosts ADM; macOS runtime is required.")
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 or newer required.")
    if run(["git", "status", "--porcelain"], capture_output=True, text=True).stdout.strip():
        raise SystemExit("Use a clean committed checkout.")
    run(["npm", "ci"])
    run(["npm", "run", "build"])
    run([sys.executable, "-m", "pytest", "-q", "-rs", "worker/tests"],
        env={**os.environ, "PYTHONPATH": str(ROOT / "worker")})
    run(["npm", "run", "tauri", "build", "--", "--bundles", "app"])
    app = ROOT / "src-tauri/target/release/bundle/macos/AppDateManager.app"
    worker = app / "Contents/Resources/worker/adm_worker.py"
    if not worker.is_file() or any(not worker.with_name(name).is_file() for name in ("adm_device_lab.py", "adm_test_accounts.py",
            "adm_diagnostics.py", "adm_runtime.py", "AdmTransfer.java", "mcp_server.py")):
        raise SystemExit("Bundled worker or Device Lab resources missing.")
    with tempfile.TemporaryDirectory(prefix="adm-validation-") as state:
        env = {**os.environ, "ADM_DATA_DIR": state, "PYTHONDONTWRITEBYTECODE": "1"}
        for key in ("PYTHONPATH", "PYTHONHOME"):
            env.pop(key, None)
        result = run([sys.executable, str(worker), "call"], env=env, text=True,
                     input=json.dumps({"action":"overview","data":{}}), capture_output=True, timeout=30)
        payload = json.loads(result.stdout)
        if "ok" not in payload or payload["ok"]["projects"] or payload["ok"]["jobs"]:
            raise SystemExit("Isolated bundled worker smoke failed.")
    print("Source tests, macOS app build and isolated worker smoke passed:", app)
    print("GUI/device acceptance and signed release installation remain manual.")

if __name__ == "__main__":
    main()
