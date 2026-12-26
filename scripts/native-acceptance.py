#!/usr/bin/env python3
"""Validate an ADM candidate on the owner's Mac without installing it.

Usage: ~/.adm-mcp/bin/python scripts/native-acceptance.py REPORT.json [--quick]
Run it from a clean, separate checkout. All ADM state lives in a temporary folder. The installed app, its grants,
Keychain items, emulators, simulators and projects are not changed. Its folder list, audit log and login item are read, never
written, to explain health warnings. The Android test builds a generated app with a throwaway key and its own Gradle home, so
it downloads its build tools again into the temporary folder. --quick skips the Android build, the tests and the app build.
The isolation test briefly asks launchd and Apple Events to do something harmless. If macOS shows a permission prompt for
it, deny it: that prompt itself means the request got further than it should.
Exit code 0 means every required step passed. The report holds only short error text and Git's own redacted trace.
"""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import acceptance_checks as checks

ROOT = Path(__file__).resolve().parents[1]
LIVE = Path.home() / "Library/Application Support/com.underchargers.appdatemanager"


GIT = ["git", "ls-remote", "https://github.com/expo/expo.git", "HEAD"]
# One suspect at a time. If Git works without a rule, that rule caused the hang.
SUSPECTS = {
    "keychain services": lambda line: "SecurityServer" in line,
    "keychain files": lambda line: "Library/Keychains" in line and "file-read-data" in line,
    "unix sockets": lambda line: "unix-socket" in line,
    "ssh to this Mac": lambda line: "localhost:22" in line,
    "launcher programs": lambda line: "/bin/launchctl" in line,
    "startup files and tools": lambda line: "LaunchAgents" in line,
    "private state": lambda line: line.startswith("(deny file-read-data file-write*"),
    "parent folder renames": lambda line: "file-write-unlink" in line,
    "apple events, open and launchd": lambda line: any(name in line for name in ("appleevent-send", "lsopen", "job-creation")),
    "simulators": lambda line: "CoreSimulator" in line,
    "every rule together": lambda line: line.startswith(("(deny", "(allow")) and line != "(allow default)",
}


def attempt(argv, timeout, env=None, cwd=ROOT):
    """(worked, seconds, last error text). A timeout is an answer here, not an exception."""
    started = time.time()
    env = {"GIT_TERMINAL_PROMPT": "0", **(env or os.environ)}
    done = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    try:
        text = done.communicate(timeout=timeout)[1]
        worked = done.returncode == 0
    except subprocess.TimeoutExpired:
        os.killpg(done.pid, signal.SIGKILL)  # Git's helper process hangs on its own otherwise.
        worked, text = False, done.communicate()[1] + "\n[timed out]"
    return worked, round(time.time() - started, 1), text


def git_diagnosis(sandbox, control):
    """Why does Git fail inside the boundary when it works outside it?"""
    wrapped = sandbox.guarded(GIT)
    profile, rest = wrapped[2], wrapped[3:]
    traced = {**os.environ, "GIT_TRACE": "1", "GIT_TRACE_CURL": "1", "GIT_TRACE_CURL_NO_DATA": "1", "GIT_TERMINAL_PROMPT": "0"}
    _, _, trace = attempt(wrapped, 25, traced)
    found = {"without isolation": control, "causes": []}
    for name, matches in SUSPECTS.items():
        lines = [line for line in profile.splitlines() if not matches(line)]
        worked, seconds, _ = attempt([sandbox.SANDBOX, "-p", "\n".join(lines), *rest], 25)
        if worked:
            found["causes"].append({"works without": name, "seconds": seconds})
    for name, extra in (("your Git settings", {"GIT_CONFIG_GLOBAL": os.devnull}), ("system Git settings", {"GIT_CONFIG_NOSYSTEM": "1"})):
        worked, seconds, _ = attempt(wrapped, 25, {**os.environ, **extra})
        if worked:
            found["causes"].append({"works without": name, "seconds": seconds})
    private = re.compile(r"authorization|cookie|token|password", re.I)
    found["trace"] = [line[-200:] for line in trace.splitlines() if not private.search(line)][-15:]
    log = subprocess.run(["/usr/bin/log", "show", "--last", "6m", "--style", "compact", "--predicate", 'eventMessage CONTAINS "deny("'],
                         capture_output=True, text=True, timeout=120).stdout
    found["denied"] = sorted({re.sub(r"^.*?Sandbox: ", "", line)[:160] for line in log.splitlines() if re.search(r"Sandbox: (git|curl|ssh)", line)})[:25]
    return found


def invalid_rules(sandbox, profile):
    """sandbox-exec rejects a whole profile for one bad line. Name the line."""
    bad, rule = [], ""
    for line in profile.splitlines()[1:]:
        if line.startswith(";") or not line.strip():
            continue
        rule = (rule + " " + line).strip()
        if re.sub(r'#?"[^"]*"', "", rule).count("(") != re.sub(r'#?"[^"]*"', "", rule).count(")"):
            continue  # A rule that spans lines.
        worked, _, text = attempt([sandbox.SANDBOX, "-p", "(version 1)(allow default)" + rule, "/usr/bin/true"], 10)
        if not worked and "execvp" not in text and not rule.startswith(("(deny default", "(deny process-exec")):
            bad.append(rule[:160] + " :: " + text.strip()[-120:])
        rule = ""
    return bad


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise SystemExit("Run this on the Mac.")
    if Path(sys.prefix).resolve() != (Path.home() / ".adm-mcp").resolve():
        raise SystemExit("Use ADM's own Python: ~/.adm-mcp/bin/python " + sys.argv[0])
    results, diagnostics = [], {}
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
            print(("PASS " if passed else "FAIL " if required else "NOTE, not required: ") + name + ("" if passed else f"\n     {detail}"), flush=True)
            return passed

        def command(*argv, timeout=1800, **options):
            options.setdefault("stdin", None if "input" in options else subprocess.DEVNULL)
            done = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=timeout, **{k: v for k, v in options.items() if v is not None})
            if done.returncode:
                text = done.stdout + done.stderr
                raise ValueError(f"exit {done.returncode}: " + " | ".join(re.findall(r"^(?:FAIL|ERROR): .*", text, re.M))[:2000] + "\n" + text[-1200:])
            return (done.stdout.strip().splitlines() or [""])[-1][:300]

        def isolation(kind):
            raw = []
            escapes = sandbox.self_test(kind, raw)
            if escapes:
                diagnostics[kind + " isolation"] = raw
                raise ValueError("escapes that worked: " + ", ".join(escapes))
            return "no escape worked"

        def installed():
            import adm_host
            import adm_worker
            diagnostics["installed ADM"] = checks.installed_health(LIVE, adm_worker.launch_agent_path(), adm_host)
            return "see diagnostics"
        step("clean source", lambda: command("git", "diff", "--quiet", "HEAD") or command("git", "rev-parse", "HEAD"))
        step("installed ADM health, read only", installed, required=False)
        rules = {"scoped": sandbox.policy(ROOT, Path(folder), (), network="internet_and_local"),
                 "guarded": sandbox.guard_profile(state, Path.home().resolve(), tools=sandbox.trusted())}

        def valid(kind):
            bad = invalid_rules(sandbox, rules[kind])
            if bad:
                raise ValueError("macOS does not accept: " + " | ".join(bad))
            return "every rule accepted"
        for kind in rules:
            step(f"profile rules: {kind}", lambda kind=kind: valid(kind))
        scoped = step("isolation: scoped terminal", lambda: isolation("scoped"))
        guarded = step("isolation: guarded commands", lambda: isolation("guarded"))
        # Ordinary tools must still work inside the boundaries, or builds would break after installing.
        if guarded:
            work = Path(folder) / "work"
            work.mkdir()
            inside = lambda *argv, **options: command(*sandbox.guarded(argv), **options)
            control = attempt(GIT, 60)

            def git_inside():
                # GitHub sometimes stops sending for a minute, with or without isolation. A rule that blocks Git does so every time.
                for tries in range(1, 4):
                    worked, seconds, _ = attempt(sandbox.guarded(GIT), 60)
                    if worked:
                        return f"{seconds}s inside on try {tries}, {control[1]}s outside"
                if not control[0]:
                    raise ValueError("Git fails the same way without isolation, so this is the network or Git's own settings: " + control[2][-300:])
                diagnostics["git"] = git_diagnosis(sandbox, f"works in {control[1]}s")
                raise ValueError("Works outside and fails inside. Causes found: " + json.dumps(diagnostics["git"]["causes"]))
            step("git over https without isolation", lambda: f"{control[1]}s" if control[0] else (_ for _ in ()).throw(ValueError(control[2][-300:])))
            step("guarded: git over https", git_inside)
            step("guarded: npm install", lambda: inside("/bin/sh", "-c", f"cd '{work}' && npm init -y >/dev/null && npm install --no-audit --no-fund left-pad@1.3.0", timeout=180))
            step("guarded: git clone, commit and push", lambda: inside("/bin/sh", "-ec", """cd "$1"
git clone -q https://github.com/octocat/Hello-World.git clone && git init -q --bare remote.git && cd clone
echo change > change.txt && git add change.txt && git -c user.name=ADM -c user.email=adm@example.invalid -c commit.gpgsign=false commit -qm change
git push -q ../remote.git HEAD:refs/heads/main && git status --short""", "sh", str(work), timeout=120, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}))

            def gradle_home():
                from adm_worker import configured_env
                found = checks.gradles()
                if not found:
                    raise ValueError("No Gradle on this Mac")
                empty = Path(folder) / "gradle-empty"
                empty.mkdir()
                (empty / "settings.gradle").touch()
                inside(str(found[-1][1]), "-p", str(empty), "help", "--offline", "--no-daemon", "-q", timeout=300, env=configured_env())
                return "Gradle " + ".".join(map(str, found[-1][0]))
            step("guarded: gradle with your own Gradle home", gradle_home)
            if not args.quick:
                step("android build through ADM's queue", lambda: checks.android_build(folder, dict(os.environ)))
            for tool, argv in (("java", ["java", "-version"]), ("gradle", ["gradle", "--version"])):
                if shutil.which(tool):
                    step(f"guarded: {tool}", lambda argv=argv: inside(*argv, timeout=180), required=False)
            if shutil.which("xcodebuild"):
                step("guarded: xcodebuild starts", lambda: inside("xcodebuild", "-version", timeout=120), required=False)
                step("guarded: nested sandbox (Xcode script and package builds)", lambda: inside(
                    "/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true", timeout=30), required=False)
        if scoped:
            clean = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "HOME": folder, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
            online = sandbox.policy(ROOT, Path(folder), (), write_project=False, network="internet")

            def scoped_git():
                worked, seconds, text = attempt([sandbox.SANDBOX, "-p", online, *GIT], 60, clean)
                if not worked:
                    raise ValueError(f"after {seconds}s: " + text[-400:])
                return f"{seconds}s"
            step("scoped: git over https", scoped_git)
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
                                       "python": platform.python_version(), "finished": time.time(), "steps": results, "diagnostics": diagnostics}, indent=1))
    print("Report:", args.report)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
