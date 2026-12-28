"""Live device screens, against stand-ins for ADB, simctl and Appium that record exactly what they receive."""
import json
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import adm_devices as devices
import adm_host as host
import adm_live as live
import adm_store as store
import adm_touch as touch
import adm_worker as worker
import test_devices as fake

APP, PACKAGE, AVD = fake.APP, "com.example.shop", "avd:Shop-QA"
ADB = '''#!{python}
import json, os, pathlib, sys, time, signal
home = pathlib.Path("{home}"); args = sys.argv[1:]
state = json.loads((home / "adb.json").read_text())
if args[0] == "devices":
    print("List of devices attached\\nemulator-5584 device product:x\\nR5CT device usb:1"); sys.exit()
serial, args = args[1], args[2:]
with open(home / "adb.calls", "a") as log: log.write(json.dumps([serial, *args]) + "\\n")
text = " ".join(args)
if text == "emu avd name": print("Shop-QA\\nOK")
elif "getprop" in text: print("15")
elif "screencap" in text: sys.stdout.buffer.write(bytes.fromhex(state["png"]))
elif "dumpsys activity" in text: print("topResumedActivity=ActivityRecord{{1 u0 " + state["front"] + "/.Main t1}}")
elif "dumpsys window" in text: print("mCurrentFocus=Window{{1 u0 " + state["front"] + "/.Main}}")
elif "input tap" in text and state.get("offline", 0) > 0:
    (home / "adb.json").write_text(json.dumps(dict(state, offline=state["offline"] - 1))); print(state.get("said", "adb: device offline"), file=sys.stderr); sys.exit(1)
elif "app_process" in text: print(state.get("reader", "Error: could not find class"))
elif "uiautomator dump" in text:
    if state.get("restless", 0) > 0: (home / "adb.json").write_text(json.dumps(dict(state, restless=state["restless"] - 1))); print("ERROR: could not get idle state."); (home / "dumped").unlink(missing_ok=True)
    else: (home / "dumped").touch()
elif "exec-out cat" in text:
    if not (home / "dumped").exists(): print("cat: no such file"); sys.exit(1)
    print('<hierarchy><node password="' + state["password"] + '"/><node class="android.widget.EditText" focused="' + state.get("focus", "true") + '" text="' + state.get("typed", "Name") + '" bounds="[0,10][100,30]"/></hierarchy>')
elif "input text" in text and not state.get("lost"): (home / "adb.json").write_text(json.dumps(dict(state, typed=args[-1].strip("'"))))
elif "wait-for-broadcast-idle" in text: print("All broadcast queues are idle!")
elif "settings get system accelerometer_rotation" in text: print("1")
elif "settings get" in text: print("null")
elif "resolve-activity" in text: print("priority=0\\n" + args[-1] + "/.Main" if state.get("installed", True) else "No activity found")
elif "pidof" in text: print("4242")
elif "logcat" in text: print("I App: ready\\nI App: GET https://api.example.com/me?token=abc\\nI App: SECRET_KEY=hunter2hunter2")
elif "--output-format=h264" in text:
    video = home / "video.h264"; raw = video.read_bytes() if video.exists() else b""
    for at in range(0, len(raw), 20000): sys.stdout.buffer.write(raw[at:at + 20000]); sys.stdout.buffer.flush(); time.sleep(.15)
    time.sleep(30)
elif "screenrecord" in text:
    print(os.getpid(), flush=True)
    signal.signal(signal.SIGINT, lambda *_: sys.exit())
    time.sleep(30)
elif args[:3] == ["shell", "kill", "-INT"]: os.kill(int(args[3]), signal.SIGINT)
elif args[0] == "pull": pathlib.Path(args[2]).write_bytes(b"video")
'''
APPIUM = '''#!{python}
import http.server, json, pathlib, sys, threading
home = pathlib.Path("{home}"); port = int(sys.argv[sys.argv.index("--port") + 1])
class Video(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.end_headers()
        try:
            while True: self.wfile.write(b"--f\\r\\n\\r\\n\\xff\\xd8stream\\xff\\xd9\\r\\n"); self.wfile.flush(); threading.Event().wait(.05)
        except OSError: pass
class Api(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, value, code=200):
        raw = json.dumps({{"value": value}}).encode(); self.send_response(code); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def handle_any(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "null"); state = json.loads((home / "ios.json").read_text())
        with open(home / "appium.calls", "a") as log: log.write(json.dumps([self.command, self.path, body]) + "\\n")
        path = self.path.removeprefix("/session/s1")
        if self.path == "/status": return self.reply({{}})
        if self.path == "/session" and state.get("refuse"): return self.reply({{"message": state["refuse"]}}, 500)
        if self.path == "/session" and state.get("refuse_prebuilt") and "appium:usePreinstalledWDA" in body["capabilities"]["alwaysMatch"]: return self.reply({{"message": "old helper"}}, 500)
        if self.path == "/session":
            video = http.server.ThreadingHTTPServer(("127.0.0.1", body["capabilities"]["alwaysMatch"]["appium:mjpegServerPort"]), Video)
            threading.Thread(target=video.serve_forever, daemon=True).start(); return self.reply({{"sessionId": "s1"}})
        if path == "/window/rect": return self.reply({{"x": 0, "y": 0, "width": 402, "height": 874}})
        if path == "/element/active": return self.reply({{"element-id": "e9"}}) if state["focused"] else self.reply({{"error": "no such element"}}, 404)
        if path == "/elements": return self.reply([{{"id": "x"}}] if state["secure"] else [])
        if path == "/execute/sync" and "pressButton" in body["script"]: (home / "ios.json").write_text(json.dumps(dict(state, closing=3)))
        if path == "/execute/sync" and "activeAppInfo" in body["script"]:
            left = state.get("closing"); (home / "ios.json").write_text(json.dumps(dict(state, closing=left - 1))) if left else None
            return self.reply({{"bundleId": "com.apple.springboard" if left == 0 else state["front"]}})
        self.reply(None)
    do_GET = do_POST = do_DELETE = handle_any
http.server.ThreadingHTTPServer(("127.0.0.1", port), Api).serve_forever()
'''


class Case(fake.SimulatorTests):
    def setUp(self):
        super().setUp()
        for module in (touch, live):
            handle = patch.object(module, "ROOT", self.root, create=True)
            handle.start()
            self.addCleanup(handle.stop)
        for name, source in (("adb", ADB), ("appium", APPIUM)):
            (self.root / "bin" / name).write_text(source.format(python=sys.executable, home=self.root))
            (self.root / "bin" / name).chmod(0o755)
        self.android(front=PACKAGE, password="false", png=fake.PNG.hex())
        self.iphone(front=APP, secure=False, focused=True)
        handle = patch.object(worker, "configured_env", lambda extra=None: self.env)
        handle.start()
        self.addCleanup(handle.stop)
        handle = patch.object(touch, "ffmpeg", lambda: None)
        handle.start()
        self.addCleanup(handle.stop)
        handle = patch.object(pathlib.Path, "home", lambda: self.root)
        handle.start()
        self.addCleanup(handle.stop)
        with store.database() as db:
            store.save_project(db, {**store.project_row(db, self.shop), "android": {**store.project_row(db, self.shop)["android"], "package": PACKAGE}})
        devices.assign(self.shop, [fake.TWO, AVD], self.env)
        self.screens = touch.Screens()
        self.addCleanup(self.screens.close)

    def change(self, name, **fields):
        path = self.root / name
        path.write_text(json.dumps({**(json.loads(path.read_text()) if path.exists() else {}), **fields}))

    def android(self, **fields):
        self.change("adb.json", **fields)

    def iphone(self, **fields):
        self.change("ios.json", **fields)

    def calls(self, name):
        path = self.root / (name + ".calls")
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def do(self, operation, device=AVD, agent=False, **fields):
        return self.screens.operate(self.shop, operation, {"device": device, **fields}, agent=agent)

    def ready(self, device=fake.TWO):
        self.do("open", device)
        deadline = time.monotonic() + 20
        while (state := self.do("status", device))["input"] == "starting" and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual(state["input"], "ready")
        return state

    def frame(self, device, starts=b""):
        frames, deadline = self.screens.frames(touch.Screens.key(self.shop, {"device": device})), time.monotonic() + 10
        while time.monotonic() < deadline:
            if (found := frames.get_frame(0, timeout=.2)) and found[1].startswith(starts):
                return found[1]
        self.fail("no picture")


for name in [name for name in dir(fake.SimulatorTests) if name.startswith("test_")]:
    setattr(Case, name, None)  # Only the fixture is shared.


class AndroidTests(Case):
    def test_emulators_are_known_by_name_and_phones_by_serial(self):
        rows = {d["id"]: d for d in devices.status(self.shop, self.env)["devices"] if d["platform"] == "android"}
        self.assertEqual({k: (v["kind"], v["runtime"], v["assigned"]) for k, v in rows.items()},
                         {AVD: ("emulator", "Android 15", True), "R5CT": ("phone", "Android 15", False)})

    def test_the_app_opens_directly_and_no_device_setting_changes(self):
        devices.operate(self.shop, "launch", AVD, {}, self.env)
        self.assertIn(["emulator-5584", "shell", "am", "start", "-n", PACKAGE + "/.Main"], self.calls("adb"))
        self.assertFalse(any("monkey" in c for c in self.calls("adb")))  # monkey turns auto-rotate back on.
        self.android(installed=False)
        with self.assertRaisesRegex(ValueError, "Install the app"):
            devices.operate(self.shop, "launch", AVD, {}, self.env)

    def test_touch_scroll_keys_and_text_reach_the_exact_device(self):
        self.do("open")
        self.assertEqual(self.frame(AVD), fake.PNG)
        self.assertEqual(self.do("status")["size"], (1206, 2622))
        self.do("click", x=10, y=20)
        self.do("drag", x=1, y=2, x2=3, y2=4)
        self.do("scroll", x=600, y=1300, dx=0, dy=5000)
        self.do("type", text="it's $(reboot) 100%")
        self.do("key", key="Enter")
        self.do("button", name="back")
        sent = [c for c in self.calls("adb") if "input" in c]
        self.assertTrue(all(c[0] == "emulator-5584" for c in sent))
        self.assertEqual([c[3:] for c in sent], [["tap", "10", "20"], ["swipe", "1", "2", "3", "4", "300"], ["swipe", "600", "1300", "600", "1", "300"],
                                                 ["text", "'it'\"'\"'s%s$(reboot)%s100%'"], ["keyevent", "66"], ["keyevent", "4"]])
        with self.assertRaisesRegex(ValueError, "basic letters"):
            self.do("type", text="Añá")

    def test_a_screen_with_a_clock_is_read_and_a_recording_can_always_be_stopped(self):
        """Android's own command waits for a second in which nothing changes. A countdown never gives it that second."""
        page = '<hierarchy><node text="Ends in 09:%d" class="android.widget.TextView" resource-id="" content-desc="" password="%s" bounds="[0,10][100,30]"/></hierarchy>'
        devices.set_agents(self.shop, True)
        self.android(restless=99, reader=page % (58, "false"))
        self.do("open", agent=True)
        self.assertIn("Ends in 09:58", self.do("texts", agent=True)["text"])
        self.do("click", agent=True, x=10, y=20)
        self.assertFalse(any("dump" in c for c in self.calls("adb")))
        pushed = [c for c in self.calls("adb") if c[1] == "push"]
        self.assertEqual(len(pushed), 1)  # Once for each opened screen.
        self.do("record", agent="always", on=True)
        for shown, said in ((page % (57, "true"), "password"), ("MOVING", "still moving")):
            self.android(restless=99, reader=shown)
            with self.assertRaisesRegex(ValueError, said):
                self.do("click", agent=True, x=10, y=20)
        self.assertTrue(self.do("record", agent="always", on=False)["saved"])
        self.do("close")
        self.assertIn(["emulator-5584", "shell", "rm", "-f", pushed[0][3]], self.calls("adb"))

    def test_video_is_used_when_ffmpeg_is_there_and_restarts_when_the_screen_turns(self):
        (self.root / "bin/ffmpeg").write_text("#!/bin/bash\nwhile true; do printf '\\xff\\xd8video\\xff\\xd9'; sleep .05; done\n")
        (self.root / "bin/ffmpeg").chmod(0o755)
        with patch.object(touch, "ffmpeg", lambda: str(self.root / "bin/ffmpeg")):
            self.do("open")
            self.assertEqual(self.frame(AVD, starts=b"\xff\xd8"), b"\xff\xd8video\xff\xd9")
            started = lambda: sum("--output-format=h264" in c for c in self.calls("adb"))
            deadline = time.monotonic() + 8
            while not started() and time.monotonic() < deadline:
                time.sleep(.05)  # The stand-in decoder is ready before the stand-in ADB has written its log.
            self.assertEqual(started(), 1)
            turned = fake.PNG[:16] + fake.PNG[20:24] + fake.PNG[16:20] + fake.PNG[24:]
            self.android(png=turned.hex())
            self.do("rotate", orientation="landscape")
            deadline = time.monotonic() + 8
            while started() < 2 and time.monotonic() < deadline:
                self.frame(AVD)
                time.sleep(.1)
            self.assertEqual((started(), self.do("status")["size"]), (2, (2622, 1206)))
            screen = next(iter(self.screens.items.values()))
            screen.frames.viewed -= touch.WATCHED + 1
            self.screens.busy()
            time.sleep(.5)
            self.assertFalse(screen.driver.video)  # Nobody watches, so the device stops encoding.

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_the_real_decoder_shows_a_video_with_a_single_key_frame(self):
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=540x1200:rate=30", "-frames:v", "40", "-c:v", "libx264", "-bf", "0",
                        "-preset", "ultrafast", "-g", "999", "-f", "h264", str(self.root / "video.h264")], check=True)
        with patch.object(touch, "ffmpeg", lambda: shutil.which("ffmpeg")):
            self.do("open")
            self.assertTrue(self.frame(AVD, starts=b"\xff\xd8"))

    def test_a_still_screen_shows_at_once_and_its_last_change_is_never_held_back(self):
        go = self.root / "go"
        (self.root / "bin/ffmpeg").write_text(f"#!/bin/bash\nwhile [ ! -e {go} ]; do sleep .05; done\nprintf '\\xff\\xd8old\\xff\\xd9'; sleep 30\n")
        (self.root / "bin/ffmpeg").chmod(0o755)
        with patch.object(touch, "ffmpeg", lambda: str(self.root / "bin/ffmpeg")):
            self.do("open")
            self.assertEqual(self.frame(AVD, starts=b"\x89PNG"), fake.PNG)
            changed = fake.PNG + b"changed"
            self.android(png=changed.hex())
            go.touch()
            self.assertEqual(self.frame(AVD, starts=changed), changed)

    def test_a_decoder_that_cannot_start_gives_way_to_single_pictures(self):
        (self.root / "bin/ffmpeg").write_text("#!/bin/bash\nexit 1\n")
        (self.root / "bin/ffmpeg").chmod(0o755)
        with patch.object(touch, "ffmpeg", lambda: str(self.root / "bin/ffmpeg")):
            self.do("open")
            screen = next(iter(self.screens.items.values()))
            deadline = time.monotonic() + 10
            while screen.failures < 2 and time.monotonic() < deadline:
                self.frame(AVD)
            self.assertEqual((screen.failures, self.frame(AVD)), (2, fake.PNG))

    def test_an_agent_gets_the_current_size_when_nobody_watches(self):
        self.do("open")
        devices.set_agents(self.shop, True)
        screen = next(iter(self.screens.items.values()))
        screen.frames.viewed -= touch.WATCHED + 1
        time.sleep(.4)
        turned = fake.PNG[:16] + fake.PNG[20:24] + fake.PNG[16:20] + fake.PNG[24:]
        self.android(png=turned.hex())
        self.assertEqual(self.do("screenshot", agent=True)["coordinates"], [2622, 1206])
        self.assertEqual(self.do("status", agent=True)["size"], (2622, 1206))

    def test_a_device_that_drops_off_adb_for_a_moment_is_asked_again(self):
        self.do("open")
        self.android(offline=2)
        self.do("click", x=50, y=20)
        self.assertEqual(len([c for c in self.calls("adb") if "tap" in c]), 3)
        for said in ("error: closed", "error: device still authorizing", "adb: device 'emulator-5584' not found"):
            self.android(offline=1, said=said)
            self.do("click", x=50, y=20)
        self.android(offline=99)
        with patch.object(devices, "OFFLINE", .5), self.assertRaisesRegex(ValueError, "did not accept"):
            self.do("click", x=50, y=20)

    def test_an_agent_learns_whether_its_text_arrived(self):
        self.do("open")
        devices.set_agents(self.shop, True)
        self.do("type", agent=True, text="Ana")
        self.android(lost=True)
        with patch.object(touch, "ARRIVES", .5), self.assertRaisesRegex(ValueError, "did not arrive"):
            self.do("type", agent=True, text="Cruz")
        self.android(lost=False, focus="false")
        with self.assertRaisesRegex(ValueError, "Tap a text field first"):
            self.do("type", agent=True, text="Cruz")
        self.do("type", text="x")  # The owner sees the screen.

    def test_a_moving_screen_is_read_again_and_never_called_private(self):
        self.do("open")
        devices.set_agents(self.shop, True)
        self.android(restless=2)
        self.assertTrue(self.do("screenshot", agent=True)["png"])
        self.android(restless=99)
        with self.assertRaisesRegex(ValueError, "still moving"):
            self.do("screenshot", agent=True)

    def test_rotation_is_put_back_when_the_screen_closes(self):
        self.do("open")
        self.do("rotate", orientation="landscape")
        self.do("rotate", orientation="portrait")
        self.do("close")
        self.assertEqual([c[3:] for c in self.calls("adb") if "settings" in c and "get" not in c][-2:],
                         [["put", "system", "accelerometer_rotation", "1"], ["delete", "system", "user_rotation"]])

    def test_recording_stops_only_its_own_process_and_lands_in_movies(self):
        self.do("open")
        self.assertTrue(self.do("record", on=True)["recording"])
        saved = pathlib.Path(self.do("record", on=False)["saved"])
        self.assertEqual((saved.parent, saved.read_bytes()), (self.root / "Movies/ADM", b"video"))
        self.assertFalse(any("pkill" in " ".join(c) for c in self.calls("adb")))

    def test_logs_belong_to_the_app_and_hide_secrets(self):
        self.do("open")
        text = "\n".join(self.do("logs")["lines"])
        self.assertIn("ready", text)
        self.assertNotIn("abc", text)
        self.assertNotIn("hunter2", text)
        self.assertTrue(any("--pid=4242" in c for c in self.calls("adb")))

    def test_agents_need_hand_over_and_never_see_passwords_or_other_apps(self):
        self.do("open")
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.do("screenshot", agent=True)
        devices.set_agents(self.shop, True)
        self.assertTrue(self.do("screenshot", agent=True)["png"])
        self.do("click", agent=True, x=1, y=1)
        for change in ({"password": "true"}, {"password": "false", "front": "com.android.chrome"}):
            self.android(**change)
            for operation, fields in (("screenshot", {}), ("type", {"text": "x"}), ("logs", {})):
                with self.subTest(change=change, operation=operation), self.assertRaisesRegex(ValueError, "owner must finish"):
                    self.do(operation, agent=True, **fields)
        self.assertTrue(self.do("screenshot")["png"])
        for operation, fields in (("record", {"on": True}), ("close", {})):
            with self.assertRaisesRegex(ValueError, "Only the owner"):
                self.do(operation, agent=True, **fields)

    def test_a_running_device_lab_job_keeps_the_device_to_itself(self):
        self.do("open")
        with store.database() as db:
            store.queue(db, store.project_row(db, self.shop), "device_lab", {})
        with self.assertRaisesRegex(ValueError, "Device Lab job"):
            self.do("click", x=1, y=1)
        self.assertTrue(self.do("screenshot")["png"])

    def test_nothing_is_captured_while_nobody_looks(self):
        self.do("open")
        self.frame(AVD)
        screen = next(iter(self.screens.items.values()))
        screen.frames.viewed -= touch.WATCHED + 1
        time.sleep(.6)
        before = sum("screencap" in c for c in self.calls("adb"))
        time.sleep(1)
        self.assertEqual(sum("screencap" in c for c in self.calls("adb")), before)

    def test_unassigned_devices_and_wrong_fields_are_refused(self):
        with self.assertRaisesRegex(ValueError, "Assign this device"):
            self.do("open", "R5CT")
        with self.assertRaisesRegex(ValueError, "Open the device screen"):
            self.do("click", x=1, y=1)
        for operation, fields in (("shell", {}), ("click", {"x": 1}), ("button", {"name": "power"}), ("rotate", {"orientation": "up"}), ("key", {"key": "F1"})):
            with self.subTest(operation), self.assertRaisesRegex(ValueError, "supported"):
                self.do(operation, **fields)


class IphoneTests(Case):
    def test_appium_touches_types_and_rotates_in_points_without_resetting(self):
        state = self.ready()
        self.assertEqual(state["size"], (402, 874))
        self.frame(fake.TWO, starts=b"\xff\xd8")  # Pictures come first, then Appium's faster stream.
        self.do("click", fake.TWO, x=200, y=400)
        self.do("scroll", fake.TWO, x=200, y=400, dx=0, dy=300)
        self.do("type", fake.TWO, text="Añá")
        self.do("key", fake.TWO, key="Backspace")
        self.do("rotate", fake.TWO, orientation="landscape")
        self.do("button", fake.TWO, name="home")
        calls = self.calls("appium")
        devices.set_agents(self.shop, True)
        with self.assertRaisesRegex(ValueError, "another app"):  # Also right after Home, while iOS still names the app that is closing.
            self.do("click", fake.TWO, agent=True, x=1, y=1)
        caps = next(b for m, p, b in calls if p == "/session")["capabilities"]["alwaysMatch"]
        self.assertEqual((caps["appium:udid"], caps["appium:noReset"], caps["appium:shutdownOtherSimulators"]), (fake.TWO, True, False))
        # Another project's Appium builds its helper in Xcode's shared folder. ADM never rebuilds it there.
        self.assertEqual(caps["appium:derivedDataPath"], str(self.root / "appium-helper"))
        self.assertFalse({"appium:app", "appium:bundleId", "appium:fullReset"} & set(caps))
        gestures = [b["actions"][0]["actions"] for m, p, b in calls if p.endswith("/actions")]
        self.assertEqual([(g[0]["x"], g[0]["y"]) for g in gestures], [(200, 400), (200, 400)])
        self.assertEqual((gestures[1][3]["x"], gestures[1][3]["y"]), (200, 100))
        self.assertEqual([b["text"] for m, p, b in calls if p.endswith("/value")], ["Añá", "\b"])
        self.iphone(focused=False)
        with self.assertRaisesRegex(ValueError, "Tap a text field"):
            self.do("type", fake.TWO, text="x")

    def test_the_screen_works_before_touch_is_ready_and_without_appium(self):
        (self.root / "bin/appium").unlink()
        self.env["PATH"] = f"{self.root}/bin:/usr/bin:/bin"
        self.do("open", fake.TWO)
        self.assertEqual(self.frame(fake.TWO), fake.PNG)
        time.sleep(.2)
        self.assertIn("Install Appium", self.do("status", fake.TWO)["input"])
        with self.assertRaisesRegex(ValueError, "Install Appium"):
            self.do("click", fake.TWO, x=1, y=1)

    def test_a_built_helper_is_started_directly_and_rebuilt_only_if_that_fails(self):
        runner = self.root / "appium-helper" / touch.RUNNER
        runner.mkdir(parents=True)
        self.iphone(refuse_prebuilt=True)
        self.ready()
        tried = [b["capabilities"]["alwaysMatch"] for m, p, b in self.calls("appium") if p == "/session"]
        self.assertEqual([(c.get("appium:usePreinstalledWDA"), c.get("appium:prebuiltWDAPath")) for c in tried], [(True, str(runner)), (None, None)])

    def test_a_picture_finishing_late_never_changes_the_touch_size(self):
        self.ready()
        driver = next(iter(self.screens.items.values())).driver
        driver.input = "starting"  # The moment between measuring the screen and reporting ready.
        driver.picture()
        driver.input = "ready"
        self.assertEqual(driver.size, (402, 874))

    def test_appiums_own_reason_is_shown_when_touch_cannot_start(self):
        self.iphone(refuse="xcodebuild failed with code 65\nstack trace")
        self.do("open", fake.TWO)
        deadline = time.monotonic() + 15
        while (state := self.do("status", fake.TWO)["input"]) == "starting" and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertIn("xcodebuild failed with code 65", state)
        self.assertNotIn("stack trace", state)

    def test_agents_are_blind_on_password_fields_and_outside_the_app(self):
        self.ready()
        devices.set_agents(self.shop, True)
        self.assertEqual(self.do("screenshot", fake.TWO, agent=True)["coordinates"], [402, 874])
        for change in ({"secure": True}, {"secure": False, "front": "com.apple.SafariViewService"}):
            self.iphone(**change)
            with self.subTest(change), self.assertRaisesRegex(ValueError, "owner must finish"):
                self.do("screenshot", fake.TWO, agent=True)

    def test_closing_ends_the_session_and_its_own_server_only(self):
        self.ready()
        server = next(iter(self.screens.items.values())).driver.server
        self.do("close", fake.TWO)
        self.assertIsNotNone(server.poll())
        self.assertIn(["DELETE", "/session/s1", None], self.calls("appium"))
        self.assertEqual(self.state(fake.TWO)["state"], "Booted")

    def test_only_the_projects_own_simulator_app_is_installed(self):
        app = self.root / "Shop.app"
        app.mkdir()
        write = lambda **info: (app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": APP, "CFBundleSupportedPlatforms": ["iPhoneSimulator"], **info}))
        write()
        self.assertEqual(devices.simulator_app(str(app), APP), str(app))
        for info in ({"CFBundleIdentifier": "com.other"}, {"CFBundleSupportedPlatforms": ["iPhoneOS"]}):
            write(**info)
            with self.assertRaisesRegex(ValueError, "own app"):
                devices.simulator_app(str(app), APP)
        for bad in (str(self.root), "", None, str(self.root / "missing.app")):
            with self.assertRaisesRegex(ValueError, "Choose the .app folder"):
                devices.simulator_app(bad, APP)


del Case
if __name__ == "__main__":
    unittest.main()
