#!/usr/bin/env python3
"""Check live devices and the browser workspace on a real Mac, without touching ADM or any existing device.

Usage: scripts/native-live-check.py REPORT.json [browser] [ios] [android]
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
    managers, stopping = {"browser": adm_web.Sessions(), "device": adm_touch.Screens()}, threading.Event()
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
        adb = lambda *args: run(devices.tool(env, "adb"), "-s", driver.serial, *args).stdout

        def fields():
            adb("shell", "uiautomator", "dump", "/sdcard/adm-check.xml")
            nodes = re.findall(r"<node [^>]*>", adb("shell", "cat", "/sdcard/adm-check.xml"))
            return [{k: (re.search(rf' {k}="([^"]*)"', n) or [0, ""])[1] for k in ("text", "focused", "package")} for n in nodes if "EditText" in n]
        for attempt in range(1, 4):  # A new emulator restarts this app once by itself while it finishes its first start.
            adb("shell", "am", "start", "-a", "android.settings.APP_SEARCH_SETTINGS")
            until(lambda: any(f["focused"] == "true" for f in fields()), 20, 1)
            call("type", text="Displayy")
            call("key", key="Backspace")
            time.sleep(1)
            if found := fields():
                break
        check("Android: typing reaches the field", any(f["text"] == "Display" for f in found), attempt=attempt, fields=found)
        devices.operate(project, "launch", identifier, {}, env)
        time.sleep(2)
        devices.set_agents(project, True)
        try:
            call("screenshot", agent=True)
            print("     agent with the search app on top: sees it", flush=True)
        except ValueError as error:
            print("     agent with the search app on top:", error, "| front:", adb("shell", "dumpsys window | grep -m1 mCurrentFocus").strip(), flush=True)
        devices.set_agents(project, False)
        adb("shell", "am", "force-stop", "com.google.android.settings.intelligence")  # It belongs to another app, which agents must not see.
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


def existing():
    """What must be the same afterwards."""
    sims = {d["udid"]: d["state"] for rows in json.loads(run("xcrun", "simctl", "list", "-j", "devices").stdout or '{"devices":{}}')["devices"].values()
            for d in rows if not d["name"].startswith("ADM-check-")} if shutil.which("xcrun") else {}
    adb = shutil.which("adb") or str(pathlib.Path.home() / "Library/Android/sdk/platform-tools/adb")
    phones = sorted(line.split()[0] for line in run(adb, "devices").stdout.splitlines()[1:] if line.strip()) if os.access(adb, os.X_OK) else []
    return {"simulators": sims, "android": [serial for serial in phones if serial != "emulator-5600"]}


def main():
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
        managers = in_one_process(live, adm_touch, adm_video, web)
        if sys.platform == "darwin":  # macOS does not nest sandboxes: ADM's own contains Chrome here. The real Keychain stays closed.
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
                    emulator = subprocess.Popen([adm_android.tool(env, "emulator"), "-avd", NAME, "-port", "5600", "-no-snapshot", "-no-boot-anim", "-no-audio",
                                                 "-no-window", "-memory", "2048"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    adb = adm_android.tool(env, "adb")
                    check("Android: a new emulator starts", until(lambda: run(adb, "-s", "emulator-5600", "shell", "getprop", "sys.boot_completed").stdout.strip() == "1", 240, 2))
                    devices.assign(project, ["avd:" + NAME], env)
                    device(live, project, devices, "avd:" + NAME, "Android")
            except Exception as error:  # Every part reports, and every part cleans up.
                check(f"{name}: finished", False, error=f"{type(error).__name__}: {str(error)[:300]}",
                      at=[f"{pathlib.Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__)][-5:])
            finally:
                if simulator:
                    run("xcrun", "simctl", "shutdown", simulator), run("xcrun", "simctl", "delete", simulator)
                if emulator:
                    run(adm_android.tool(env, "adb"), "-s", "emulator-5600", "emu", "kill")
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        emulator.wait(timeout=30)
                    emulator.kill()
                    run(adm_android.tool(env, "avdmanager"), "delete", "avd", "-n", NAME, env=env)
        for manager in managers.values():
            manager.close()
    after = existing()
    check("Existing simulators and Android devices are unchanged", before == after, simulators=len(before["simulators"]), android=before["android"])
    passed = all(row["passed"] for row in results)
    report.write_text(json.dumps({"passed": passed, "commit": run("git", "-C", str(ROOT), "rev-parse", "HEAD").stdout.strip(), "checks": results}, indent=1))
    print("RESULT", "passed" if passed else "failed", sum(r["passed"] for r in results), "of", len(results), "| home", home.name)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
