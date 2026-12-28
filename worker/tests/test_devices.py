"""iPhone simulators: exact assignment, owner control, and nothing ADM did not start is ever shut down."""
import base64
import json
import os
import pathlib
import struct
import tempfile
import unittest
from unittest.mock import patch

import adm_host as host
import adm_permissions as permissions
import adm_devices as devices
import adm_store as store
import adm_worker as worker

ONE, TWO, WATCH = ("11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333")
APP = "com.example.shop"
# A stand-in for xcrun that keeps simulator state in a file, so each test sees the effect of the real command line.
XCRUN = '''#!/usr/bin/env python3
import json, os, pathlib, sys, time
home = pathlib.Path(os.environ["FAKE_SIMULATORS"])
state = json.loads(home.read_text())
args = sys.argv[1:]
assert args[0] == "simctl"
command, rest = args[1], args[2:]
with open(str(home) + ".calls", "a") as calls:
    calls.write(" ".join(args[1:]) + "\\n")
if command == "list":
    assert rest == ["-j", "devices", "available"]
    print(json.dumps({"devices": state}))
    sys.exit()
device = next(d for rows in state.values() for d in rows if d["udid"] == rest[0])
if command == "boot":
    assert device["state"] == "Shutdown"
    device.update(state="Booted", lastBootedAt=str(time.time_ns()))
elif command == "shutdown":
    device["state"] = "Shutdown"
elif command == "launch":
    if rest[1] not in device.get("apps", []):
        sys.exit("The request was denied by service delegate. SECRET-DETAIL")
elif command == "io":
    assert rest[1:3] == ["screenshot", "--type=png"]
    pathlib.Path(rest[-1]).write_bytes(bytes.fromhex(os.environ["FAKE_PNG"]))
elif command == "ui":
    device["appearance"] = rest[2]
elif command == "bootstatus":
    assert device["state"] == "Booted"
elif command != "terminate":
    sys.exit("unexpected " + command)
new = home.with_name(f"{home.name}.{os.getpid()}")
new.write_text(json.dumps(state))
new.replace(home)  # In one step, so a test or a second command never reads half a file.
'''
PNG = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 1206, 2622) + b"\x08\x06\x00\x00\x00"


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # A stopped helper may still be closing its files.
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        for module in (store, worker, host, devices):
            handle = patch.object(module, "ROOT", self.root, create=True)
            handle.start()
            self.addCleanup(handle.stop)
        self.file = self.root / "simulators.json"
        self.file.write_text(json.dumps({
            "com.apple.CoreSimulator.SimRuntime.iOS-26-2": [
                {"udid": ONE, "name": "iPhone 17", "state": "Shutdown", "isAvailable": True, "apps": [APP]},
                {"udid": TWO, "name": "iPhone Air", "state": "Booted", "isAvailable": True, "lastBootedAt": "2026-12-25T01:00:00Z"}],
            "com.apple.CoreSimulator.SimRuntime.watchOS-26-2": [{"udid": WATCH, "name": "Watch", "state": "Shutdown", "isAvailable": True}]}))
        tools = self.root / "bin"
        tools.mkdir()
        (tools / "xcrun").write_text(XCRUN)
        (tools / "xcrun").chmod(0o755)
        (tools / "adb").write_text("#!/bin/sh\necho 'List of devices attached'\n")  # Not the devices of the Mac this runs on.
        (tools / "adb").chmod(0o755)
        self.env = {"PATH": f"{tools}:{os.environ['PATH']}", "FAKE_SIMULATORS": str(self.file), "FAKE_PNG": PNG.hex()}
        with store.database() as db:
            self.shop, self.other = (store.save_project(db, {"name": name, "repo": folder.name, "adapter": "expo",
                                                             "env": {"IOS_BUNDLE_IDENTIFIER": APP}})["id"] for name in ("Shop", "Other"))

    def agent(self, action, device=ONE, **fields):
        return devices.operate(self.shop, action, device, fields, self.env, agent=True)

    def owner(self, action, device=ONE, **fields):
        return devices.operate(self.shop, action, device, fields, self.env)

    def state(self, udid):
        return next(d for rows in json.loads(self.file.read_text()).values() for d in rows if d["udid"] == udid)

    def test_lists_only_iphone_simulators(self):
        rows = devices.status(self.shop, self.env)["devices"]
        self.assertEqual([(r["id"], r["platform"], r["kind"], r["runtime"], r["booted"]) for r in rows],
                         [(ONE, "ios", "simulator", "iOS 26.2", False), (TWO, "ios", "simulator", "iOS 26.2", True)])

    def test_a_simulator_version_for_one_model_is_listed_too(self):
        data = json.loads(self.file.read_text())
        data["com.apple.CoreSimulator.SimRuntime.iOS-27-2-iPhone19-4"] = [{"udid": "44444444-4444-4444-8444-444444444444", "name": "iPhone Duo", "state": "Shutdown"}]
        self.file.write_text(json.dumps(data))
        self.assertEqual(devices.status(self.shop, self.env)["devices"][-1]["runtime"], "iOS 27.2")

    def test_a_mac_without_xcode_says_so(self):
        with self.assertRaisesRegex(ValueError, "Install Xcode or the Android SDK"):
            devices.status(self.shop, {**self.env, "PATH": str(self.root)})

    def test_a_simulator_belongs_to_one_project(self):
        devices.assign(self.shop, [ONE], self.env)
        with self.assertRaisesRegex(ValueError, "assigned to Shop"):
            devices.assign(self.other, [ONE], self.env)
        with self.assertRaisesRegex(ValueError, "exact devices"):
            devices.assign(self.shop, [WATCH], self.env)
        self.assertEqual([r["assigned"] for r in devices.status(self.shop, self.env)["devices"]], [True, False])
        self.assertEqual([r["assigned"] for r in devices.status(self.other, self.env)["devices"]], [False, False])

    def test_an_agent_assigns_a_free_device_and_never_one_that_is_taken(self):
        find = lambda project: {row["id"]: row["assigned_to"] for row in devices.survey(project, self.env)["devices"]}
        self.assertEqual(find(self.shop), {ONE: None, TWO: None})
        devices.change(self.shop, ONE, True, self.env, "claude")
        self.assertEqual(find(self.other)[ONE], "Shop")
        with self.assertRaisesRegex(ValueError, "belongs to Shop"):
            devices.change(self.other, ONE, True, self.env, "gpt")
        with self.assertRaisesRegex(ValueError, "exact id"):
            devices.change(self.other, WATCH, True, self.env, "gpt")
        with self.assertRaisesRegex(ValueError, "not assigned"):
            devices.change(self.other, ONE, False, self.env, "gpt")
        devices.change(self.shop, ONE, False, self.env, "claude")
        devices.change(self.other, ONE, True, self.env, "gpt")
        devices.set_agents(self.other, True)
        devices.set_agents(self.other, False, owner=True)
        for on, device in ((True, TWO), (False, ONE)):
            with self.assertRaisesRegex(ValueError, "owner has control"):
                devices.change(self.other, device, on, self.env, "gpt")

    def test_the_older_device_lab_keeps_its_devices(self):
        with store.database() as db:
            store.put_setting(db, "device_lab:" + self.other, {"client": {"avd": None, "serial": ONE}, "tasker": {"avd": "Pair", "serial": "emulator-5560"}})
            self.assertEqual((devices.owner_of(db, ONE), devices.owner_of(db, "avd:Pair"), devices.owner_of(db, "avd:Pair", but=self.other)), (self.other, self.other, None))
        with self.assertRaisesRegex(ValueError, "belongs to Other"):
            devices.change(self.shop, ONE, True, self.env, "claude")

    def android(self, slow=False):
        """An SDK of stand-ins. The emulator lives until it is told to stop, and remembers its port."""
        tools, here = pathlib.Path(self.env["PATH"].split(":")[0]), self.root / "emu"
        here.mkdir()
        scripts = {"emulator": f"""#!/bin/sh
[ "$1" = -list-avds ] && {{ echo Shop-QA; echo Pair; exit; }}
echo "$2" > {here}/name; echo "$4" > {here}/port
trap 'rm -f {here}/port; exit' TERM
while [ -f {here}/port ]; do sleep .1; done
""", "adb": f"""#!/bin/sh
[ "$1" = devices ] && {{ echo 'List of devices attached'; [ -f {here}/port ] && echo "emulator-$(cat {here}/port) $([ -f {here}/stuck ] && echo unauthorized || echo device)"; exit 0; }}
shift 2; echo "$@" >> {here}/calls
[ "$1" = reconnect ] && {{ rm -f {here}/stuck; exit; }}; [ -f {here}/stuck ] && exit 1
case "$*" in "emu avd name") cat {here}/name; echo OK;; "emu kill") rm {here}/port;; *boot_completed*) echo {0 if slow else 1};; *getprop*) echo 16;;
install*) [ -f {here}/foreign ] && exit 1; echo Success;; esac
""", "apkanalyzer": "#!/bin/sh\ncase $3 in *own.apk) echo com.example.shop;; *) echo com.other;; esac\n"}
        for name, text in scripts.items():
            (tools / name).write_text(text)
            (tools / name).chmod(0o755)
        self.addCleanup(lambda: (here / "port").unlink(missing_ok=True))
        with store.database() as db:
            project = store.project_row(db, self.shop)
            store.save_project(db, {**project, "android": {**project["android"], "package": "com.example.shop"}})
        return here

    def test_an_emulator_that_is_off_is_started_used_and_shut_down(self):
        here, device = self.android(), "avd:Shop-QA"
        with store.database() as db:
            store.put_setting(db, "device_lab:" + self.other, {"client": {"avd": "Pair", "serial": "emulator-5554"}})
        self.assertEqual({r["name"]: r["booted"] for r in devices.discover(self.env) if r["platform"] == "android"}, {"Shop-QA": False, "Pair": False})
        devices.assign(self.shop, [device], self.env)
        with self.assertRaisesRegex(ValueError, "Start the device"):
            self.owner("install", device, path="x")
        self.assertEqual(self.owner("boot", device), {"performed": "boot", "device": device})
        self.assertEqual((here / "port").read_text().strip(), "5556")  # 5554 belongs to the pair of the other project.
        own, other = self.root / "own.apk", self.root / "other.apk"
        own.touch(); other.touch()
        with self.assertRaisesRegex(ValueError, "com.other, not this"):
            self.owner("install", device, path=str(other))
        with self.assertRaisesRegex(ValueError, "Always allow"):
            devices.set_agents(self.shop, True)
            self.agent("install", device, path=str(own))
        self.owner("install", device, path=str(own))
        self.assertIn(f"install -r {own}", (here / "calls").read_text())
        (here / "foreign").touch()
        with self.assertRaisesRegex(ValueError, "does not remove it"):
            self.owner("install", device, path=str(own))
        self.owner("shutdown", device)
        self.assertFalse((here / "port").exists())

    def test_an_emulator_that_adb_reached_too_early_is_connected_again(self):
        here, device = self.android(), "avd:Shop-QA"
        (here / "stuck").touch()
        devices.assign(self.shop, [device], self.env)
        with patch.object(devices, "WAIT", 5):
            self.assertEqual(self.owner("boot", device), {"performed": "boot", "device": device})
        self.owner("shutdown", device)

    def test_an_emulator_that_someone_else_started_stays_on_and_a_slow_one_says_so(self):
        here, device = self.android(slow=True), "avd:Shop-QA"
        devices.assign(self.shop, [device], self.env)
        with patch.object(devices, "WAIT", 1):
            self.assertFalse(self.owner("boot", device)["ready"])
        with store.database() as db:
            store.put_setting(db, devices.STARTED, {device: os.getpid()})  # A number that now belongs to another program.
        with self.assertRaisesRegex(ValueError, "did not start"):
            self.owner("shutdown", device)
        self.assertTrue((here / "port").exists())

    def test_unassigned_simulators_cannot_be_controlled(self):
        for run in (self.owner, self.agent):
            with self.assertRaisesRegex(ValueError, "Assign this device"):
                run("boot")
        self.assertEqual(self.state(ONE)["state"], "Shutdown")

    def test_agents_need_the_owner_to_hand_over_and_lose_control_at_once(self):
        devices.assign(self.shop, [ONE], self.env)
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("boot")
        devices.set_agents(self.shop, True)
        self.assertEqual(self.agent("boot"), {"performed": "boot", "device": ONE})
        self.assertTrue(self.agent("screenshot")["png"])
        devices.set_agents(self.shop, False)
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("screenshot")
        self.assertTrue(self.owner("screenshot")["png"])

    def test_a_screen_captured_while_the_owner_takes_over_is_discarded(self):
        devices.assign(self.shop, [ONE], self.env)
        devices.set_agents(self.shop, True)
        self.agent("boot")
        capture = devices.capture

        def taken_over(*args):
            result = capture(*args)
            devices.set_agents(self.shop, False)
            return result
        with patch.object(devices, "capture", taken_over), self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("screenshot")

    def test_changing_the_assignment_takes_control_back(self):
        devices.assign(self.shop, [ONE], self.env)
        devices.set_agents(self.shop, True)
        devices.assign(self.shop, [ONE, TWO], self.env)
        self.assertFalse(devices.status(self.shop, self.env)["agents"])

    def test_only_a_simulator_adm_started_is_shut_down(self):
        devices.assign(self.shop, [ONE, TWO], self.env)
        with self.assertRaisesRegex(ValueError, "did not start"):
            self.owner("shutdown", TWO)
        self.owner("boot")
        rows = {r["id"]: r["started_by_adm"] for r in devices.status(self.shop, self.env)["devices"]}
        self.assertEqual(rows, {ONE: True, TWO: False})
        self.owner("shutdown")
        self.assertEqual((self.state(ONE)["state"], self.state(TWO)["state"]), ("Shutdown", "Booted"))
        # Someone else starts it again: it is no longer ADM's to stop.
        data = json.loads(self.file.read_text())
        data["com.apple.CoreSimulator.SimRuntime.iOS-26-2"][0].update(state="Booted", lastBootedAt="later")
        self.file.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "did not start"):
            self.owner("shutdown")

    def test_boot_leaves_a_running_simulator_and_its_owner_alone(self):
        devices.assign(self.shop, [TWO], self.env)
        self.owner("boot", TWO)
        self.assertFalse(devices.status(self.shop, self.env)["devices"][1]["started_by_adm"])

    def test_only_the_projects_own_app_is_launched(self):
        devices.assign(self.shop, [ONE, TWO], self.env)
        with self.assertRaisesRegex(ValueError, "Start the device"):
            self.owner("launch")
        self.owner("boot")
        self.owner("launch")
        self.owner("terminate")
        calls = pathlib.Path(str(self.file) + ".calls").read_text().splitlines()
        self.assertIn(f"launch {ONE} {APP}", calls)
        self.assertIn(f"terminate {ONE} {APP}", calls)
        with self.assertRaisesRegex(ValueError, "Install the app on this device") as caught:
            self.owner("launch", TWO)
        self.assertNotIn("SECRET-DETAIL", str(caught.exception))
        with store.database() as db:
            store.save_project(db, {**store.project_row(db, self.shop), "env": {}})
        with self.assertRaisesRegex(ValueError, "IOS_BUNDLE_IDENTIFIER"):
            self.owner("launch")

    def test_appearance_and_exact_fields(self):
        devices.assign(self.shop, [ONE], self.env)
        self.owner("boot")
        self.owner("appearance", style="dark")
        self.assertEqual(self.state(ONE)["appearance"], "dark")
        for action, fields in (("appearance", {}), ("appearance", {"style": "blue"}), ("boot", {"style": "dark"}), ("erase", {}), ("spawn", {})):
            with self.assertRaisesRegex(ValueError, "supported device action"):
                self.owner(action, **fields)

    def test_screenshot_is_checked_and_leaves_no_file(self):
        devices.assign(self.shop, [ONE], self.env)
        self.owner("boot")
        before = set(self.root.rglob("*"))
        shot = self.owner("screenshot")
        self.assertEqual((base64.b64decode(shot["png"]), shot["width"], shot["height"]), (PNG, 1206, 2622))
        self.assertEqual(set(self.root.rglob("*.png")) - before, set())
        self.env["FAKE_PNG"] = b"not an image".hex()
        with self.assertRaisesRegex(ValueError, "PNG"):
            self.owner("screenshot")

    def test_changes_are_audited_but_the_owners_live_view_is_not(self):
        devices.assign(self.shop, [ONE], self.env)
        self.owner("boot")
        self.owner("screenshot")
        devices.set_agents(self.shop, True)
        self.agent("screenshot")
        rows = [json.loads(line) for line in (self.root / "host-audit.jsonl").read_text().splitlines()]
        self.assertEqual([(r["operation"], r["by"]) for r in rows], [("device_boot", "owner"), ("device_screenshot", "agent")])

    def test_a_new_operation_is_never_granted_by_upgrading(self):
        self.assertIn("control_device", permissions.OPERATIONS)
        self.assertNotIn("control_device", permissions.FULL | permissions.ROUTINE | permissions.STANDARD)

    def test_desktop_actions(self):
        with patch.object(worker, "configured_env", lambda extra=None: self.env):
            worker.call("devices_assign", {"project": self.shop, "devices": [ONE]})
            worker.call("devices_control", {"project": self.shop, "device": ONE, "operation": "boot"})
            self.assertTrue(worker.call("devices_agents", {"project": self.shop, "allowed": True})["agents"])
            self.assertTrue(worker.call("devices_status", {"project": self.shop})["devices"][0]["booted"])


if __name__ == "__main__":
    unittest.main()
