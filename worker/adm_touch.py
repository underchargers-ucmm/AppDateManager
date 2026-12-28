"""The live screen of an assigned test device: display, touch, keyboard, rotation, recording and logs.

Android is driven with ADB. iPhone simulators are driven through a private Appium server that ADM starts and stops.
Nothing here resets a device, clears an app or signs anyone out.
"""
import contextlib
import json
import os
import pathlib
import re
import select
import shlex
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET

import adm_devices as devices
import adm_host as host
import adm_live
from adm_device_lab import screen_size
from adm_store import ACTIVE, ROOT, database, integer, project_row

POINT = ("x", "y")
OPERATIONS = {"status": (), "open": (), "close": (), "click": POINT, "drag": (*POINT, "x2", "y2"), "scroll": (*POINT, "dx", "dy"), "type": ("text",),
              "key": ("key",), "button": ("name",), "rotate": ("orientation",), "screenshot": (), "record": ("on",), "logs": (),
              "click_on": ("element",), "check": ("kind", "text"), "texts": (), "enter": ("text",)}
OWNER_ONLY = {"close", "record"}
KEYS = {"Enter": 66, "Tab": 61, "Backspace": 67, "Delete": 112, "Escape": 111, "ArrowLeft": 21, "ArrowUp": 19, "ArrowRight": 22, "ArrowDown": 20,
        "Home": 122, "End": 123, "PageUp": 92, "PageDown": 93}
BUTTONS = {"home": 3, "back": 4, "recents": 187}
WATCHED = 5
READER = pathlib.Path(__file__).resolve().parent / "android/screen-tree.jar"
RUNNER = "Build/Products/Debug-iphonesimulator/WebDriverAgentRunner-Runner.app"
RECORDING = 180
PRIVATE = "The owner must finish this step on the device: it shows a password field, another app or a system screen. Work on something else."

MOVING = "This screen is still moving, so ADM could not check it for private fields. Wait a moment, then try again."
ARRIVES = 4  # Seconds until typed text must show in its field.


def ffmpeg():
    import adm_video
    return adm_video.ffmpeg_path()


def described(elements, x, y):
    """The smallest named element at this place, and which one it is among equals."""
    inside = [e for e in elements if e["box"][0] <= x < e["box"][0] + e["box"][2] and e["box"][1] <= y < e["box"][1] + e["box"][3]]
    if not inside:
        return None
    found = min(inside, key=lambda e: e["box"][2] * e["box"][3])
    return {"text": found["text"], "id": found["id"], "nth": [e for e in elements if (e["text"], e["id"]) == (found["text"], found["id"])].index(found)}


class Android:
    input, reader = "ready", None

    def __init__(self, env, device, app):
        self.env, self.serial, self.app, self.pixels, self.rotation, self.video = env, device["serial"], app, (0, 0), None, []

    @property
    def size(self):
        return self.pixels

    def pictures(self):
        """Video instead of single pictures. The device sends it only while the screen changes."""
        program = ffmpeg()
        return self.watch(program) if program else None

    def watch(self, program):
        import adm_video
        yield self.picture()  # Shown at once, and the exact size. The video is smaller.
        source = subprocess.Popen([devices.tool(self.env, "adb"), "-s", self.serial, "exec-out", "screenrecord", "--output-format=h264", "--bit-rate", "6000000",
                                   "--time-limit", str(RECORDING), "-"], env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        # Never "-fflags nobuffer": it drops the only key frame. More threads hold back more frames.
        decoder = subprocess.Popen([program, "-hide_banner", "-loglevel", "error", "-probesize", "32768", "-analyzeduration", "0", "-threads", "1",
                                    "-f", "h264", "-i", "pipe:0", "-an", "-vf",
                                    "scale=1280:1280:force_original_aspect_ratio=decrease:force_divisible_by=2", "-fps_mode", "passthrough", "-threads", "1",
                                    "-c:v", "mjpeg", "-q:v", "5", "-flush_packets", "1", "-f", "image2pipe", "pipe:1"],
                                   env=self.env, stdin=source.stdout, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        source.stdout.close()
        self.video, started, still, moving = [source, decoder], time.monotonic(), time.monotonic(), False
        output = decoder.stdout
        parts = adm_video.jpeg_frames(iter(lambda: os.read(output.fileno(), 65536), b""))
        while True:
            # The decoder holds the newest frame until the next one, so a pause is followed by an exact picture. It also shows whether the screen turned.
            quiet = moving and not select.select([output], [], [], .5)[0]
            if quiet or moving and time.monotonic() - still > 5:
                before, still, moving = self.pixels, time.monotonic(), not quiet
                yield self.picture()
                if (before[0] > before[1]) != (self.pixels[0] > self.pixels[1]):
                    return
                continue
            frame = next(parts, None)
            if frame is None:
                if self.video and not moving and time.monotonic() - started < 5:
                    raise OSError("No video")
                return
            moving = True
            yield frame

    def rest(self):
        video, self.video = self.video, []
        for process in video:
            process.kill()
            process.wait(timeout=5)

    def shell(self, *args, **extra):
        return devices.adb(self.env, self.serial, "shell", *args, **extra)

    def picture(self):
        raw = devices.adb(self.env, self.serial, "exec-out", "screencap", "-p", timeout=10)
        self.pixels = screen_size(raw)
        return raw

    def drag(self, x, y, x2, y2):
        self.shell("input", "swipe", *map(str, (x, y, x2, y2, 300)))

    def click(self, x, y):
        self.shell("input", "tap", str(x), str(y))

    def type(self, text):
        if not re.fullmatch(r"[ -~]+", text):
            raise ValueError("Android accepts only basic letters, numbers and symbols this way. Use the on-screen keyboard for the rest.")
        self.shell("input", "text", shlex.quote(text.replace(" ", "%s")))  # The device runs this through its own shell.

    def key(self, name):
        if name not in KEYS:
            raise ValueError("This key is not available on Android")
        self.shell("input", "keyevent", str(KEYS[name]))

    def button(self, name):
        self.shell("input", "keyevent", str(BUTTONS[name]))

    def rotate(self, orientation):
        names = ("accelerometer_rotation", "user_rotation")
        if self.rotation is None:
            self.rotation = [self.shell("settings", "get", "system", name).decode().strip() for name in names]
        for name, value in zip(names, ("0", "1" if orientation == "landscape" else "0")):
            self.shell("settings", "put", "system", name, value)

    def private(self):
        import adm_standalone_qa
        try:
            adm_standalone_qa.foreground(self.env, ["-s", self.serial], self.app)
        except ValueError:
            return True
        root = self.tree()
        return MOVING if root is None else any(node.get("password") == "true" for node in root.iter("node"))

    def tree(self):
        """What is on the screen. Android's own command gives up on a screen with a clock or a countdown, so ADM's reader goes first. None when it moves."""
        with contextlib.suppress(ValueError, ET.ParseError):
            if self.reader is None:
                self.reader = f"/data/local/tmp/adm-{uuid.uuid4().hex}.jar"
                devices.adb(self.env, self.serial, "push", str(READER), self.reader)
            seen = devices.adb(self.env, self.serial, "exec-out", f"CLASSPATH=/system/framework/uiautomator.jar:{self.reader} app_process / ScreenTree", timeout=15)
            return None if seen.strip() == b"MOVING" else ET.fromstring(seen)
        remote = f"/sdcard/adm-{uuid.uuid4().hex}.xml"
        try:
            for _ in range(3):
                with contextlib.suppress(ValueError, ET.ParseError):
                    self.shell("uiautomator", "dump", remote)
                    return ET.fromstring(devices.adb(self.env, self.serial, "exec-out", "cat", remote))
                time.sleep(.3)
            return None
        finally:
            with contextlib.suppress(ValueError):
                self.shell("rm", "-f", remote)

    def elements(self):
        root = self.tree()
        if root is None:
            raise ValueError(MOVING)
        found = []
        for node in root.iter("node"):
            box = [max(0, int(n)) for n in re.findall(r"-?\d+", node.get("bounds", ""))]
            name, ident = node.get("content-desc") or node.get("text", ""), node.get("resource-id", "")
            if len(box) == 4 and box[2] > box[0] and box[3] > box[1] and (name or ident):  # A field is known by its id, not by what someone typed there.
                found.append({"text": "" if ident and node.get("class", "").endswith("EditText") else name, "id": ident, "shown": node.get("text") or name,
                              "box": [box[0], box[1], box[2] - box[0], box[3] - box[1]]})
        return found

    def describe(self, fields):
        return described(self.elements(), fields["x"], fields["y"])

    def field(self):
        root = self.tree()
        if root is None:
            raise ValueError(MOVING)
        return next((node.get("text", "") for node in root.iter("node") if node.get("focused") == "true" and node.get("class", "").endswith("EditText")), None)

    def type_checked(self, text):
        """For agents, who do not watch the screen: say so when the text went nowhere."""
        before = self.field()
        if before is None:
            raise ValueError("Tap a text field first")
        self.type(text)
        deadline = time.monotonic() + ARRIVES
        while self.field() == before:
            if time.monotonic() > deadline:
                raise ValueError("The text did not arrive in the field. Look at the screen, tap the field and type it again.")
            time.sleep(.2)

    def record(self, path):
        remote = f"/sdcard/adm-{uuid.uuid4().hex}.mp4"
        process = subprocess.Popen([devices.tool(self.env, "adb"), "-s", self.serial, "shell", f"echo $$; exec screenrecord --time-limit {RECORDING} {remote}"],
                                   env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        pid = process.stdout.readline().decode().strip()

        def stop():
            if process.poll() is None and pid.isdigit():
                self.shell("kill", "-INT", pid)  # Only this recording, never another session's.
            process.wait(timeout=20)
            devices.adb(self.env, self.serial, "pull", remote, str(path), timeout=120)
            self.shell("rm", "-f", remote)
        return stop

    def logs(self):
        pid = self.shell("pidof", self.app, problem="Open the app first").decode().split()
        return self.shell("logcat", "-d", "-t", "400", "--pid=" + pid[0]).decode(errors="replace")

    def close(self):
        self.rest()
        if self.reader:
            with contextlib.suppress(ValueError):
                self.shell("rm", "-f", self.reader)
            self.reader = None
        if self.rotation:
            for name, value in zip(("accelerometer_rotation", "user_rotation"), self.rotation):
                with contextlib.suppress(ValueError):
                    self.shell("settings", *(("put", "system", name, value) if value.isdigit() else ("delete", "system", name)))


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def appium(env):
    """Appium usually lives beside the Node version that installed it."""
    found = shutil.which("appium", path=env["PATH"]) or next((str(p) for p in sorted(
        (pathlib.Path.home() / ".nvm/versions/node").glob("*/bin/appium"), reverse=True)), None)
    if not found:
        raise ValueError("Install Appium with its XCUITest driver to touch and type on simulators. The screen works without it.")
    return found


class Iphone:
    def __init__(self, env, device, app):
        self.env, self.udid, self.app, self.pixels, self.points = env, device["id"], app, (0, 0), None
        self.input, self.server, self.session, self.stream = "starting", None, None, None
        self.stopped = threading.Event()
        threading.Thread(target=self.start, daemon=True).start()

    @property
    def size(self):
        return self.points or self.pixels  # Appium works in points. Until it answers, only the picture's size is known.

    def start(self):
        try:
            program, port, video = appium(self.env), free_port(), free_port()
            self.server = subprocess.Popen([program, "--address", "127.0.0.1", "--port", str(port), "--log-level", "error"], stdin=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                           env={**self.env, "PATH": f"{pathlib.Path(program).parent}{os.pathsep}{self.env['PATH']}"})
            self.url = f"http://127.0.0.1:{port}"
            for _ in range(120):
                with contextlib.suppress(OSError, ValueError):
                    self.call("GET", "/status")
                    break
                if self.server.poll() is not None or self.stopped.wait(.5):
                    raise ValueError("Appium did not start")
            # noReset keeps the app's data. Without an app name Appium starts and closes nothing.
            wanted = {"platformName": "iOS", "appium:automationName": "XCUITest", "appium:udid": self.udid, "appium:noReset": True,
                      "appium:wdaLocalPort": free_port(), "appium:mjpegServerPort": video, "appium:newCommandTimeout": 0,
                      "appium:skipLogCapture": True, "appium:derivedDataPath": str(ROOT / "appium-helper"), "appium:shutdownOtherSimulators": False}
            built = ROOT / "appium-helper" / RUNNER
            ways = [{"appium:usePreinstalledWDA": True, "appium:prebuiltWDAPath": str(built)}] if built.exists() else []
            for way in (*ways, {}):  # Starting the built helper takes seconds. Xcode builds it again if it no longer fits.
                try:
                    session = self.call("POST", "/session", {"capabilities": {"alwaysMatch": {**wanted, **way}, "firstMatch": [{}]}}, timeout=600)["sessionId"]
                    break
                except ValueError as error:
                    problem = f"Touch is not available. Appium says: {self.reason(error)}"
                    if not way or self.stopped.is_set():
                        raise ValueError(problem) from None
            self.session = "/session/" + session
            self.measure()
            with contextlib.suppress(ValueError):  # Only the picture's speed and size.
                self.call("POST", self.session + "/appium/settings", {"settings": {"mjpegServerFramerate": 24, "mjpegServerScreenshotQuality": 50}})
            self.stream = f"http://127.0.0.1:{video}"
            self.input = "ready"
        except (ValueError, OSError, KeyError, TypeError) as error:
            self.input = str(error) if type(error) is ValueError else "Appium could not control this simulator"
        if self.stopped.is_set():
            self.close()

    def call(self, method, path, body=None, timeout=30):
        request = urllib.request.Request(self.url + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as response:
                return json.loads(response.read(32 << 20))["value"]
        except urllib.error.HTTPError as error:
            raise ValueError("The simulator did not accept this action") from error

    @staticmethod
    def reason(error):
        with contextlib.suppress(AttributeError, OSError, ValueError, KeyError, TypeError):
            return adm_live.clean(json.loads(error.__cause__.read(65536))["value"]["message"].splitlines()[0])[:300]
        return str(error)

    def ask(self, method, path, body=None):
        if self.input != "ready":
            raise ValueError("Touch is still starting on this simulator. The first start can take a few minutes." if self.input == "starting" else self.input)
        return self.call(method, self.session + path, body)

    def pictures(self):
        if not self.stream:
            return None
        import adm_video
        response = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(self.stream, timeout=10)
        return adm_video.jpeg_frames(iter(lambda: response.read1(65536), b""))

    def rest(self):
        """The stream costs nothing while nobody reads it."""

    def measure(self):
        area = self.call("GET", self.session + "/window/rect")
        self.points = (round(area["width"]), round(area["height"]))

    def picture(self):
        shot = devices.capture(self.env, {"platform": "ios", "id": self.udid})
        self.pixels = (shot["width"], shot["height"])
        return devices.base64.b64decode(shot["png"])

    def gesture(self, points, duration):
        moves = [{"type": "pointerMove", "duration": 0, "x": points[0][0], "y": points[0][1]}, {"type": "pointerDown", "button": 0}, {"type": "pause", "duration": 60},
                 *({"type": "pointerMove", "duration": duration, "x": x, "y": y} for x, y in points[1:]), {"type": "pointerUp", "button": 0}]
        self.ask("POST", "/actions", {"actions": [{"type": "pointer", "id": "finger", "parameters": {"pointerType": "touch"}, "actions": moves}]})

    def click(self, x, y):
        self.gesture([(x, y)], 0)

    def drag(self, x, y, x2, y2):
        self.gesture([(x, y), (x2, y2)], 300)

    def type(self, text):
        try:
            field = self.ask("GET", "/element/active")
        except ValueError as error:
            raise ValueError("Tap a text field first" if self.input == "ready" else str(error)) from None
        self.ask("POST", f"/element/{next(iter(field.values()))}/value", {"text": text})

    def key(self, name):
        if name not in ("Enter", "Backspace"):
            raise ValueError("This key is not available on iPhone")
        self.type({"Enter": "\n", "Backspace": "\b"}[name])

    def button(self, name):
        if name != "home":
            raise ValueError("iPhone has only the Home action. Swipe from the left edge to go back.")
        self.ask("POST", "/execute/sync", {"script": "mobile: pressButton", "args": [{"name": "home"}]})
        until = time.monotonic() + 3  # iOS still names the app while it closes. Without this the next touch would pass the check and land on the Home screen.
        while self.front() == self.app and time.monotonic() < until:
            time.sleep(.1)

    def rotate(self, orientation):
        try:
            self.ask("POST", "/orientation", {"orientation": orientation.upper()})
        except ValueError as error:
            raise ValueError("The app on screen does not turn this way." if self.input == "ready" else str(error)) from None
        self.measure()

    def elements(self):
        root = ET.fromstring(self.ask("GET", "/source"))
        return [{"text": node.get("label") or "", "id": node.get("name") or "", "shown": " ".join(filter(None, (node.get("label"), node.get("value")))),
                 "box": [int(float(node.get(k) or 0)) for k in ("x", "y", "width", "height")]} for node in root.iter()
                if node.get("visible") != "false" and node.tag != "XCUIElementTypeApplication" and (node.get("label") or node.get("name"))]

    def describe(self, fields):
        return described(self.elements(), fields["x"], fields["y"])

    def front(self):
        return self.ask("POST", "/execute/sync", {"script": "mobile: activeAppInfo", "args": []}).get("bundleId")

    def private(self):
        try:
            return self.front() != self.app or bool(self.ask("POST", "/elements", {"using": "class name", "value": "XCUIElementTypeSecureTextField"}))
        except ValueError:
            if self.input != "ready":
                raise
            return True

    def record(self, path):
        process = subprocess.Popen([shutil.which("xcrun", path=self.env["PATH"]), "simctl", "io", self.udid, "recordVideo", "--codec=h264", "--force", str(path)],
                                   env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stop():
            process.send_signal(signal.SIGINT)  # simctl finishes the file on an interrupt.
            process.wait(timeout=30)
        return stop

    def logs(self):
        place = devices.simctl(self.env, "get_app_container", self.udid, self.app, "app").decode().strip()
        name = pathlib.Path(place).name.replace('"', "")
        return devices.simctl(self.env, "spawn", self.udid, "log", "show", "--last", "3m", "--style", "compact", "--predicate",
                              f'processImagePath CONTAINS "/{name}/"', timeout=60).decode(errors="replace")

    def close(self):
        self.stopped.set()
        if self.session:
            with contextlib.suppress(ValueError, OSError):
                self.call("DELETE", self.session, timeout=15)
            self.session = None
        if self.server and self.server.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.server.pid, signal.SIGTERM)
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.server.wait(timeout=10)


class Screen:
    def __init__(self, project, device, driver):
        self.project, self.device, self.driver, self.frames, self.watched = project, device, driver, adm_live.Frames(), 0
        self.lock, self.problem, self.recording, self.failures = threading.Lock(), None, None, 0
        threading.Thread(target=self.watch, daemon=True).start()

    def running(self):
        return not self.frames.stop_event.is_set()

    def watch(self):
        """Pictures are taken only while someone looks."""
        while self.running():
            if time.monotonic() - self.frames.viewed > WATCHED:
                self.frames.stop_event.wait(.2)
                continue
            try:
                # shortcut: a stream that fails twice in a row gives way to single pictures for good, revisit if a device recovers.
                pictures = self.driver.pictures() if self.failures < 2 else None
                if pictures is None:
                    self.frames.put(self.driver.picture())
                for frame in pictures or ():
                    self.frames.put(frame)
                    if frame.startswith(b"\xff\xd8"):
                        self.failures = 0  # Video works. A single picture proves nothing.
                    if not self.running() or time.monotonic() - self.frames.viewed > WATCHED:
                        break
                self.problem = None
            except (ValueError, OSError) as error:
                self.problem, self.failures = str(error) if type(error) is ValueError else "The screen stopped. Trying again.", self.failures + 1
                self.frames.stop_event.wait(1)
            finally:
                self.driver.rest()

    def record(self, on):
        if on == bool(self.recording):
            return
        if on:
            folder = pathlib.Path.home() / "Movies/ADM"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{re.sub(r'[^A-Za-z0-9]+', '-', self.device['name'])}-{time.strftime('%Y%m%d-%H%M%S')}.mp4"
            self.recording = (self.driver.record(path), path, time.monotonic())
        else:
            stop, path, _ = self.recording
            self.recording = None
            stop()
            self.saved = str(path)

    def quit(self):
        if self.recording:
            with contextlib.suppress(ValueError, OSError, subprocess.TimeoutExpired):
                self.record(False)
        self.frames.stop_event.set()
        self.driver.close()


def validate(operation, fields):
    if operation not in OPERATIONS or not isinstance(fields, dict) or set(fields) != {"device", *OPERATIONS[operation]} or not isinstance(fields["device"], str):
        raise ValueError("Choose a supported device action with exact fields")
    for name in {"x", "y", "x2", "y2"} & set(fields):
        integer(fields[name], 0, 8191, "Position")
    for name in {"dx", "dy"} & set(fields):
        integer(fields[name], -5000, 5000, "Scroll distance")
    if "text" in fields and not (isinstance(fields["text"], str) and 1 <= len(fields["text"]) <= 1000):
        raise ValueError("Enter up to 1,000 characters")
    if (operation == "button" and fields["name"] not in BUTTONS or operation == "rotate" and fields["orientation"] not in ("portrait", "landscape")
            or operation == "key" and fields["key"] not in {*KEYS, "SelectAll"} or operation == "record" and type(fields["on"]) is not bool):
        raise ValueError("Choose a supported key, button or orientation")
    if operation == "click_on" and not (isinstance(fields["element"], dict) and set(fields["element"]) == {"text", "id", "nth"} and type(fields["element"]["nth"]) is int):
        raise ValueError("Name one element")
    if operation == "check" and fields["kind"] not in ("shows", "hides"):
        raise ValueError("Check a text")


class Screens:
    """Open device screens, one per project and device."""
    def __init__(self):
        self.items, self.guard, self.recorder = {}, threading.Lock(), None

    @staticmethod
    def key(project, fields):
        return f"{project}-{fields['device']}"

    def frames(self, key):
        screen = self.items.get(key)
        return screen.frames if screen and screen.running() else None

    def busy(self):
        for screen in list(self.items.values()):
            if screen.running() and screen.recording and time.monotonic() - screen.recording[2] > RECORDING:
                with contextlib.suppress(ValueError, OSError, subprocess.TimeoutExpired):
                    screen.record(False)
            if screen.running() and screen.frames.unused():
                screen.quit()
            elif time.monotonic() - screen.frames.viewed > WATCHED:
                screen.driver.rest()  # A still screen sends nothing, so the reader cannot notice by itself.
        return any(screen.running() for screen in list(self.items.values()))

    def close(self):
        for screen in list(self.items.values()):
            screen.quit()

    def status(self, screen):
        if not screen or not screen.running():
            return {"state": "closed"}
        return {"state": "open", "size": screen.driver.size, "input": screen.driver.input, "problem": screen.problem, "recording": bool(screen.recording),
                "saved": getattr(screen, "saved", None)}

    def operate(self, project, operation, fields, agent=True):
        validate(operation, fields)
        identifier, key = fields["device"], self.key(project, fields)
        row = devices.allowed(project, identifier, agent, None)
        if agent and operation in OWNER_ONLY and not (operation == "record" and agent == "always"):
            raise ValueError(f"Only the owner can use {operation}.")
        with self.guard:
            screen = self.items.get(key)
            if operation == "open" and not (screen and screen.running()):
                from adm_worker import configured_env
                env = configured_env()
                device = devices.find(env, identifier)
                if not device["booted"]:
                    raise ValueError("Start the simulator first")
                driver = (Android if device["platform"] == "android" else Iphone)(env, device, devices.app_id(row, device["platform"]))
                screen = self.items[key] = Screen(project, device, driver)
        if operation in ("open", "status"):
            return self.status(screen)
        if not screen or not screen.running():
            raise ValueError("Open the device screen first")
        screen.frames.used = time.monotonic()
        with screen.lock:
            if operation == "close":
                screen.quit()
                return self.status(screen)
            with database() as db:
                if operation not in ("screenshot", "logs") and db.execute(
                        f"SELECT 1 FROM jobs WHERE project=? AND kind='device_lab' AND state IN {ACTIVE}", (project,)).fetchone():
                    raise ValueError("A Device Lab job is using the devices. Wait for it to finish.")
            if agent:
                if operation != "record" or fields["on"]:  # Stopping a recording shows nothing, and must work on any screen.
                    self.look(screen.driver)
                host.audit(project, "device_" + operation, device=identifier, by="agent")
            note = self.recorder and self.recorder(project, identifier, operation, fields, agent, screen.driver)
            result = self.act(screen, "enter" if agent and operation == "type" else operation, fields)
            if note:
                note()
            if agent and result is not None:
                devices.allowed(project, identifier, agent, None)  # The owner may have taken over meanwhile.
                self.look(screen.driver)
            return self.status(screen) if result is None else result

    @staticmethod
    def look(driver):
        """Stop an agent on anything private, and tell it when ADM could not find out."""
        if found := driver.private():
            raise ValueError(found if isinstance(found, str) else PRIVATE)

    def act(self, screen, operation, fields):
        driver, point = screen.driver, [fields.get(name) for name in ("x", "y", "x2", "y2")]
        if operation == "screenshot":
            shot = devices.capture(driver.env, screen.device)
            driver.pixels = (shot["width"], shot["height"])
            return {**shot, "coordinates": list(driver.size if driver.input == "ready" and driver.size[0] else (shot["width"], shot["height"]))}
        if operation in ("click_on", "check", "texts"):
            found = driver.elements()
            if operation == "click_on":
                wanted = fields["element"]
                same = [e["box"] for e in found if (e["text"], e["id"]) == (wanted["text"], wanted["id"])][wanted["nth"]:][:1]
                for x, y, width, height in same:
                    driver.click(x + width // 2, y + height // 2)
                return {"found": bool(same)}
            shown = " ".join(" ".join(e["shown"] for e in found).split())
            return {"text": adm_live.clean(shown)[:3000]} if operation == "texts" else {"holds": (fields["text"] in shown) == (fields["kind"] == "shows")}
        if operation == "logs":
            return {"lines": [adm_live.clean(line)[:400] for line in driver.logs().splitlines()[-200:]]}
        if operation == "record":
            screen.record(fields["on"])
        elif operation == "scroll":  # The content follows the finger, so a scroll down is a swipe up.
            if not driver.size[0]:
                driver.picture()
            ends = [max(1, min(limit - 2, start - distance)) for start, distance, limit in zip(point[:2], (fields["dx"], fields["dy"]), driver.size)]
            driver.drag(*point[:2], *ends)
        elif operation == "drag":
            driver.drag(*point)
        elif operation == "click":
            driver.click(*point[:2])
        elif operation == "enter":  # Appium checks on its own that the text arrives.
            (driver.type_checked if isinstance(driver, Android) else driver.type)(fields["text"])
        else:
            getattr(driver, operation)(fields[OPERATIONS[operation][0]])
        return None
