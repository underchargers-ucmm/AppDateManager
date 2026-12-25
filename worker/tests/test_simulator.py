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
import adm_simulator as simulator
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
elif command != "terminate":
    sys.exit("unexpected " + command)
home.write_text(json.dumps(state))
'''
PNG = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", 1206, 2622) + b"\x08\x06\x00\x00\x00"


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        for module in (store, worker, host, simulator):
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
        self.env = {"PATH": f"{tools}:{os.environ['PATH']}", "FAKE_SIMULATORS": str(self.file), "FAKE_PNG": PNG.hex()}
        with store.database() as db:
            self.shop, self.other = (store.save_project(db, {"name": name, "repo": folder.name, "adapter": "expo",
                                                             "env": {"IOS_BUNDLE_IDENTIFIER": APP}})["id"] for name in ("Shop", "Other"))

    def agent(self, action, device=ONE, **fields):
        return simulator.operate(self.shop, action, device, fields, self.env, agent=True)

    def owner(self, action, device=ONE, **fields):
        return simulator.operate(self.shop, action, device, fields, self.env)

    def state(self, udid):
        return next(d for rows in json.loads(self.file.read_text()).values() for d in rows if d["udid"] == udid)

    def test_lists_only_iphone_simulators(self):
        rows = simulator.status(self.shop, self.env)["simulators"]
        self.assertEqual([(r["id"], r["platform"], r["kind"], r["runtime"], r["booted"]) for r in rows],
                         [(ONE, "ios", "simulator", "iOS 26.2", False), (TWO, "ios", "simulator", "iOS 26.2", True)])

    def test_a_mac_without_xcode_says_so(self):
        with self.assertRaisesRegex(ValueError, "Install Xcode"):
            simulator.status(self.shop, {**self.env, "PATH": str(self.root)})

    def test_a_simulator_belongs_to_one_project(self):
        simulator.assign(self.shop, [ONE], self.env)
        with self.assertRaisesRegex(ValueError, "assigned to Shop"):
            simulator.assign(self.other, [ONE], self.env)
        with self.assertRaisesRegex(ValueError, "exact simulators"):
            simulator.assign(self.shop, [WATCH], self.env)
        self.assertEqual([r["assigned"] for r in simulator.status(self.shop, self.env)["simulators"]], [True, False])
        self.assertEqual([r["assigned"] for r in simulator.status(self.other, self.env)["simulators"]], [False, False])

    def test_unassigned_simulators_cannot_be_controlled(self):
        for run in (self.owner, self.agent):
            with self.assertRaisesRegex(ValueError, "Assign this simulator"):
                run("boot")
        self.assertEqual(self.state(ONE)["state"], "Shutdown")

    def test_agents_need_the_owner_to_hand_over_and_lose_control_at_once(self):
        simulator.assign(self.shop, [ONE], self.env)
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("boot")
        simulator.set_agents(self.shop, True)
        self.assertEqual(self.agent("boot"), {"performed": "boot", "device": ONE})
        self.assertTrue(self.agent("screenshot")["png"])
        simulator.set_agents(self.shop, False)
        with self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("screenshot")
        self.assertTrue(self.owner("screenshot")["png"])

    def test_a_screen_captured_while_the_owner_takes_over_is_discarded(self):
        simulator.assign(self.shop, [ONE], self.env)
        simulator.set_agents(self.shop, True)
        self.agent("boot")
        capture = simulator.capture

        def taken_over(*args):
            result = capture(*args)
            simulator.set_agents(self.shop, False)
            return result
        with patch.object(simulator, "capture", taken_over), self.assertRaisesRegex(ValueError, "owner has control"):
            self.agent("screenshot")

    def test_changing_the_assignment_takes_control_back(self):
        simulator.assign(self.shop, [ONE], self.env)
        simulator.set_agents(self.shop, True)
        simulator.assign(self.shop, [ONE, TWO], self.env)
        self.assertFalse(simulator.status(self.shop, self.env)["agents"])

    def test_only_a_simulator_adm_started_is_shut_down(self):
        simulator.assign(self.shop, [ONE, TWO], self.env)
        with self.assertRaisesRegex(ValueError, "did not start"):
            self.owner("shutdown", TWO)
        self.owner("boot")
        rows = {r["id"]: r["started_by_adm"] for r in simulator.status(self.shop, self.env)["simulators"]}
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
        simulator.assign(self.shop, [TWO], self.env)
        self.owner("boot", TWO)
        self.assertFalse(simulator.status(self.shop, self.env)["simulators"][1]["started_by_adm"])

    def test_only_the_projects_own_app_is_launched(self):
        simulator.assign(self.shop, [ONE, TWO], self.env)
        with self.assertRaisesRegex(ValueError, "Start the simulator"):
            self.owner("launch")
        self.owner("boot")
        self.owner("launch")
        self.owner("terminate")
        calls = pathlib.Path(str(self.file) + ".calls").read_text().splitlines()
        self.assertIn(f"launch {ONE} {APP}", calls)
        self.assertIn(f"terminate {ONE} {APP}", calls)
        with self.assertRaisesRegex(ValueError, "Install the app on this simulator") as caught:
            self.owner("launch", TWO)
        self.assertNotIn("SECRET-DETAIL", str(caught.exception))
        with store.database() as db:
            store.save_project(db, {**store.project_row(db, self.shop), "env": {}})
        with self.assertRaisesRegex(ValueError, "IOS_BUNDLE_IDENTIFIER"):
            self.owner("launch")

    def test_appearance_and_exact_fields(self):
        simulator.assign(self.shop, [ONE], self.env)
        self.owner("boot")
        self.owner("appearance", style="dark")
        self.assertEqual(self.state(ONE)["appearance"], "dark")
        for action, fields in (("appearance", {}), ("appearance", {"style": "blue"}), ("boot", {"style": "dark"}), ("erase", {}), ("spawn", {})):
            with self.assertRaisesRegex(ValueError, "supported simulator action"):
                self.owner(action, **fields)

    def test_screenshot_is_checked_and_leaves_no_file(self):
        simulator.assign(self.shop, [ONE], self.env)
        self.owner("boot")
        before = set(self.root.rglob("*"))
        shot = self.owner("screenshot")
        self.assertEqual((base64.b64decode(shot["png"]), shot["width"], shot["height"]), (PNG, 1206, 2622))
        self.assertEqual(set(self.root.rglob("*.png")) - before, set())
        self.env["FAKE_PNG"] = b"not an image".hex()
        with self.assertRaisesRegex(ValueError, "PNG"):
            self.owner("screenshot")

    def test_changes_are_audited_but_the_owners_live_view_is_not(self):
        simulator.assign(self.shop, [ONE], self.env)
        self.owner("boot")
        self.owner("screenshot")
        simulator.set_agents(self.shop, True)
        self.agent("screenshot")
        rows = [json.loads(line) for line in (self.root / "host-audit.jsonl").read_text().splitlines()]
        self.assertEqual([(r["operation"], r["by"]) for r in rows], [("simulator_boot", "owner"), ("simulator_screenshot", "agent")])

    def test_a_new_operation_is_never_granted_by_upgrading(self):
        self.assertIn("control_simulator", permissions.OPERATIONS)
        self.assertNotIn("control_simulator", permissions.FULL | permissions.ROUTINE | permissions.STANDARD)

    def test_desktop_actions(self):
        with patch.object(worker, "configured_env", lambda extra=None: self.env):
            worker.call("simulators_assign", {"project": self.shop, "simulators": [ONE]})
            worker.call("simulators_control", {"project": self.shop, "device": ONE, "operation": "boot"})
            self.assertTrue(worker.call("simulators_agents", {"project": self.shop, "allowed": True})["agents"])
            self.assertTrue(worker.call("simulators_status", {"project": self.shop})["simulators"][0]["booted"])


if __name__ == "__main__":
    unittest.main()
