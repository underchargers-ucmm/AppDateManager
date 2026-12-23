#!/usr/bin/env python3
"""Validate an ADM candidate on the owner's Mac without installing it.

Usage: python3 scripts/native-acceptance.py REPORT.json [--quick]
Run it from a clean, separate checkout. All ADM state lives in a temporary folder. The installed app, its database,
grants, Keychain items, emulators, simulators and projects are not opened or changed. --quick skips tests and the build.
Exit code 0 means every required step passed. The report never contains command output beyond short error text.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
LIVE = Path.home() / "Library/Application Support/com.underchargers.appdatemanager"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise SystemExit("Run this on the Mac.")
    results = []
    with tempfile.TemporaryDirectory(prefix="adm-acceptance-") as folder:
        state = Path(folder).resolve() / "state"
        os.environ.update(ADM_DATA_DIR=str(state), ADM_NATIVE_TERMINAL="off", PYTHONPATH=str(ROOT / "worker"), PYTHONDONTWRITEBYTECODE="1")
        sys.path.insert(0, str(ROOT / "worker"))
        import adm_sandbox as sandbox
        import adm_store as store
        assert store.ROOT == state and store.ROOT != LIVE, "Refusing to run against live ADM state"

        def step(name, work, required=True):
            started = time.time()
            try:
                detail, passed = work(), True
            except Exception as error:  # noqa: BLE001 - every failure belongs in the report
                detail, passed = f"{type(error).__name__}: {error}"[-1500:], False
            results.append({"step": name, "passed": passed, "required": required, "seconds": round(time.time() - started, 1), "detail": detail})
            print(("PASS " if passed else "FAIL ") + name + ("" if passed else f"\n     {detail}"), flush=True)
            return passed

        def command(*argv, timeout=1800, **options):
            done = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=timeout, **options)
            if done.returncode:
                raise ValueError(f"exit {done.returncode}: " + (done.stdout + done.stderr)[-1200:])
            return (done.stdout.strip().splitlines() or [""])[-1][:300]

        def isolation(kind):
            escapes = sandbox.self_test(kind)
            if escapes:
                raise ValueError("escapes that worked: " + ", ".join(escapes))
            return "no escape worked"

        step("clean source", lambda: command("git", "diff", "--quiet", "HEAD") or command("git", "rev-parse", "HEAD"))
        scoped = step("isolation: scoped terminal", lambda: isolation("scoped"))
        guarded = step("isolation: guarded commands", lambda: isolation("guarded"))
        # Ordinary tools must still work inside the boundaries, or builds would break after installing.
        if guarded:
            work = Path(folder) / "work"
            work.mkdir()
            inside = lambda *argv, **options: command(*sandbox.guarded(argv), **options)
            step("guarded: git over https", lambda: inside("git", "ls-remote", "https://github.com/expo/expo.git", "HEAD", timeout=60))
            step("guarded: npm install", lambda: inside("/bin/sh", "-c", f"cd '{work}' && npm init -y >/dev/null && npm install --no-audit --no-fund left-pad@1.3.0", timeout=180))
            for tool, argv in (("java", ["java", "-version"]), ("gradle", ["gradle", "--version"])):
                if shutil.which(tool):
                    step(f"guarded: {tool}", lambda argv=argv: inside(*argv, timeout=180), required=False)
            if shutil.which("xcodebuild"):
                step("guarded: xcodebuild starts", lambda: inside("xcodebuild", "-version", timeout=120), required=False)
                step("guarded: nested sandbox (Xcode script and package builds)", lambda: inside(
                    "/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true", timeout=30), required=False)
        if scoped:
            step("scoped: node and npm run", lambda: command(sandbox.SANDBOX, "-p", sandbox.policy(ROOT, Path(folder), (), write_project=False),
                                                             "/bin/bash", "-c", "node --version && npm --version", env={
                                                                 "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "HOME": folder}, timeout=60))
        if not args.quick:
            step("worker tests", lambda: command(sys.executable, "-m", "unittest", "discover", "-s", "worker/tests", timeout=3000))
            step("frontend install", lambda: command("npm", "ci", "--no-audit", "--no-fund"))
            step("frontend build", lambda: command("npm", "run", "build"))
            step("cargo check", lambda: command("cargo", "check", "--locked", "--manifest-path", "src-tauri/Cargo.toml", timeout=3600))
            if step("native app bundle", lambda: command("npm", "run", "tauri", "build", "--", "--bundles", "app", timeout=5400)):
                app = ROOT / "src-tauri/target/release/bundle/macos/AppDateManager.app"
                step("bundle signature", lambda: command("/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)))
                step("bundle worker starts", lambda: command(sys.executable, str(app / "Contents/Resources/worker/adm_worker.py"), "call",
                                                             input=json.dumps({"action": "overview"}), timeout=60))
    passed = all(row["passed"] for row in results if row["required"])
    args.report.write_text(json.dumps({"passed": passed, "macos": platform.mac_ver()[0], "machine": platform.machine(),
                                       "python": platform.python_version(), "finished": time.time(), "steps": results}, indent=1))
    print("Report:", args.report)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
