#!/usr/bin/env python3
"""What only the owner's Mac can prove about the full terminal. Installs nothing and does not touch the running ADM.

Usage: ~/.adm-mcp/bin/python scripts/native-full-terminal.py [REPORT.json]
Everything runs in a throwaway ADM and throwaway folders. macOS may ask once to use your signing key: choose Always Allow.
"""
import contextlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
HOME = pathlib.Path.home()
APP = pathlib.Path("/Applications/AppDateManager.app")
results = []


def check(name, passed, /, **facts):
    results.append({"check": name, "passed": bool(passed), **facts})
    print("PASS" if passed else "FAIL", name, facts or "", flush=True)
    return passed


def attempt(name, work):
    """One broken check must not hide the others."""
    try:
        work()
    except Exception as error:
        check(name, False, error=f"{type(error).__name__}: {error}"[:400])


def connections():
    import adm_caller as who
    table = who.processes()
    rows = []
    for pid in [pid for pid, (_, command) in table.items() if who.SERVER in command and who.program(command).lower().startswith("python")]:
        chain = [{"program": os.path.basename(table[p][1].split(" -")[0])[:60], "claude_app": who.signed(p, who.CLAUDE), "anthropic": who.signed(p, who.ANTHROPIC)}
                 for p in who.parents(pid, table)]
        rows.append({"is": who.identify(pid), "started_by": chain})
    # The names only decide what to expect here. ADM itself goes by the signatures.
    expected = lambda row: "tunnel" if any(p["program"] == "tunnel-client" for p in row["started_by"]) else "claude" if any(p["program"] == "Claude" for p in row["started_by"]) else "unknown"
    check("Claude's connections are recognized as Claude", any(expected(r) == "claude" for r in rows) and all(r["is"] == "claude" for r in rows if expected(r) == "claude"),
          connections=[r for r in rows if expected(r) == "claude"])
    check("the tunnel is recognized as the tunnel, never as Claude", any(expected(r) == "tunnel" for r in rows) and all(r["is"] == "tunnel" for r in rows if expected(r) == "tunnel"),
          connections=sum(expected(r) == "tunnel" for r in rows))
    check("nothing else counts as Claude", who.identify() == "unknown" and all(r["is"] != "claude" for r in rows if expected(r) == "unknown"))


def protection():
    import adm_sandbox as sandbox
    details = []
    escapes = sandbox.self_test("full", details)
    check("macOS stops every way tried to delete or read what is protected", not escapes, escapes=escapes, **({"details": details} if escapes else {}))


def commands(base):
    import adm_full as full
    import adm_host as host
    import adm_store as store
    place = HOME / f"adm-check-{os.getpid()}"  # In the home folder: temporary folders are free to clean, so they would prove nothing.
    work, outside = place / "app", place / "other"
    work.mkdir(parents=True)
    outside.mkdir()
    try:
        (outside / "keep.txt").write_text("keep")
        with store.database() as db:
            project = store.save_project(db, {"name": "Check", "repo": str(work)})["id"]
            store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
        full.configure(True, {project: [str(work)]}, 0, True)
        run = lambda command, cwd=work, **more: full.run(project, command, str(cwd), 600, **more)

        def ok(name, command, expect="", cwd=work):
            done = run(command, cwd)
            check(name, done["exit_code"] == 0 and expect in done["output"], exit=done["exit_code"], unprotected=done["unprotected"],
                  **({} if done["exit_code"] == 0 else {"output": done["output"][-500:], "notes": done.get("notes")}))
        done = run(f"echo new > '{outside}/new.txt' && cat '{outside}/new.txt'; rm -f '{outside}/keep.txt'; mv '{outside}/keep.txt' /tmp/; /usr/bin/python3 -c \"import shutil; shutil.rmtree('{outside}')\"", outside)
        check("next to the project, files can be added but none can be removed", (outside / "keep.txt").exists() and (outside / "new.txt").exists(),
              seconds=done["duration"], note=bool(done.get("notes")))
        ok("Git", "git init -q -b main . && git config user.name T && git config user.email t@example.invalid && echo a > a && git add . && git commit -qm a && git gc -q && git log --oneline", "a")
        ok("npm installs a package", "npm init -y >/dev/null && npm install --no-audit --no-fund is-odd 2>&1 && rm -rf node_modules && npm ci --no-audit --no-fund 2>&1 | tail -3")
        ok("Python makes an environment", "python3 -m venv v && v/bin/python -c 'print(6*7)' && rm -rf v", "42")
        ok("the internet", "curl -sSI https://github.com | head -1", "200")
        ok("simulators", "xcrun simctl list devices | head -3", "Devices")
        for name, command in (("Xcode", "xcodebuild -version"), ("Swift", "swift --version"), ("Homebrew", "brew --version"), ("emulators", "~/Library/Android/sdk/emulator/emulator -list-avds"), ("Docker", "docker --version")):
            if name == "Docker" and not shutil.which("docker", path=host.environment()["PATH"]):
                continue
            done = run(command)
            check(name + " runs without the protection, and that is recorded", done["exit_code"] == 0 and done["unprotected"], exit=done["exit_code"],
                  **({} if done["exit_code"] == 0 else {"output": done["output"][-500:]}))
        print("Building a small Swift package. This takes a minute.", flush=True)
        (work / "pkg/Sources/tiny").mkdir(parents=True)
        (work / "pkg/Package.swift").write_text('// swift-tools-version:5.9\nimport PackageDescription\nlet package = Package(name: "tiny", targets: [.executableTarget(name: "tiny")])\n')
        (work / "pkg/Sources/tiny/main.swift").write_text('print("hello")\n')
        ok("a Swift package builds", "swift build --package-path pkg", "Compiling")
        (work / "draft.txt").write_text("unsaved")
        run("rm draft.txt")
        check("unsaved work was copied before a command removed it", any((store.ROOT / "unsaved").glob("*/*.bundle")))
        try:
            full.review(project, "git reset --hard")
            check("discarding unsaved work is refused", False)
        except ValueError:
            check("discarding unsaved work is refused", True)
        job = full.start(project, "echo live; sleep 300")
        until = time.monotonic() + 20
        while "live" not in host.job(job["id"])["output"] and time.monotonic() < until:
            time.sleep(.1)
        seen = "live" in host.job(job["id"])["output"]
        full.configure(False, {project: [str(work)]}, 1, True)
        until = time.monotonic() + 20
        while host.job(job["id"])["state"] in host.LIVE and time.monotonic() < until:
            time.sleep(.1)
        check("output is live, and turning it off stops the command", seen and host.job(job["id"])["state"] == "cancelled", state=host.job(job["id"])["state"])
    finally:
        shutil.rmtree(place, ignore_errors=True)


def signature(base):
    import adm_self_update as updater
    identity = updater.signing_identity()
    if not check("a valid Apple certificate for signing", identity, **({k: identity[k] for k in ("name", "team", "expires")} if identity else {})):
        return
    rules = []
    for number in (1, 2):  # Two different versions must look like the same app to macOS.
        app = base / f"v{number}/AppDateManager.app"
        app.parent.mkdir()
        subprocess.run(["/usr/bin/ditto", str(APP), str(app)], check=True)
        (app / "Contents/Resources/version-check.txt").write_text(str(number))
        with (base / "sign.log").open("a") as log:
            signer = updater.Run.__new__(updater.Run)  # Only its signing step. No update starts.
            signer.log, signer.write = log, lambda text: print("  " + text.strip()[:110], flush=True) if text.startswith("Signed") else None
            signer.sign(app)
        verified = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], capture_output=True, text=True)
        shown = subprocess.run(["/usr/bin/codesign", "-d", "-r-", "-vv", str(app)], capture_output=True, text=True)
        rules.append((verified.returncode, re.search(r"designated => .*", shown.stdout + shown.stderr)[0], "Timestamp=" in shown.stderr))
    check("two versions of ADM have the same signature identity, with a secure timestamp", rules[0] == rules[1] and rules[0][0] == 0 and rules[0][2], identity=rules[0][1])


def touch_id():
    import adm_full as full
    sensor = subprocess.run(["/usr/bin/bioutil", "-c"], capture_output=True, text=True)
    check("Touch ID on this Mac (information only)", True, fingerprints=(sensor.stdout or sensor.stderr).strip().splitlines()[-1:][:1], sudo_uses_touch_id=full.touch_id())


def tests():
    with tempfile.TemporaryDirectory(prefix="adm-t-") as folder:
        done = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", "discover", "-s", "worker/tests"], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              errors="replace", env={**os.environ, "PYTHONPATH": str(ROOT / "worker"), "ADM_DATA_DIR": folder, "ADM_NATIVE_TERMINAL": "off", "PYTHONDONTWRITEBYTECODE": "1"})
    text = done.stdout + done.stderr
    (REPORT.parent / "worker-tests-0.7.0.log").write_text(text)
    check("all worker tests", not done.returncode, result=" ".join(line for line in text.splitlines() if line.startswith(("Ran ", "OK", "FAILED"))),
          failed=re.findall(r"(?m)^(?:FAIL|ERROR): (\S+)", text))


if __name__ == "__main__":
    if sys.platform != "darwin":
        sys.exit("Run this on the Mac.")
    if pathlib.Path(sys.prefix).resolve() != (HOME / ".adm-mcp").resolve():
        sys.exit("Use ADM's own Python: ~/.adm-mcp/bin/python " + sys.argv[0])
    REPORT = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "validation/full-terminal.json").expanduser()
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="adm-f-", dir="/private/tmp", ignore_cleanup_errors=True) as folder:
        base = pathlib.Path(folder).resolve()
        os.environ.update(ADM_DATA_DIR=str(base / "state"), PYTHONDONTWRITEBYTECODE="1", ADM_NATIVE_TERMINAL="off")
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(ROOT / "worker"))
        for name, work in (("connections", connections), ("protection", protection), ("commands", lambda: commands(base)), ("signature", lambda: signature(base)), ("Touch ID", touch_id)):
            attempt(name, work)
        print("Running all worker tests. This takes about 6 minutes.", flush=True)
        attempt("all worker tests", tests)
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    REPORT.write_text(json.dumps({"commit": commit, "at": time.time(), "macos": subprocess.run(["sw_vers", "-productVersion"], capture_output=True, text=True).stdout.strip(), "checks": results}, indent=1))
    print("RESULT", sum(r["passed"] for r in results), "of", len(results), "passed, commit", commit[:7])
    sys.exit(0 if all(r["passed"] for r in results) else 1)
