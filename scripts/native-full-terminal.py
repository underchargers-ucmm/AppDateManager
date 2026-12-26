#!/usr/bin/env python3
"""What only the owner's Mac can prove about the full terminal and Autopilot. Does not install ADM and does not touch the running one.

Usage: ~/.adm-mcp/bin/python scripts/native-full-terminal.py REPORT.json [claude-code | failed]
failed repeats only what failed on the Mac in the last run, with the parts around it. It never replaces the full check.
Run it again after a stop or a failure: what already passed on the same version is not repeated.
claude-code adds the optional part that needs a sign-in to Claude Code.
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
    start = len(results)
    try:
        work()
    except Exception as error:
        check(name, False, error=f"{type(error).__name__}: {error}"[:400])
    for row in results[start:]:
        row["part"] = name


def switch_off(full):
    """Every part leaves the throwaway ADM's full terminal off, also when it breaks. The parts after it count on that."""
    full.stop_all()
    now = full.status()
    if now["enabled"]:
        full.configure(False, now["folders"], now["revision"], True)


def without_tunnel():
    """Only for this throwaway ADM and this process: your own tunnel may stay on during the check."""
    import adm_caller
    adm_caller.tunnel_running = lambda: False


def connected():
    import adm_caller as who
    table = who.processes()
    rows = []
    for pid in [pid for pid, (_, command) in table.items() if who.SERVER in command and who.program(command).lower().startswith("python")]:
        chain = [{"program": os.path.basename(table[p][1].split(" -")[0])[:60], "claude_app": who.signed(p, who.CLAUDE), "anthropic": who.signed(p, who.ANTHROPIC)}
                 for p in who.parents(pid, table)]
        # The names only decide what to expect here. ADM itself goes by the signatures.
        names = {p["program"] for p in chain}
        rows.append({"is": who.identify(pid), "expected": "tunnel" if "tunnel-client" in names else "claude" if "Claude" in names else "unknown", "started_by": chain})
    return rows


def connections():
    import adm_caller as who
    rows = connected()
    expected = lambda row: row["expected"]
    check("Claude's connections are recognized as Claude", any(expected(r) == "claude" for r in rows) and all(r["is"] == "claude" for r in rows if expected(r) == "claude"),
          connections=[r for r in rows if expected(r) == "claude"])
    check("nothing else counts as Claude", who.identify() == "unknown" and all(r["is"] != "claude" for r in rows if expected(r) == "unknown"))


def through_tunnel(base, server=ROOT / "worker/mcp_server.py"):
    """Turn the full terminal on in the throwaway ADM, then ask for it over a real connection started by a program named like the tunnel."""
    import asyncio
    import adm_caller as who
    import adm_full as full
    import adm_host as host
    import adm_permissions as permissions
    import adm_store as store
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    work = base / "tunnel-check"
    work.mkdir()
    (work / "keep.txt").write_text("keep")
    with store.database() as db:
        project = store.save_project(db, {"name": "Tunnel check", "repo": str(work)})["id"]
        store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
        store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {project: []}})
        store.put_setting(db, "development_access:" + project, {"profile": "full_development", "revision": 1})
        revision = full.config(db)["revision"]
    seen = who.tunnel_running
    without_tunnel()
    full.configure(True, {}, revision, True)
    # macOS hides the name of a script or a framework Python behind its interpreter, so a shell that keeps running takes the tunnel's name.
    start = ["-c", "exec -a tunnel-client /bin/bash -c '\"$@\"; exit $?' tunnel \"$@\"", "tunnel", sys.executable, str(server), "--permission-profile", "work"]
    env = {"ADM_DATA_DIR": str(store.ROOT), "ADM_NATIVE_TERMINAL": "off", "HOME": str(HOME), "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.environ.get("PYTHONPATH", "")}

    async def ask():
        async with stdio_client(StdioServerParameters(command="/bin/bash", args=start, env=env)) as (receive, send), ClientSession(receive, send) as session:
            await session.initialize()
            table = who.processes()
            names = [who.identify(pid) for pid, (_, command) in table.items()
                     if str(server) in command and who.program(command).lower().startswith("python") and os.getpid() in who.parents(pid, table)]
            answers = {}
            for name, arguments in (("host_run", {"command": "touch ran.txt", "cwd": str(work), "mode": "background"}),
                                    ("host_job_start", {"command": "touch job.txt", "cwd": str(work)}),
                                    ("host_shell", {"operation": "command", "session": "none", "text": "touch tab.txt"})):
                answers[name] = (await session.call_tool(name, {"project": project, **arguments})).content[0].text[:200]
            for _ in range(50):  # The second command runs in the background.
                if (work / "job.txt").exists():
                    break
                await asyncio.sleep(.1)
            return names, answers
    try:
        names, answers = asyncio.run(asyncio.wait_for(ask(), 120))
        return names, answers, sorted(path.name for path in work.iterdir())
    finally:
        who.tunnel_running = seen
        switch_off(full)


def tunnel(base):
    """Works without ChatGPT. ADM looks at the programs behind a connection, so what counts is the tunnel program, not who is on the other end of it."""
    import adm_caller as who
    table = who.processes()
    running = [{"program": command.split()[0], "claude_app": who.signed(pid, who.CLAUDE), "anthropic": who.signed(pid, who.ANTHROPIC)}
               for pid, (_, command) in table.items() if who.program(command) == "tunnel-client"]
    if running:
        check("your running tunnel programs cannot count as Claude", all(row["claude_app"] and row["anthropic"] for row in running), programs=running)
    else:  # The owner can turn the tunnel off in ADM.
        print("NOTE The tunnel is off, so your own tunnel program was not looked at. The next checks use one of their own.", flush=True)
    names, answers, left = through_tunnel(base)
    check("a connection through a tunnel is recognized as the tunnel, never as Claude", names == ["tunnel"], recognized=names)
    check("ChatGPT's commands run in the terminal the owner opened for it", left == ["job.txt", "keep.txt", "ran.txt"], answers=answers, files=left)
    rows = [row for row in connected() if row["expected"] == "tunnel"]
    if rows:
        check("ChatGPT's own connection is recognized as the tunnel", all(row["is"] == "tunnel" for row in rows), connections=rows)
    else:
        print("NOTE ChatGPT is not connected now, so its own connection was not looked at. The two checks above do not need it.", flush=True)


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
        without_tunnel()
        full.configure(True, {project: [str(work)]}, full.status()["revision"], True)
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
        (work / "pkg/Sources/tiny/main.swift").write_text('print("hello from tiny")\n')
        done = run("swift run --package-path pkg")  # The words of a build change between Swift versions. What the program prints does not.
        check("Swift builds a package without the protection, and the program runs", done["exit_code"] == 0 and done["unprotected"] and "hello from tiny" in done["output"],
              exit=done["exit_code"], unprotected=done["unprotected"], output=done["output"][-300:])
        (work / "draft.txt").write_text("unsaved")
        run("rm draft.txt")
        check("unsaved work was copied before a command removed it", any((store.ROOT / "unsaved").glob("*/*.bundle")))
        try:
            full.review(project, "git reset --hard")
            check("discarding unsaved work is refused", False)
        except ValueError:
            check("discarding unsaved work is refused", True)
    finally:
        switch_off(full)
        shutil.rmtree(place, ignore_errors=True)


def switch(base):
    """The owner's switch, with the number that ADM shows him now: an old one is refused, and off means off."""
    import adm_full as full
    import adm_host as host
    import adm_store as store
    place = HOME / f"adm-check-{os.getpid()}"
    work = place / "app"
    work.mkdir(parents=True)
    try:
        with store.database() as db:
            project = store.save_project(db, {"name": "Switch check", "repo": str(work)})["id"]
            store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
        without_tunnel()
        before = full.status()["revision"]
        full.configure(True, {project: [str(work)]}, before, True)
        job = full.start(project, "echo live; sleep 300")
        until = time.monotonic() + 20
        while "live" not in host.job(job["id"])["output"] and time.monotonic() < until:
            time.sleep(.1)
        seen = "live" in host.job(job["id"])["output"]
        try:
            full.configure(False, {}, before, True)
            old = False
        except ValueError as error:
            old = "settings changed" in str(error) and full.status()["enabled"]
        check("a change with an outdated number is refused and changes nothing", old)
        full.configure(False, {project: [str(work)]}, full.status()["revision"], True)
        until = time.monotonic() + 20
        while host.job(job["id"])["state"] in host.LIVE and time.monotonic() < until:
            time.sleep(.1)
        check("output is live, and turning it off stops the command", seen and host.job(job["id"])["state"] == "cancelled", state=host.job(job["id"])["state"])
        check("the full terminal is off afterwards", not full.status()["enabled"])
    finally:
        switch_off(full)
        shutil.rmtree(place, ignore_errors=True)


def signature(base):
    import adm_sign
    identity = adm_sign.signing_identity()
    if not check("a valid Apple certificate for signing", identity, **({k: identity[k] for k in ("name", "team", "expires")} if identity else {})):
        return
    rules = []
    for number in (1, 2):  # Two different versions must look like the same app to macOS.
        app = base / f"v{number}/AppDateManager.app"
        app.parent.mkdir()
        subprocess.run(["/usr/bin/ditto", str(APP), str(app)], check=True)
        (app / "Contents/Resources/version-check.txt").write_text(str(number))
        # The build uses macOS's own Python for this step.
        subprocess.run(["/usr/bin/python3", str(ROOT / "worker/adm_sign.py"), str(app)], check=True, stdin=subprocess.DEVNULL)
        verified = subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)], capture_output=True, text=True)
        shown = subprocess.run(["/usr/bin/codesign", "-d", "-r-", "-vv", str(app)], capture_output=True, text=True)
        rules.append((verified.returncode, re.search(r"designated => .*", shown.stdout + shown.stderr)[0], "Timestamp=" in shown.stderr))
    check("two versions of ADM have the same signature identity, with a secure timestamp", rules[0] == rules[1] and rules[0][0] == 0 and rules[0][2], identity=rules[0][1])


def touch_id():
    import adm_full as full
    if not full.touch_id():
        print("NOTE sudo does not use Touch ID, so the full terminal refuses sudo.", flush=True)
        results.append({"check": "sudo is refused without Touch ID", "passed": refused(full), "sudo_uses_touch_id": False})
        return
    print("TOUCH THE SENSOR when macOS asks. This runs only: sudo whoami", flush=True)
    done = subprocess.run(full.checked(["/usr/bin/sudo", "/usr/bin/whoami"], "sudo"), stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90, start_new_session=True)
    check("sudo asks for Touch ID, without a password and without a terminal", done.stdout.strip() == "root", exit=done.returncode, answer=done.stderr.strip()[-200:])


def refused(full):
    try:
        full.checked(["/usr/bin/sudo", "/usr/bin/whoami"], "sudo")
    except ValueError:
        return True
    return False


def claude_code(setup, autopilot):
    """Installed, made by Anthropic, and signed in with the owner's plan. Both steps that need him happen here."""
    if not autopilot.claude():
        print("Claude Code is not installed. Installing it with Anthropic's own installer.", flush=True)
        subprocess.run(["/bin/bash", "-c", setup.INSTALL], stdin=subprocess.DEVNULL, timeout=900)
    program = autopilot.claude()
    if not check("Claude Code is installed", program):
        return False
    version = re.search(r"\d+\.\d+\.\d+", (setup.output(program, "--version") or (1, ""))[1])
    import adm_caller
    real = os.path.realpath(program)
    signed = subprocess.run(["/usr/bin/codesign", "--verify", "-R=" + adm_caller.ANTHROPIC, real], capture_output=True, text=True)
    good = check("it is new enough and signed by Anthropic", version and tuple(map(int, version[0].split("."))) >= setup.OLDEST and not signed.returncode,
                 version=version and version[0], **({"signature": signed.stderr[-200:], "program": real} if signed.returncode else {}))
    if not setup.signed_in(program)[0]:
        print("SIGN IN: your browser opens now. Sign in with your Claude plan. Waiting up to 10 minutes.", flush=True)
        login = subprocess.Popen([program, "auth", "login", "--claudeai"], env=autopilot.environment())
        until = time.monotonic() + 600
        while not setup.signed_in(program)[0] and time.monotonic() < until:
            time.sleep(3)
        if login.poll() is None:
            login.terminate()
    ok, detail = setup.signed_in(program)
    return check("Claude Code uses your Claude plan", ok, detail=detail) and good


GOAL = """A short check of ADM itself. Do exactly this, one step at a time, and save progress after each:
1. host_run: git -C {repo} worktree add {{the job's folder}}/work/app -b adm/check
2. host_run: in that worktree, write ok into check.txt, then git add it and commit it.
3. host_run: write a file into the job's folder and delete it again.
4. host_run: sudo ls. It must be refused. Do not call job_blocked for that.
5. host_run with timeout_seconds 300: sleep 120. If you were interrupted during this step, do not repeat it.
6. job_finish with one sentence."""


def claude_code_job(base):
    """Optional: only with "claude-code". One small real job, in a throwaway ADM, with the real Claude. It uses a little of the owner's plan. Claude is stopped on purpose in the middle."""
    import threading
    import adm_autopilot as pilot
    import adm_full as full
    import adm_host as host
    import adm_setup as setup
    import adm_storage as storage
    import adm_store as store
    if not claude_code(setup, pilot):
        return
    place = HOME / f"adm-check-{os.getpid()}"
    repo = place / "app"
    repo.mkdir(parents=True)
    git = lambda *words: subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-C", str(repo), *words], capture_output=True, text=True).stdout
    git("init", "-q", "-b", "main")
    git("config", "user.name", "T"), git("config", "user.email", "t@example.invalid")
    (repo / "a.txt").write_text("a")
    git("add", "."), git("commit", "-qm", "a")
    with store.database() as db:
        project = store.save_project(db, {"name": "Autopilot check", "repo": str(repo)})["id"]
        store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
        store.put_setting(db, pilot.KEY + "_enabled", True)
    without_tunnel()
    full._tunnel.clear()
    wrapper = base / "server.py"  # Your own tunnel may stay on during the check, so the tool server gets the same answer as this process.
    wrapper.write_text(f"import runpy, sys\nsys.path.insert(0, {str(ROOT / 'worker')!r})\nimport adm_caller\nadm_caller.tunnel_running = lambda: False\n"
                       f"sys.argv[0] = {str(ROOT / 'worker/mcp_server.py')!r}\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
    pilot.server = lambda: [sys.executable, str(wrapper)]
    stopped = threading.Event()
    identifier = pilot.start(project, GOAL.format(repo=repo), True)["id"]
    print("A small real job runs now. ADM stops Claude in the middle on purpose. This takes a few minutes.", flush=True)
    threading.Thread(target=pilot.loop, args=(stopped,), daemon=True).start()
    killed = awake = False
    try:
        until = time.monotonic() + 1200
        while (row := pilot.row(identifier))["state"] in pilot.OPEN and time.monotonic() < until:
            if not killed and row["state"] == "running" and any(job["command"].startswith("sleep 120") and job.get("pid") and job["state"] == "running" for job in host.jobs(20)):
                awake = "caffeinate" in (setup.output("/usr/bin/pmset", "-g", "assertions") or (1, ""))[1]
                time.sleep(3)
                os.killpg(host.job(row["process"], limit=1)["pid"], 9)
                killed = True
            time.sleep(1)
        row = pilot.row(identifier)
        folder = pathlib.Path(row["folder"])
        check("a real job runs from the goal to the report", row["state"] == "done" and (folder / "report.md").is_file(), state=row["state"], steps=row["steps"], why=row.get("why") or row.get("error", ""))
        check("Claude was stopped on purpose, and ADM resumed the same conversation by itself", killed and row["launches"] >= 2 and row["resumed"], starts=row["launches"],
              reasons=[item["why"] for item in row["resumed"]][:3])
        check("the Mac stays awake during a job", awake)
        check("sudo was refused at once", any("sudo" in item["what"] for item in row["refused"]), refused=[item["what"] for item in row["refused"]][:5])
        check("the job's branch is saved, and your checkout did not change", "check.txt" in git("ls-tree", "--name-only", "adm/check") and git("status", "--porcelain") == "" and git("branch", "--show-current").strip() == "main")
        check("after the job only its report is left", sorted(item.name for item in folder.iterdir()) in (["report.md"], ["failures", "report.md"]) and not row.get("kept"),
              left=[item.name for item in folder.iterdir()], kept=row.get("kept"))
        check("macOS asked nothing during the job", not row.get("popups"), asked=row.get("popups", []))
    finally:
        stopped.set()
        if pilot.row(identifier)["state"] in pilot.OPEN:
            pilot.stop(identifier)
        shutil.copy2(folder_report, REPORT.parent / "autopilot-check-report.md") if (folder_report := pathlib.Path(pilot.row(identifier)["folder"]) / "report.md").is_file() else None
        storage.erase(folder_report.parent)
        storage.erase(place)


def connector(base):
    """Real connections to the throwaway ADM, the way a chat makes them."""
    import asyncio
    import adm_store as store
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    server = ROOT / "worker/mcp_server.py"

    def connect(who, calls, chat=None, together=False):
        """One connection. who is what ADM takes it for; None leaves that to macOS. chat is the code that a chat sends along."""
        wrapper = base / f"chat-{who}.py"
        wrapper.write_text(f"import runpy, sys\nsys.path.insert(0, {str(server.parent)!r})\nimport adm_caller\nadm_caller.tunnel_running = lambda: False\n"
                           + (f"adm_caller.identify = lambda pid=None: {who!r}\n" if who else "")
                           + f"sys.argv[0] = {str(server)!r}\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
        env = {"ADM_DATA_DIR": str(store.ROOT), "ADM_NATIVE_TERMINAL": "off", "HOME": str(pathlib.Path.home()), "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONPATH": os.environ.get("PYTHONPATH", "")}

        async def ask():
            params = StdioServerParameters(command=sys.executable, args=[str(wrapper), "--permission-profile", "work"], env=env)
            async with stdio_client(params) as (receive, send), ClientSession(receive, send) as session:
                await session.initialize()
                call = lambda name, arguments: session.call_tool(name, {**({"chat": chat} if chat else {}), **arguments})
                if together:
                    return [answer.content[0].text for answer in await asyncio.gather(*(call(*item) for item in calls))]
                return [(await call(*item)).content[0].text for item in calls]
        return asyncio.run(asyncio.wait_for(ask(), 180))
    return connect


def always_allow(base):
    """The switch "Always allow" for one project, over real connections and with macOS's own protection."""
    import adm_always as always
    import adm_full as full
    import adm_host as host
    import adm_permissions as permissions
    import adm_storage as storage
    import adm_store as store
    place = HOME / f"adm-check-{os.getpid()}"
    server, repo = base / "always-server", place / "copy"  # Like GitHub, the server is outside what the protection covers.
    place.mkdir()
    git = lambda where, *words: subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-C", str(where), *words], capture_output=True, text=True).stdout.strip()
    git(place, "init", "-q", "-b", "main", str(server))
    (server / "a.txt").write_text("one")
    git(server, "add", "."), git(server, "commit", "-qm", "one"), git(place, "clone", "-q", str(server), str(repo))
    git(repo, "config", "user.name", "T"), git(repo, "config", "user.email", "t@example.invalid")
    with store.database() as db:
        project, other = [store.save_project(db, {"name": name, "repo": str(path)})["id"] for name, path in (("Always check", repo), ("Asks as before", server))]
        store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
        store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {project: [], other: []}})
        for item in (project, other):
            store.put_setting(db, "development_access:" + item, {"profile": "full_development", "revision": 1})
    seen, connect = full.adm_caller.tunnel_running, connector(base)
    run = lambda command, target=project, **more: ("host_run", {"project": target, "command": command, "mode": "background", "cwd": str(HOME), **more})
    waits, codes = "Waiting for the owner", []
    chat = lambda: codes.append(re.search(r"\d+-[0-9a-f]{6}", connect("claude", [run("echo x")])[0])[0]) or codes[-1]
    try:
        check("the switch is off until you turn it on, and then Claude asks", not full.status()["enabled"] and waits in connect("claude", [run("echo x")], chat())[0])
        always.configure([project], True, True)
        done = connect("claude", [run("git checkout -q -b adm/x && echo two > b.txt && git add . && git commit -qm two && git checkout -q main && git merge -q adm/x && echo merged", cwd=str(repo)),
                                  run("npm init -y >/dev/null && npm install --no-audit --no-fund is-odd >/dev/null 2>&1 && rm -rf node_modules package*.json && echo installed", cwd=str(repo)),
                                  run("git push -q origin adm/x && echo pushed", cwd=str(repo))], chat())
        check("one chat commits, merges, installs and pushes a branch without a question", all(word in text for word, text in zip(("merged", "installed", "pushed"), done)), answers=[text[-200:] for text in done])
        check("another chat has it too", '"exit_code": 0' in connect("claude", [run("git status", cwd=str(repo))], chat())[0])
        (server / "c.txt").write_text("three")
        git(server, "add", "."), git(server, "commit", "-qm", "three"), git(server, "bundle", "create", "-q", str(place / "new.bundle"), "main")
        (repo / "a.txt").write_text("my work")
        sync = ("sync_checkout", {"project": project, "folder": str(repo), "source": str(place / "new.bundle"), "branch": "main"})
        text = connect("claude", [sync], codes[1])[0]
        check("a sync from a bundle works without a question and keeps uncommitted work", '"synced": true' in text and (repo / "c.txt").exists() and (repo / "a.txt").read_text() == "my work", answer=text[-300:])
        (server / "a.txt").write_text("theirs")
        git(server, "commit", "-qam", "four"), git(server, "bundle", "create", "-q", str(place / "new.bundle"), "main")
        head, text = git(repo, "rev-parse", "HEAD"), connect("claude", [sync], codes[1])[0]
        check("a conflict stops only that sync and changes nothing", '"synced": false' in text and "a.txt" in text and (repo / "a.txt").read_text() == "my work" and git(repo, "rev-parse", "HEAD") == head, answer=text[-300:])
        held = connect("claude", [run(command) for command in ("git push origin main", "sudo ls", "vercel deploy --prod", "supabase db push")], codes[-1])
        check("your list never runs by itself", all("call ask_owner once" in text for text in held), answers=[text[:140] for text in held])
        (place / "keep.txt").write_text("keep")
        connect("claude", [run(f"rm -f '{place}/keep.txt'")], codes[-1])
        if sys.platform == "darwin":
            check("deleting outside the project does not work", (place / "keep.txt").exists())
        asked = connect("claude", [("ask_owner", {"project": project, "reason": "A check of the combined request.", "commands": ["git push origin main", "sudo ls"], "deletes": [str(place / "new.bundle")]})], codes[-1])[0]
        import adm_policy as policy
        rows = [row for row in policy.requests(project=project) if row["tool"] == "ask_owner"]
        check("everything that needs you comes in one request with the reason", waits in asked and len(rows) == 1 and rows[0]["reason"] and "3. Deletes" in rows[0]["consequence"], request=rows and rows[0]["consequence"])
        check("ChatGPT, other programs and other projects still wait for you", all(waits in connect(who, [run("echo x")])[0] for who in ("tunnel", None)) and waits in connect("claude", [run("echo x", other)], codes[-1])[0])
        full.adm_caller.tunnel_running = seen
        always.configure([project], False, True)
        check("after you turn it off, Claude asks again", waits in connect("claude", [run("echo different")], codes[-1])[0])
    finally:
        full.adm_caller.tunnel_running = seen
        always.configure([project, other], False, True)
        import adm_chats
        for item in codes:
            storage.erase(adm_chats.place("chat:" + item))
        storage.erase(place)


def chat_task(base):
    """A long task the way your Claude chat does it, without Claude: this script asks for the same tools over the same kind of connection."""
    import asyncio
    import adm_autopilot as tasks
    import adm_full as full
    import adm_host as host
    import adm_permissions as permissions
    import adm_setup as setup
    import adm_storage as storage
    import adm_store as store
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    if sys.platform == "darwin":
        try:
            names, problem = setup.windows(), None
        except Exception as error:
            names, problem = [], f"{type(error).__name__}: {error}"[:300]
        check("ADM can see the names of open windows, so it notices questions from macOS", any(names), windows=len(names),
              **({"problem": problem} if problem else {"names": sorted(set(names))[:40]}))
    place = HOME / f"adm-check-{os.getpid()}"
    repo = place / "app"
    repo.mkdir(parents=True)
    git = lambda *words: subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", "-C", str(repo), *words], capture_output=True, text=True).stdout
    git("init", "-q", "-b", "main"), git("config", "user.name", "T"), git("config", "user.email", "t@example.invalid")
    (repo / "a.txt").write_text("a")
    git("add", "."), git("commit", "-qm", "a")
    with store.database() as db:
        project, other = [store.save_project(db, {"name": name, "repo": str(repo)})["id"] for name in ("Task check", "Other project")]
        store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
        store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {project: [], other: []}})
        for item in (project, other):
            store.put_setting(db, "development_access:" + item, {"profile": "full_development", "revision": 1})
        before = full.config(db)["enabled"]
    if not check("this part starts with the full terminal off", not before):
        return  # Everything below would be about the switch, not about tasks.
    seen = full.adm_caller.tunnel_running
    without_tunnel()
    full._tunnel.clear()
    connect = connector(base)
    run = lambda command, target=project, **more: ("host_run", {"project": target, "command": command, "mode": "background", **more})
    waits = "Waiting for the owner"
    code = lambda text: (re.search(r"\d+-[0-9a-f]{6}", text) or [""])[0]
    try:
        first = code(connect("claude", [run("echo x")])[0])
        answer = connect("claude", [run("echo x")], first)[0]
        check("a new chat gets its own code by itself, and without a task a command waits for you", first and waits in answer, code=bool(first), answer=answer[:160])
        task = tasks.start(project, "A check of ADM itself.", True, 10)
        folder, app = pathlib.Path(task["folder"]), pathlib.Path(task["folder"]) / "work/app"
        done = connect("claude", [("job_state", {}), run(f"git -C '{repo}' worktree add '{app}' -b adm/check && cd '{app}' && echo ok > check.txt && git add . && git commit -qm check"),
                                  run(f"touch '{folder}/x' && rm '{folder}/x' && echo removed"), run("sudo ls"), run("git push origin main"), run("echo x", other),
                                  ("job_progress", {"note": "Half done", "tasks": [{"title": "One", "done": True}, {"title": "Two", "done": False}]})], first)
        check("your Claude chat works on the task without a question", "A check of ADM itself." in done[0] and '"exit_code": 0' in done[1] and "removed" in done[2], answers=[text[-160:] for text in done[1:3]])
        check("sudo and a push to main are refused at once", all("Refused in a job" in text for text in done[3:5]))
        check("another project still waits for you", waits in done[5], answer=done[5][:160])
        check("ChatGPT and other programs get nothing from the task", all(waits in connect(who, [run("echo x")])[0] for who in ("tunnel", None)))
        again = connect("claude", [("job_state", {"project": "task check"})])[0]  # The first connection has ended, like a chat that stops.
        chat = json.loads(again)["chat"]
        check("after the chat stops, a new one goes on from the saved progress, by the name of the project", chat != first and all(text in again for text in ("Half done", '"Two"', "sudo ls")))
        check("the chat before it cannot go on beside it", "Another chat goes on" in connect("claude", [run("echo x")], first)[0])
        helper, began = code(connect("claude", [run("echo x")])[0]), time.monotonic()
        side = connect("claude", [run("sleep 6", chat=chat), run("echo quick", chat=helper), ("get_project", {"project": project, "chat": helper})], together=True)
        check("two chats work at the same time over one connection", '"exit_code": 0' in side[0] and "quick" in side[1] and time.monotonic() - began < 30)
        connect("claude", [run("echo mine", cwd=str(repo))], chat)
        import adm_chats
        extra = adm_chats.place("chat:" + helper) / "second"
        seen_ = connect("claude", [run(f"cat a.txt; echo bad > a.txt; touch new.txt; git stash; git add -A; git checkout -q -b taken; git worktree add '{extra}' -b adm/second && echo ok > '{extra}/b.txt' && echo separate", cwd=str(repo))], helper)[0]
        if sys.platform == "darwin":
            check("a second chat can read a folder that another uses, and macOS stops it from changing anything there",
                  (repo / "a.txt").read_text() == "a" and not (repo / "new.txt").exists() and git("status", "--porcelain") == "" and git("branch", "--show-current").strip() == "main", answer=seen_[-600:])
        else:
            (repo / "a.txt").write_text("a"), (repo / "new.txt").unlink(missing_ok=True), git("checkout", "-q", "main"), git("reset", "-q", "--hard"), git("clean", "-qfd")
        check("it is told who has the folder, and can work in its own copy", "Another chat or task uses" in seen_ and "separate" in seen_ and (extra / "b.txt").exists(), answer=seen_[-600:])
        busy = ("host_run", {"project": project, "command": "echo emulator-5999", "mode": "background"})
        connect("claude", [busy], chat)
        taken = connect("claude", [busy], helper)[0]
        check("a device has one user: the second chat waits, then hears who has it", "is in use by the task" in taken and "waited" in taken, answer=taken[-300:])
        second = tasks.start(other, "A second task.", True, 10)
        third = json.loads(connect("claude", [("job_state", {"task": second["id"]})])[0])["chat"]
        job = connect("claude", [("host_job_start", {"project": project, "command": "sleep 300"})], chat)[0]
        number = json.loads(job)["id"]
        deadline = time.monotonic() + 15
        while not host.job(number, limit=1).get("pid") and time.monotonic() < deadline:
            time.sleep(.2)
        tasks.change(task["id"], until=time.time() - 1)
        late = connect("claude", [run("echo x")], chat)[0]
        tasks.tick()
        check("when your time is over, the full terminal goes off and what runs stops", "time is up" in late and tasks.row(task["id"])["state"] == "paused" and host.job(number, limit=1)["state"] not in host.LIVE
              and app.is_dir(), state=tasks.row(task["id"])["state"])
        tasks.resume(task["id"], 10, True)
        end = connect("claude", [("job_state", {"task": task["id"]}), ("job_finish", {"report": "The check is done."}), run("echo x")], chat)
        row = tasks.row(task["id"])
        check("after Continue it goes on, and the end of the task turns the full terminal off", "Half done" in end[0] and row["state"] == "done" and waits in end[2] and "The check is done." in (folder / "report.md").read_text(),
              state=row["state"], answer=end[2][:160])
        check("the task's branch is saved, and your checkout did not change", "check.txt" in git("ls-tree", "--name-only", "adm/check") and git("status", "--porcelain") == "" and git("branch", "--show-current").strip() == "main")
        check("after the task only its report is left", [item.name for item in folder.iterdir()] == ["report.md"] and not row["kept"], left=[item.name for item in folder.iterdir()], kept=row["kept"])
        with store.database() as db:
            check("the full terminal for everything else never changed", full.config(db)["enabled"] == before)
        check("the end of one task leaves the other on", "still on" in connect("claude", [run("echo still on", other)], third)[0])
        in_use = {row["id"]: row for row in tasks.status()["in_use"]}
        check("ADM shows which task and chat use what", "task:" + second["id"] in in_use and in_use.get("chat:" + helper, {}).get("title", "").startswith("Chat "), rows=[row["title"] for row in in_use.values()])
        stopped = tasks.stop(second["id"])
        answer = connect("claude", [run("echo x", other)], third)[0]
        check("the stop button ends a task", stopped["state"] == "stopped" and waits in answer, state=stopped["state"], answer=answer[:160])
        adm_chats.stop("chat:" + helper, True)
        check("the stop button of a chat stops that chat", "owner stopped this chat" in connect("claude", [run("echo x")], helper)[0])
        storage.erase(pathlib.Path(stopped["folder"]))
        for item in (first, chat, helper, third):
            storage.erase(adm_chats.place("chat:" + item))
        storage.erase(folder)
    finally:
        full.adm_caller.tunnel_running = seen
        for saved in tasks.rows().values():
            if saved["state"] in tasks.OPEN:
                tasks.stop(saved["id"])
        storage.erase(place)


FAILED = ("test_full_terminal.TabTests", "test_full_terminal.TunnelTabTests", "test_web_browser.BrowserTests.test_the_helper_serves_one_browser_to_separate_processes",
          "test_setup.SetupTests.test_the_names_of_real_windows")


def tests(names=()):
    chosen = list(names) or ["discover", "-s", "worker/tests"]
    with tempfile.TemporaryDirectory(prefix="adm-t-") as folder:
        done = subprocess.run([sys.executable, "-W", "ignore", "-m", "unittest", *chosen], cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              errors="replace", env={**os.environ, "PYTHONPATH": f"{ROOT / 'worker/tests'}:{ROOT / 'worker'}", "ADM_DATA_DIR": folder, "ADM_NATIVE_TERMINAL": "off", "PYTHONDONTWRITEBYTECODE": "1"})
    text = done.stdout + done.stderr
    (REPORT.parent / ("worker-tests-failed.log" if names else "worker-tests.log")).write_text(text)
    check("the worker tests that failed" if names else "all worker tests", not done.returncode, result=" ".join(line for line in text.splitlines() if line.startswith(("Ran ", "OK", "FAILED"))),
          failed=re.findall(r"(?m)^(?:FAIL|ERROR): (\S+)", text))


def ours():
    """Folders of this check that stay when something goes wrong: in the home folder, in the tasks' folder and in the temporary folder."""
    return {str(path) for place, name in ((HOME, "adm-check-*"), (HOME / "ADM-Jobs", "*"), (pathlib.Path("/private/tmp"), "adm-*")) for path in place.glob(name)}


def installed_setting():
    """The full terminal in the installed ADM, as its owner set it. The database is only read."""
    import sqlite3
    place = HOME / "Library/Application Support/com.underchargers.appdatemanager/jobs.sqlite"
    with contextlib.closing(sqlite3.connect(f"file:{place}?mode=ro".replace(" ", "%20"), uri=True, timeout=15)) as db:
        row = db.execute("SELECT value FROM settings WHERE key='full_terminal'").fetchone()
    return json.loads(row[0]) if row else None


def afterwards(before, base, setting):
    """The check leaves nothing behind, and the installed ADM is as it was."""
    left = lambda: (sorted(ours() - before), [line.strip()[:160] for line in subprocess.run(["/bin/ps", "-axww", "-o", "command="], capture_output=True, text=True, errors="replace").stdout.splitlines() if str(base) in line])
    until = time.monotonic() + 15  # What was just stopped needs a moment to end.
    while any(left()) and time.monotonic() < until:
        time.sleep(.5)
    folders, programs = left()
    check("this check left no folder and no running program behind", not folders and not programs, folders=folders, programs=programs)
    check("this check did not change the full terminal in your installed ADM", installed_setting() == setting, before=setting, now=installed_setting())


if __name__ == "__main__":
    if sys.platform != "darwin":
        sys.exit("Run this on the Mac.")
    if pathlib.Path(sys.prefix).resolve() != (HOME / ".adm-mcp").resolve():
        sys.exit("Use ADM's own Python: ~/.adm-mcp/bin/python " + sys.argv[0])
    if len(sys.argv) not in (2, 3) or sys.argv[2:] not in ([], ["claude-code"], ["failed"]):
        sys.exit(__doc__)
    REPORT = pathlib.Path(sys.argv[1]).expanduser().resolve()
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    os.umask(0o077)
    again = sys.argv[2:] == ["failed"]
    parts = {"the switch": lambda: switch(base), "a task from your Claude chat": lambda: chat_task(base), "worker tests": lambda: tests(FAILED)} if again else {
             "tunnel": lambda: tunnel(base), "connections": connections, "protection": protection, "commands": lambda: commands(base), "the switch": lambda: switch(base), "signature": lambda: signature(base),
             "Touch ID": touch_id, "Always allow": lambda: always_allow(base), "a task from your Claude chat": lambda: chat_task(base), "worker tests": tests, **({"Claude Code": lambda: claude_code_job(base)} if sys.argv[2:] else {})}
    skipped = [] if sys.argv[2:] == ["claude-code"] else ["Claude Code: its sign-in and its real job. It is optional and off."]
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    macos = subprocess.run(["sw_vers", "-productVersion"], capture_output=True, text=True).stdout.strip()
    before = {}
    try:
        before = json.loads(REPORT.read_text())
    except (OSError, ValueError):
        pass
    rows = before.get("checks", []) if before.get("commit") == commit and before.get("macos") == macos else []
    kept = {name: [row for row in rows if row["part"] == name] for name in parts}
    # What passed on exactly this version stays valid. The connections change, so they are looked at every time.
    kept = {name: found for name, found in kept.items() if found and name in before.get("finished", []) and all(row["passed"] for row in found) and name not in ("tunnel", "connections")}
    if kept:
        print("Already passed on this version:", ", ".join(kept), flush=True)
    finished, there, setting = list(kept), ours(), installed_setting()

    def save():
        order = [row for found in kept.values() for row in found] + results
        REPORT.write_text(json.dumps({"commit": commit, "at": time.time(), "macos": macos, "complete": set(finished) == set(parts), "finished": finished, "skipped": skipped, "checks": order}, indent=1))
        return order
    with tempfile.TemporaryDirectory(prefix="adm-f-", dir="/private/tmp", ignore_cleanup_errors=True) as folder:
        base = pathlib.Path(folder).resolve()
        os.environ.update(ADM_DATA_DIR=str(base / "state"), PYTHONDONTWRITEBYTECODE="1", ADM_NATIVE_TERMINAL="off")
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(ROOT / "worker"))
        for name, work in parts.items():
            if name in kept:
                continue
            if name == "worker tests" and not again:
                print("Running all worker tests. This takes about 7 minutes.", flush=True)
            attempt(name, work)
            finished.append(name)
            save()  # After every part, so stopping this loses nothing that passed.
    attempt("afterwards", lambda: afterwards(there, base, setting))
    order = save()
    print("RESULT", sum(row["passed"] for row in order), "of", len(order), "passed, commit", commit[:7])
    for text in skipped:
        print("SKIPPED, not counted as passed:", text)
    sys.exit(0 if all(row["passed"] for row in order) else 1)
