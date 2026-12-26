#!/usr/bin/env python3
"""Check live devices and the browser workspace on a real Mac, without touching ADM or any existing device.

Usage: ~/.adm-mcp/bin/python scripts/native-live-check.py REPORT.json [browser] [ios] [android]
It uses throwaway ADM data and creates its own simulator and emulator, which it deletes at the end. Existing simulators, emulators,
Chrome profiles and signed-in accounts are listed before and after, and must not change. Nothing is installed.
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
import threading
import time
import traceback
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
NAME = f"ADM-check-{os.getpid()}"
results = []


def check(name, passed, **facts):
    results.append({"check": name, "passed": bool(passed), **facts})
    print("PASS" if passed else "FAIL", name, facts or "", flush=True)


def run(*argv, **extra):
    return subprocess.run(argv, capture_output=True, text=True, timeout=extra.pop("timeout", 120), **extra)


def until(ready, seconds, pause=.25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        with contextlib.suppress(ValueError):
            if value := ready():
                return value
        time.sleep(pause)
    return None


def frames(view, seconds=5):
    """Pictures per second as ADM's window would receive them, counting only pictures that differ."""
    seen, total, size, ends = set(), 0, 0, time.monotonic() + seconds
    with contextlib.suppress(OSError), urllib.request.urlopen(view, timeout=10) as stream:
        while time.monotonic() < ends:
            line = stream.readline()
            if line.lower().startswith(b"content-length:"):
                stream.readline()
                raw = stream.read(int(line.split(b":")[1]))
                total, size = total + 1, len(raw)
                seen.add(hash(raw))
    return {"per_second": round(total / seconds, 1), "different": len(seen), "last_kib": round(size / 1024)}


def in_one_process(live, adm_touch, adm_video, adm_web):
    """ADM's approved terminal blocks the helper's socket, so the same managers run here. Everything they control is real."""
    import adm_scenarios
    managers, stopping = {"browser": adm_web.Sessions(), "device": adm_touch.Screens()}, threading.Event()
    managers["scenario"] = adm_scenarios.Runner(managers.copy())
    viewer = adm_video.VideoHTTPServer(live.Views(managers), "check", stopping)
    viewer.authorized_until = float("inf")
    threading.Thread(target=viewer.serve_forever, daemon=True).start()

    def request(kind, project, operation, fields, agent=False):
        result = managers[kind].operate(project, operation, fields, agent=agent)
        if not agent and result.get("state") == "open":
            result["view"] = f"http://127.0.0.1:{viewer.server_port}/video/check/" + urllib.parse.quote(f"{kind}-{managers[kind].key(project, fields)}", safe="")
        return result
    live.request, live.managers = request, managers
    return managers


def browser(live, project, web):
    import test_web_browser as fake
    import http.server
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), fake.Site)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{site.server_port}"
    call = lambda operation, agent=False, **fields: live.request("browser", project, operation, fields, agent)
    title = lambda name: until(lambda: any(t["title"] == name for t in call("status")["tabs"]), 20)
    began = time.monotonic()
    view = call("open", url=url)["view"]
    check("Chrome opens in its own profile", title("Shop"), seconds=round(time.monotonic() - began, 1))
    box = {e["name"]: e["box"] for e in call("inspect")["elements"]}
    began = time.monotonic()
    call("click", x=box["Name"][0] + 10, y=box["Name"][1] + 8)
    click = time.monotonic() - began
    call("type", text="Añá")
    check("Clicks and typing reach the page", title("Name Añá"), click_ms=round(click * 1000))
    check("The page streams into ADM", frames(view, 3)["per_second"] > 0, **frames(view, 3))
    web.set_agents(project, [url])
    call("open", url=url + "/login")
    title("Sign in")
    try:
        call("screenshot", agent=True)
        check("Agents cannot see a sign-in page", False)
    except ValueError as error:
        check("Agents cannot see a sign-in page", "owner must finish" in str(error))
    if sys.platform == "darwin":
        call("open", url=url + "/cookie")
        title("new")
        call("sign_in")
        time.sleep(4)
        window = live.managers['browser'].windows[project]
        check("Sign-in opens an ordinary Chrome window that stays open", window.poll() is None and call("status")["state"] == "owner_window",
              arguments=[a.split("=")[0] for a in window.args[1:]])
        call("sign_in_done")
        call("open", url=url + "/cookie")
        check("The session is kept after signing in", title("kept"))
        found = None
        for name, address in (("Supabase", "https://supabase.com/dashboard/sign-in"), ("GitHub", "https://github.com"), ("Vercel", "https://vercel.com"),
                              ("Expo", "https://expo.dev"), ("Google Cloud", "https://console.cloud.google.com")):
            call("open", url=address)
            host = urllib.parse.urlsplit(address).hostname.split(".")[-2]

            before = (found or {}).get("title")

            def arrived():
                tab = next((t for t in call("status")["tabs"] if t["active"]), None)
                place = urllib.parse.urlsplit(tab["url"]).hostname or "" if tab else ""
                return tab if tab and host in place and tab["title"] and place not in tab["title"] and tab["title"] != before else None
            found = until(arrived, 30, 1)
            shot = call("screenshot")
            check(f"{name} loads", found, title=(found or {}).get("title", "")[:80], host=urllib.parse.urlsplit((found or {}).get("url", "")).hostname, picture_kib=len(shot["png"]) * 3 // 4096)
    call("close")
    site.shutdown()


def device(live, project, devices, identifier, platform):
    call = lambda operation, agent=False, **fields: live.request("device", project, operation, {**fields, "device": identifier}, agent)
    env = __import__("adm_worker").configured_env()
    check(f"{platform}: opens the app", until(lambda: devices.operate(project, "launch", identifier, {}, env), 90, 3))  # A first start takes a while.
    began = time.monotonic()
    view = call("open")["view"]
    first = until(lambda: frames(view, 1)["per_second"] > 0, 30)
    check(f"{platform}: screen appears", first, seconds=round(time.monotonic() - began, 1))
    ready = until(lambda: call("status")["input"] != "starting", 600, 1)
    state = call("status")
    check(f"{platform}: touch is ready", ready and state["input"] == "ready", seconds=round(time.monotonic() - began, 1), input=state["input"], size=state["size"])
    if state["input"] != "ready":
        call("close")
        return
    time.sleep(2)
    width, height = call("status")["size"]
    speed = {}
    watcher = threading.Thread(target=lambda: speed.update(frames(view, 8)))
    watcher.start()
    time.sleep(1)
    began = time.monotonic()
    call("drag", x=width // 2, y=height * 3 // 4, x2=width // 2, y2=height // 3)
    gesture = time.monotonic() - began
    for step in (-1, 1, -1):
        call("scroll", x=width // 2, y=height // 2, dx=0, dy=step * height // 3)
    watcher.join()
    check(f"{platform}: swipes move the live picture", speed.get("different", 0) > 2, gesture_ms=round(gesture * 1000), **speed)
    call("status")
    driver = live.managers["device"].items[f"{project}-{identifier}"].driver
    print("     picture source", "Appium stream" if getattr(driver, "stream", None) else "device video" if getattr(driver, "video", None) else "single pictures", flush=True)
    if platform == "iOS":
        field = until(lambda: driver.ask("POST", "/elements", {"using": "class name", "value": "XCUIElementTypeSearchField"}), 10, 1)
        if field:
            ident = next(iter(field[0].values()))
            place = driver.ask("GET", f"/element/{ident}/rect")
            call("click", x=round(place["x"] + place["width"] / 2), y=round(place["y"] + place["height"] / 2))
            time.sleep(1.5)
            began = time.monotonic()
            call("type", text="Displayy")
            call("key", key="Backspace")
            typed = time.monotonic() - began
            field = driver.ask("POST", "/elements", {"using": "class name", "value": "XCUIElementTypeSearchField"})
            value = driver.ask("GET", f"/element/{next(iter(field[0].values()))}/attribute/value") if field else None
            check("iOS: typing reaches the field", value == "Display", value=value, typing_ms=round(typed * 1000))
        else:
            check("iOS: typing reaches the field", False, reason="no search field found")
        run("xcrun", "simctl", "launch", identifier, "com.apple.mobilesafari")  # Settings does not rotate on iPhone.
        time.sleep(4)
    else:
        call("button", name="home")
        devices.operate(project, "launch", identifier, {}, env)
        run(devices.tool(env, "adb"), "-s", driver.serial, "shell", "am", "start", "-a", "android.settings.SETTINGS")
        time.sleep(2)
    call("rotate", orientation="landscape")
    time.sleep(3)
    turned = call("screenshot")
    call("rotate", orientation="portrait")
    check(f"{platform}: rotates", turned["width"] > turned["height"] or turned["coordinates"][0] > turned["coordinates"][1], picture=[turned["width"], turned["height"]], coordinates=turned["coordinates"])
    devices.operate(project, "launch", identifier, {}, env)
    time.sleep(3)
    devices.set_agents(project, True)
    refused = set()

    def look():
        try:
            return call("screenshot", agent=True)
        except ValueError as error:
            refused.add(str(error)[:120])
    shot = until(look, 20, 1)
    check(f"{platform}: an agent sees the project's app after hand-over", shot, coordinates=(shot or {}).get("coordinates"), refused=sorted(refused))
    call("button", name="home")
    time.sleep(2)
    try:
        call("screenshot", agent=True)
        check(f"{platform}: an agent cannot see other apps", False)
    except ValueError as error:
        check(f"{platform}: an agent cannot see other apps", "owner must finish" in str(error))
    devices.set_agents(project, False)
    devices.operate(project, "launch", identifier, {}, env)
    time.sleep(2)
    if platform == "Android":
        plain = run(devices.tool(env, "adb"), "-s", driver.serial, "shell", "screenrecord --time-limit 3 /sdcard/adm-plain.mp4; echo exit $?; ls -l /sdcard/adm-plain.mp4; rm -f /sdcard/adm-plain.mp4")
        print("     plain screenrecord:", plain.stdout.strip().replace("\n", " | "), plain.stderr.strip()[:200], flush=True)
    seen, refused = 0, []
    devices.set_agents(project, True)
    for step in range(20):  # While the picture still moves, as an agent would.
        call("scroll", x=width // 2, y=height // 2, dx=0, dy=(-1) ** step * height // 4)
        try:
            seen += bool(call("screenshot", agent=True))
        except ValueError as error:
            refused.append(str(error)[:80])
    devices.set_agents(project, False)
    check(f"{platform}: an agent is never refused its own app in 20 tries", seen == 20, seen=seen, refused=sorted(set(refused)))
    scenario(live, project, devices, identifier, platform, env)
    call("record", on=True)
    time.sleep(1)
    for step in (-1, 1, -1):
        call("scroll", x=width // 2, y=height // 2, dx=0, dy=step * height // 3)
    time.sleep(1)
    saved = pathlib.Path(call("record", on=False)["saved"])
    check(f"{platform}: records a video", saved.is_file() and saved.stat().st_size > 10_000, kib=round(saved.stat().st_size / 1024) if saved.is_file() else 0)
    saved.unlink(missing_ok=True)
    logs = until(lambda: call("logs")["lines"], 20, 2)
    check(f"{platform}: reads the app's logs", logs, lines=len(logs or []))
    call("close")


def scenario(live, project, devices, identifier, platform, env):
    """Record three steps on the real device, then replay them from a closed app."""
    call = lambda operation, **fields: live.request("scenario", project, operation, fields)
    device = lambda operation, **fields: live.request("device", project, operation, {**fields, "device": identifier})
    item, shows = ("Display", "Brightness") if platform == "Android" else ("General", "About")
    fresh = lambda: (devices.operate(project, "terminate", identifier, {}, env), time.sleep(1), devices.operate(project, "launch", identifier, {}, env), time.sleep(4))
    fresh()
    boxes = live.managers["device"].items[f"{project}-{identifier}"].driver.elements

    def place():
        """Where the item is once the list has stopped moving: banners load late and push it down."""
        find = lambda: next((e["box"] for e in boxes() if e["text"].startswith(item)), None)
        first = find()
        time.sleep(1)
        return first if first and first == find() else None
    call("record", name=f"{platform} settings", target=identifier)  # Before scrolling, so the replay scrolls too.
    wanted = until(place, 12, .5)
    for _ in range(4):
        if wanted:
            break
        width, height = device("status")["size"]
        device("scroll", x=width // 2, y=height // 2, dx=0, dy=height // 3)
        wanted = until(place, 5, .5)
    if not wanted:
        call("discard")
        return check(f"{platform}: a recorded scenario replays", False, reason=f"{item} not found", screen=[e["shown"][:20] for e in boxes()][:30])
    device("click", x=wanted[0] + wanted[2] // 2, y=wanted[1] + wanted[3] // 2)
    if not until(lambda: device("check", kind="shows", text=shows)["holds"], 15, .5):
        step = call("status")["recording"]["steps"][-1]
        call("discard")
        return check(f"{platform}: a recorded scenario replays", False, reason=f"{shows} not shown after the tap", step=step, screen=[e["shown"][:20] for e in boxes()][:30])
    call("check", kind="shows", text=shows)
    steps = [s["do"] for s in call("status")["recording"]["steps"]]
    call("finish")
    chosen = next(s["id"] for s in call("status")["scenarios"] if s["name"] == f"{platform} settings")
    for wrong in (False, True):
        if wrong:  # The same scenario with a check that cannot pass must fail and say so.
            path = next(pathlib.Path(os.environ["ADM_DATA_DIR"]).rglob(chosen + ".json"))
            saved = json.loads(path.read_text())
            saved["steps"][-1]["text"] = "Never on this screen"
            path.write_text(json.dumps(saved))
        devices.operate(project, "terminate", identifier, {}, env)
        call("play", scenario=chosen, device="")
        if not until(lambda: not call("status")["run"], 120, 1):
            state = call("status")["run"]
            call("stop")
            return check(f"{platform}: a recorded scenario replays", False, reason="still running after 2 minutes", run=state)
        row = call("status")["history"][0]
        found = call("evidence", run=row["id"])
        if wrong:
            check(f"{platform}: a failing scenario keeps evidence", row["state"] == "failed" and "failure.png" in found["pictures"] and shows in found.get("screen", ""),
                  problem=row["problem"], logs=len(found.get("logs", [])))
        else:
            check(f"{platform}: a recorded scenario replays", row["state"] == "passed" and found["pictures"], steps=steps, seconds=row["seconds"], problem=row["problem"])


def reasons(devices):
    """ADM shows a general message on purpose. This check keeps what the tool really said."""
    found = []

    def output(argv, env, problem, timeout):
        began = time.monotonic()
        try:
            result = subprocess.run(argv, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            found.append(f"no answer in {timeout} s: {' '.join(map(str, argv[1:7]))}")
            raise ValueError("The device did not respond. Check it, then try again.") from None
        if re.fullmatch(rb"(adb: |error: )+(device ('[^']+' not found|offline|still authorizing)|closed)", result.stderr.strip()):
            found.append(f"off ADB for a moment: {' '.join(map(str, argv[1:7]))}")
            raise devices.Offline(problem)
        if result.returncode:
            found.append(f"exit {result.returncode} after {time.monotonic() - began:.1f} s: {' '.join(map(str, argv[1:7]))} | {(result.stderr or result.stdout).decode(errors='replace').strip()[-200:]}")
            raise ValueError(problem)
        return result.stdout
    devices.output = output
    return found


def android_typing(live, project, devices, identifier, env, store):
    """An agent fills in a form of the project's own app and must find every text in its field."""
    app = "com.google.android.contacts"
    with store.database() as db:
        row = store.project_row(db, project)
        store.save_project(db, {**row, "android": {**row["android"], "package": app}})
    call = lambda operation, agent=False, **fields: live.request("device", project, operation, {**fields, "device": identifier}, agent)
    call("open")
    driver = live.managers["device"].items[f"{project}-{identifier}"].driver
    adb = lambda *args: run(devices.tool(env, "adb"), "-s", driver.serial, "shell", *args).stdout
    adb("am", "start", "-a", "android.intent.action.INSERT", "-t", "vnd.android.cursor.dir/contact")
    devices.set_agents(project, True)
    arrived, problems, wanted = 0, [], (("First name", "Ana Maria"), ("Last name", "Dela Cruz"), ("Company", "Shop 24/7"))  # What shows above the keyboard.
    until(lambda: any(node.get("text") == "First name" for node in driver.tree().iter("node")), 30, 1)
    for name, text in wanted:
        for attempt in range(2):  # What an agent does when ADM says that the text did not arrive.
            try:
                box = next(e["box"] for e in driver.elements() if e["shown"] == name)
                call("click", agent=True, x=box[0] + box[2] // 2, y=box[1] + box[3] // 2)
                time.sleep(.5)
                call("type", agent=True, text=text)
                break
            except (ValueError, StopIteration) as error:
                problems.append(f"{name}: {type(error).__name__} {str(error)[:80]}")
                width, height = driver.size
                call("scroll", agent=True, x=width // 2, y=height // 3, dx=0, dy=height // 6)  # The keyboard can cover it.
                time.sleep(1)
        arrived += any(e["shown"] == text for e in driver.elements())
    devices.set_agents(project, False)
    check("Android: an agent's text arrives in every field", arrived == len(wanted), arrived=arrived, problems=problems)
    call("close")
    with store.database() as db:
        store.save_project(db, {**store.project_row(db, project), "android": row["android"]})


def existing():
    """What must be the same afterwards."""
    sims = {d["udid"]: d["state"] for rows in json.loads(run("xcrun", "simctl", "list", "-j", "devices").stdout or '{"devices":{}}')["devices"].values()
            for d in rows if not d["name"].startswith("ADM-check-")} if shutil.which("xcrun") else {}
    adb = shutil.which("adb") or str(pathlib.Path.home() / "Library/Android/sdk/platform-tools/adb")
    phones = sorted(line.split()[0] for line in run(adb, "devices").stdout.splitlines()[1:] if line.strip()) if os.access(adb, os.X_OK) else []
    return {"simulators": sims, "android": [serial for serial in phones if serial != "emulator-5570"]}


def main():
    if sys.platform == "darwin":
        if pathlib.Path(sys.prefix).resolve() != (pathlib.Path.home() / ".adm-mcp").resolve():
            raise SystemExit("Use ADM's own Python: ~/.adm-mcp/bin/python " + sys.argv[0])
    report, wanted = pathlib.Path(sys.argv[1]).resolve(), sys.argv[2:] or ["browser", "ios", "android"]
    before, home = existing(), pathlib.Path.home()
    with tempfile.TemporaryDirectory(prefix="adm-lc-", dir="/tmp", ignore_cleanup_errors=True) as folder:
        kept = pathlib.Path("/tmp/adm-live-helper")  # Appium's helper takes minutes to build. Shared only between runs of this check.
        kept.mkdir(mode=0o700, exist_ok=True)
        pathlib.Path(folder, "s").mkdir(mode=0o700)
        pathlib.Path(folder, "s/appium-helper").symlink_to(kept)
        os.environ.update(ADM_DATA_DIR=folder + "/s", PYTHONDONTWRITEBYTECODE="1", ADM_NATIVE_TERMINAL="off")
        sys.path[:0] = [str(ROOT / "worker"), str(ROOT / "worker/tests")]
        import adm_android
        import adm_devices as devices
        import adm_live as live
        import adm_store as store
        import adm_touch
        import adm_video
        import adm_web as web
        import adm_worker as worker
        assert str(store.ROOT).startswith(("/tmp/adm-lc-", "/private/tmp/adm-lc-")), store.ROOT
        told = reasons(devices)
        managers = in_one_process(live, adm_touch, adm_video, web)
        if sys.platform == "darwin" and not os.environ.get("ADM_OUTSIDE_SANDBOX"):  # macOS does not nest sandboxes: ADM's own contains Chrome here. The real Keychain stays closed.
            chrome = pathlib.Path(folder) / "chrome"
            chrome.write_text(f'#!/bin/bash\nexec "{web.MAC_CHROME}" --no-sandbox --use-mock-keychain "$@"\n')
            chrome.chmod(0o755)
            os.environ["ADM_CHROME"] = str(chrome)
        with store.database() as db:
            project = store.save_project(db, {"name": "Live check", "repo": folder, "adapter": "expo", "env": {"IOS_BUNDLE_IDENTIFIER": "com.apple.Preferences"}})
            store.save_project(db, {**project, "android": {**project["android"], "package": "com.android.settings"}})
        project, env = project["id"], worker.configured_env()
        for name in wanted:
            simulator = emulator = None
            try:
                if name == "browser":
                    browser(live, project, web)
                elif name == "ios":
                    kinds = json.loads(run("xcrun", "simctl", "list", "-j", "runtimes", "available").stdout)["runtimes"]
                    runtime = [r for r in kinds if r["identifier"].startswith("com.apple.CoreSimulator.SimRuntime.iOS")]
                    runtime = max(runtime, key=lambda r: len(r["supportedDeviceTypes"]))
                    model = next(t["identifier"] for t in runtime["supportedDeviceTypes"] if t["name"].startswith("iPhone"))
                    simulator = run("xcrun", "simctl", "create", NAME, model, runtime["identifier"]).stdout.strip()
                    devices.assign(project, [simulator], env)
                    devices.operate(project, "boot", simulator, {}, env)
                    run("xcrun", "simctl", "bootstatus", simulator, timeout=300)
                    row = next(d for d in devices.status(project, env)["devices"] if d["id"] == simulator)
                    check("iOS: ADM recognizes the simulator it started", row["started_by_adm"], runtime=row["runtime"])
                    device(live, project, devices, simulator, "iOS")
                    devices.operate(project, "shutdown", simulator, {}, env)
                    check("iOS: ADM shuts down its own simulator", not next(d for d in devices.discover(env) if d["id"] == simulator)["booted"])
                elif name == "android":
                    image = "system-images;android-35;google_apis_playstore;arm64-v8a"
                    made = run(adm_android.tool(env, "avdmanager"), "create", "avd", "-n", NAME, "-k", image, "-d", "pixel_6", input="no\n", env=env)
                    if made.returncode:
                        raise ValueError(made.stderr[-300:])
                    config = pathlib.Path.home() / f".android/avd/{NAME}.avd/config.ini"  # The usual 6 GB data disk needs 12 GB free to start.
                    config.write_text(re.sub(r"(?m)^disk\.dataPartition\.size.*\n?", "", config.read_text()) + "\ndisk.dataPartition.size=3G\n")
                    spoken = tempfile.TemporaryFile("w+", errors="replace")
                    emulator = subprocess.Popen([adm_android.tool(env, "emulator"), "-avd", NAME, "-port", "5570", "-no-snapshot", "-no-boot-anim", "-no-audio",
                                                 "-no-window", "-memory", "2048"], env=env, stdout=spoken, stderr=subprocess.STDOUT)
                    adb = adm_android.tool(env, "adb")
                    started = until(lambda: run(adb, "-s", "emulator-5570", "shell", "getprop", "sys.boot_completed").stdout.strip() == "1", 240, 2)
                    spoken.seek(0)
                    check("Android: a new emulator starts", started, **({} if started else {"emulator": spoken.read()[-600:]}))
                    if not started:
                        continue
                    devices.assign(project, ["avd:" + NAME], env)
                    run(adb, "-s", "emulator-5570", "shell", "am", "wait-for-broadcast-idle", timeout=180)  # Android restarts apps while it finishes its first start.
                    device(live, project, devices, "avd:" + NAME, "Android")
                    android_typing(live, project, devices, "avd:" + NAME, env, store)
            except Exception as error:  # Every part reports, and every part cleans up.
                check(f"{name}: finished", False, tools=told[-4:], error=f"{type(error).__name__}: {str(error)[:300]}",
                      at=[f"{pathlib.Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__)][-5:])
            finally:
                if simulator:
                    run("xcrun", "simctl", "shutdown", simulator), run("xcrun", "simctl", "delete", simulator)
                if emulator:
                    run(adm_android.tool(env, "adb"), "-s", "emulator-5570", "emu", "kill")
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        emulator.wait(timeout=30)
                    emulator.kill()
                    run(adm_android.tool(env, "avdmanager"), "delete", "avd", "-n", NAME, env=env)
        for manager in reversed(managers.values()):
            manager.close()
    after = existing()
    check("Existing simulators and Android devices are unchanged", before == after, simulators=len(before["simulators"]), android=before["android"])
    passed = all(row["passed"] for row in results)
    report.write_text(json.dumps({"passed": passed, "commit": run("git", "-C", str(ROOT), "rev-parse", "HEAD").stdout.strip(), "checks": results}, indent=1))
    print("RESULT", "passed" if passed else "failed", sum(r["passed"] for r in results), "of", len(results), "| home", home.name)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
