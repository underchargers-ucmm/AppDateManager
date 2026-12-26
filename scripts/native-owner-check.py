#!/usr/bin/env python3
"""The part of the native validation that needs the owner's own Terminal. Installs nothing and does not touch ADM's data.

Usage: ~/.adm-mcp/bin/python scripts/native-owner-check.py [builds] [helper] [live] [acceptance]
ADM's approved terminal is itself isolated, so there macOS hides other processes, blocks the live helper's socket, and refuses
sandboxes inside it. Results go to validation/ in this checkout. Test emulators, simulators and projects are removed again.
"""
import contextlib
import http.server
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "validation"
results = []


def check(name, passed, **facts):
    results.append({"check": name, "passed": bool(passed), **facts})
    print("PASS" if passed else "FAIL", name, facts or "", flush=True)


def until(ready, seconds, pause=.2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := ready():
            return found
        time.sleep(pause)
    return None


def builds(folder):
    """Real builds started outside ADM must be seen, hold ADM's queue, and release it when they end."""
    import adm_resources as resources
    import adm_store as store
    import adm_worker as worker
    with store.database() as db:
        project = store.save_project(db, {"name": "Outside", "repo": str(folder), "adapter": "expo", "min_free_gib": 1})
    if busy := resources.outside_build():
        check("no other build runs on this Mac while testing", until(lambda: not resources.outside_build(), 900, 5), was=busy)
    rust, swift = folder / "rust", folder / "swift"
    (rust / "src").mkdir(parents=True)
    (rust / "Cargo.toml").write_text('[package]\nname = "outside"\nversion = "0.1.0"\nedition = "2021"\n[workspace]\n')
    (rust / "build.rs").write_text("fn main() { std::thread::sleep(std::time::Duration::from_secs(12)); }\n")
    (rust / "src/main.rs").write_text("fn main() {}\n")
    (swift / "Sources/Outside").mkdir(parents=True)
    (swift / "Package.swift").write_text('// swift-tools-version:5.5\nimport PackageDescription\nlet package = Package(name: "Outside", targets: [.target(name: "Outside")])\n')
    (swift / "Sources/Outside/a.swift").write_text("public func a() {}\n")
    cases = (("Rust", ["cargo", "build", "--offline"], rust),
             ("Xcode", ["xcodebuild", "-scheme", "Outside", "-destination", "platform=macOS", "-derivedDataPath", str(folder / "derived"), "build"], swift))
    for name, argv, place in cases:
        if not shutil.which(argv[0]):
            check(f"a {name} build outside ADM is seen", False, reason=argv[0] + " is not installed")
            continue
        with store.database() as db:
            number = store.queue(db, store.project_row(db, project["id"]), "build", {"sha": "a" * 40})
        started = subprocess.Popen(argv, cwd=place, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        seen = until(lambda: resources.outside_build() == name or started.poll() is not None and "ended", 60, .05)
        claimed, detail = None, ""
        if seen is True:
            claimed = worker.claim()
            with store.database() as db:
                detail = db.execute("SELECT detail FROM jobs WHERE id=?", (number,)).fetchone()[0]
        check(f"a {name} build outside ADM is seen and holds the queue", seen is True and claimed is None and f"{name} build outside ADM" in detail, detail=detail)
        started.wait(timeout=600)
        next_job = until(lambda: worker.claim(), 60, .5)
        check(f"the queue goes on by itself after the {name} build", next_job and next_job["id"] == number, build_exit=started.returncode)
        with store.database() as db:
            db.execute("UPDATE jobs SET state='success' WHERE id=?", (number,))


def helpers():
    text = subprocess.run(["/bin/ps", "-axo", "pid=,args="], capture_output=True, text=True).stdout
    return {int(line.split()[0]) for line in text.splitlines() if str(ROOT / "worker/adm_live.py") in line}


def helper(folder):
    """The live helper as ADM runs it: its own process, found again by every short call, and two projects side by side."""
    import adm_live as live
    import adm_store as store
    import test_web_browser as fake
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), fake.Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{site.server_port}/cookie"
    with store.database() as db:
        one, two = (store.save_project(db, {"name": name, "repo": str(folder), "adapter": "web"})["id"] for name in ("One", "Two"))

    def call(project, operation, **fields):  # Each call is a separate program, as in ADM.
        script = "import json,sys,adm_live;print(json.dumps(adm_live.request('browser',sys.argv[1],sys.argv[2],json.loads(sys.argv[3]))))"
        done = subprocess.run([sys.executable, "-c", script, project, operation, json.dumps(fields)], cwd=ROOT / "worker", capture_output=True, text=True, timeout=120)
        if done.returncode:
            raise ValueError(done.stderr.strip().splitlines()[-1][:300])
        return json.loads(done.stdout)
    title = lambda project, wanted: until(lambda: wanted in [t["title"] for t in call(project, "status")["tabs"]], 20)
    before = helpers()
    view = call(one, "open", url=url)["view"]
    mine = helpers() - before
    check("one helper process starts and outlives the call", len(mine) == 1, processes=len(mine))
    first = title(one, "new")
    call(one, "navigate", url=url)
    check("Chrome runs with its own sandbox and keeps the session", first and title(one, "kept"))
    call(two, "open", url=url)
    check("another project has its own session", title(two, "new"))
    check("both projects share the one helper", helpers() - before == mine)
    mode = live.SOCKET.stat().st_mode & 0o777
    ports = subprocess.run(["/usr/sbin/lsof", "-nP", "-a", "-p", ",".join(map(str, mine)), "-iTCP", "-sTCP:LISTEN"], capture_output=True, text=True).stdout.splitlines()[1:]
    check("the helper listens only on this Mac, with a private socket", not mode & 0o077 and ports and all("127.0.0.1:" in line for line in ports), mode=oct(mode), ports=len(ports))
    with urllib.request.urlopen(view, timeout=10) as stream:
        check("the picture streams", b"image/jpeg" in stream.read(4000).lower() or stream.status == 200)
    try:
        urllib.request.urlopen(view.replace("/video/", "/video/x"), timeout=10)
        check("a wrong address gets no picture", False)
    except urllib.error.HTTPError as error:
        check("a wrong address gets no picture", error.code in (403, 404), code=error.code)
    os.kill(next(iter(mine)), signal.SIGKILL)
    time.sleep(1)
    again = until(lambda: _try(lambda: call(one, "status")["state"]), 20)
    check("a killed helper is replaced by the next call", again and len(helpers() - before) == 1, state=again)
    subprocess.run(["/usr/bin/pkill", "-f", str(store.ROOT / "browser-workspace")])  # Only the browsers of the killed helper.
    call(one, "open", url=url)
    check("the session survives that", title(one, "kept"))
    call(one, "close")
    with store.database() as db:
        store.put_setting(db, "self_update_pending", {"at": time.time()})
    check("the helper ends by itself before an update", until(lambda: not helpers() - before, 30, .5) is not None and not live.SOCKET.exists())
    site.shutdown()


def _try(work):
    with contextlib.suppress(Exception):
        return work()


def part(name, *argv):
    """Another check in its own process, with its whole output kept."""
    with (OUT / f"{name}.log").open("w") as log:
        process = subprocess.Popen(argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, "ADM_OUTSIDE_SANDBOX": "1"})
        for line in process.stdout:
            log.write(line)
            if re.match(r"(PASS|FAIL|NOTE|RESULT)", line):
                print("  ", line.rstrip()[:200], flush=True)
        check(name, process.wait() == 0)


def main():
    if sys.platform != "darwin":
        raise SystemExit("Run this on the Mac.")
    if pathlib.Path(sys.prefix).resolve() != (pathlib.Path.home() / ".adm-mcp").resolve():
        raise SystemExit("Use ADM's own Python: ~/.adm-mcp/bin/python " + sys.argv[0])
    wanted = sys.argv[1:] or ["builds", "helper", "live", "acceptance"]
    OUT.mkdir(exist_ok=True)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    for name in ("builds", "helper"):
        if name in wanted:
            pid = os.fork()  # Each part gets its own empty ADM data, before any ADM module is loaded.
            if pid == 0:
                with tempfile.TemporaryDirectory(prefix="adm-oc-", dir="/tmp", ignore_cleanup_errors=True) as folder:
                    folder = pathlib.Path(folder).resolve()
                    (folder / "s").mkdir(mode=0o700)
                    os.environ.update(ADM_DATA_DIR=str(folder / "s"), ADM_NATIVE_TERMINAL="off")
                    sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "worker/tests")]
                    try:
                        import adm_store
                        assert str(adm_store.ROOT).startswith("/private/tmp/adm-oc-") or str(adm_store.ROOT).startswith("/tmp/adm-oc-")
                        globals()[name](folder)
                    except Exception as error:  # noqa: BLE001 - every failure belongs in the report
                        check(f"{name}: finished", False, error=f"{type(error).__name__}: {str(error)[:300]}")
                    (OUT / f"{name}.json").write_text(json.dumps(results, indent=1))
                os._exit(0)
            os.waitpid(pid, 0)
            results.extend(json.loads((OUT / f"{name}.json").read_text()))
    if "live" in wanted:
        for number in (1, 2, 3):
            part(f"android-{number}", sys.executable, "-u", "scripts/native-live-check.py", str(OUT / f"android-{number}.json"), "android")
        part("ios-and-browser", sys.executable, "-u", "scripts/native-live-check.py", str(OUT / "ios-and-browser.json"), "ios", "browser")
    if "acceptance" in wanted:
        part("acceptance", sys.executable, "-u", "scripts/native-acceptance.py", str(OUT / "acceptance.json"))
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (OUT / "summary.json").write_text(json.dumps({"commit": commit, "finished": time.time(), "passed": all(r["passed"] for r in results), "checks": results}, indent=1))
    print("RESULT", sum(r["passed"] for r in results), "of", len(results), "passed. Claude can read the details in validation/.")
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
