import pathlib
import struct
import tempfile
from unittest import mock
import sys
import unittest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import adm_device_lab as lab
import adm_store
from adm_device_lab import parse_devices, validate_pair, verification_rows

class DeviceLabTests(unittest.TestCase):
    def test_foreground_is_bound_to_the_primary_display(self):
        import adm_device_lab as device_lab
        run = object.__new__(device_lab.LabRun)
        run.package = "example.app"
        for primary, secondary in (("example.app", "other.app"), ("other.app", "example.app")):
            run.text = lambda *_: (f"Display #2 (activities)\n topResumedActivity={secondary}/.Main\n"
                                   f"Display #0 (activities)\n topResumedActivity={primary}/.Main")
            if primary == run.package:
                self.assertEqual(run.foreground([]), {run.package})
            else:
                with self.assertRaises(ValueError):
                    run.foreground([])

    def test_profiles(self):
        pair = {"client": {"avd": "Client", "serial": "emulator-5554"}, "tasker": {"avd": "Tasker", "serial": "emulator-5556"}}
        self.assertEqual(validate_pair(pair), pair)
        pair["tasker"]["serial"] = pair["client"]["serial"]
        with self.assertRaises(ValueError):
            validate_pair(pair)
    def test_no_credentials(self):
        with self.assertRaises(ValueError):
            validate_pair({"client": {"avd": "a", "serial": "emulator-5554", "password": "x"}, "tasker": {"avd": "b", "serial": "emulator-5556"}})
    def test_inventory(self):
        self.assertEqual(parse_devices("List of devices attached\nemulator-5554\tdevice\n")[0]["serial"], "emulator-5554")
    def test_verification_requires_current_receipt_and_pins(self):
        config = {"package":"com.example.app", "sha1":"a"*40, "sha256":"b"*64, "version_floor":3}
        receipt = {"sha":"old","metadata":{**config,"version_code":4}}
        rows = verification_rows(config,"new",True,receipt,{"java":False})
        self.assertEqual([row["status"] for row in rows], ["passed","external","configured","configured","pending","blocked"])
        receipt["sha"] = "new"
        rows = verification_rows(config,"new",True,receipt,{"java":True})
        self.assertEqual([row["status"] for row in rows], ["passed","external","passed","passed","passed","passed"])


    def test_physical_devices_are_explicit_and_distinct(self):
        pair = {"client":{"avd":"","serial":"usb-phone-1"},"tasker":{"avd":"","serial":"192.168.1.20:5555"}}
        self.assertEqual(validate_pair(pair), pair)
        pair["client"]["serial"] = "emulator-invalid"
        with self.assertRaises(ValueError):
            validate_pair(pair)

    def test_scenario_rejects_unbounded_actions_or_shell_input(self):
        self.assertEqual(lab.validate_steps([{"role":"client","action":"gps","latitude":14.5,"longitude":121.0}])[0]["action"], "gps")
        for bad in [
            {"role":"client","action":"shell","command":"id"},
            {"role":"other","action":"screenshot"},
            {"role":"client","action":"tap","x":True,"y":1},
            {"role":"client","action":"gps","latitude":91,"longitude":0},
            {"role":"client","action":"gps","latitude":float("nan"),"longitude":0},
            {"role":"client","action":"text","text":"foo;id"},
            {"role":"client","action":"text","text":"$(id)"},
            {"role":"client","action":"wait","seconds":31},
            {"role":"client","action":"permission","permission":"root","granted":True},
            {"role":"client","action":"tap","x":5,"y":5,"serial":"other-device"},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                lab.validate_steps([bad])
        with self.assertRaises(ValueError):
            lab.validate_steps([{"role":"client","action":"screenshot"}]*61)

    def test_gps_seed_validation_and_scope(self):
        step = {"role": "client", "action": "gps_seed", "latitude": 14.5, "longitude": 121}
        clear = {"role": "client", "action": "gps_seed_clear"}
        self.assertEqual(lab.validate_steps([step, clear]), [step, clear])
        self.assertIn("gps_seed", lab.EMULATOR_ONLY)
        self.assertIn("gps_seed_clear", lab.EMULATOR_ONLY)
        self.assertNotIn("gps_seed", lab.NO_ARTIFACT)
        self.assertIn("gps_seed_clear", lab.NO_ARTIFACT)
        for value in (float("inf"), float("nan"), 91, True, "14"):
            with self.assertRaises(ValueError):
                lab.validate_steps([dict(step, latitude=value)])

    def test_gps_seed_persistence_and_assignment_isolation(self):
        pair = {"client": {"avd": "Client", "serial": "emulator-5554"}, "tasker": {"avd": "Tasker", "serial": "emulator-5556"}}
        with tempfile.TemporaryDirectory() as root, mock.patch.object(adm_store, "ROOT", pathlib.Path(root)):
            with adm_store.database() as db:
                project = adm_store.save_project(db, {"name": "Lab", "repo": root, "adapter": "android"})
                adm_store.put_setting(db, "device_lab:" + project["id"], pair)
                adm_store.put_setting(db, "device_lab_enabled:" + project["id"], True)
            instance = object.__new__(lab.LabRun)
            instance.project, instance.pair = project, pair
            point = {"latitude": 14.5, "longitude": 121}
            instance.save_gps_seed("client", point)
            self.assertEqual(instance.saved_gps_seed("client"), {**point, "row": pair["client"]})
            self.assertIsNone(instance.saved_gps_seed("tasker"))
            with adm_store.database() as db:
                adm_store.put_setting(db, "device_lab_enabled:" + project["id"], False)
            self.assertIsNone(instance.saved_gps_seed("client"))
            with self.assertRaises(ValueError):
                instance.save_gps_seed("client", point)
            with adm_store.database() as db:
                adm_store.put_setting(db, "device_lab_enabled:" + project["id"], True)
            instance.save_gps_seed("client", None)
            self.assertIsNone(instance.saved_gps_seed("client"))
            phone = {**pair, "client": {"avd": "", "serial": "usb-phone"}}
            instance.pair = phone
            with self.assertRaises(ValueError):
                instance.save_gps_seed("client", point)

    def test_two_gps_presets_are_independent_and_clear_together(self):
        pair = {"client": {"avd": "Client", "serial": "emulator-5554"}, "tasker": {"avd": "Tasker", "serial": "emulator-5556"}}
        a = {"latitude": 14.5, "longitude": 121}
        b = {"latitude": 14.6, "longitude": 121.1}
        with tempfile.TemporaryDirectory() as root, mock.patch.object(adm_store, "ROOT", pathlib.Path(root)):
            with adm_store.database() as db:
                project = adm_store.save_project(db, {"name": "Lab", "repo": root, "adapter": "android"})
                adm_store.put_setting(db, "device_lab:" + project["id"], pair)
                adm_store.put_setting(db, "device_lab_enabled:" + project["id"], True)
            instance = object.__new__(lab.LabRun)
            instance.project, instance.pair = project, pair
            instance.save_gps_seed("tasker", a)
            instance.save_gps_seed("tasker", b, "b")
            instance.save_gps_seed("client", b)
            self.assertEqual(instance.saved_gps_seed("tasker"), {**a, "row": pair["tasker"]})
            self.assertEqual(instance.saved_gps_seed("tasker", "b"), {**b, "row": pair["tasker"]})
            self.assertIsNone(instance.saved_gps_seed("client", "b"))
            instance.save_gps_seed("tasker", None)
            self.assertIsNone(instance.saved_gps_seed("tasker"))
            self.assertIsNone(instance.saved_gps_seed("tasker", "b"))
            self.assertIsNotNone(instance.saved_gps_seed("client"))

    def test_gps_preset_actions_require_verified_emulator_and_ack(self):
        step = {"role": "tasker", "action": "gps_seed_b", "latitude": 14.6, "longitude": 121.1}
        apply = {"role": "tasker", "action": "gps_seed_apply", "slot": "b"}
        self.assertEqual(lab.validate_steps([step, apply]), [step, apply])
        for action in ("gps_seed_b", "gps_seed_apply"):
            self.assertIn(action, lab.EMULATOR_ONLY)
            self.assertNotIn(action, lab.NO_ARTIFACT)
        with self.assertRaises(ValueError):
            lab.validate_steps([dict(apply, slot="c")])
        instance = mock.Mock()
        instance.pair = {"tasker": {"avd": "Tasker", "serial": "emulator-5556"}}
        base = ["adb", "-s", "emulator-5556"]
        instance.require_device.return_value = base
        instance.saved_gps_seed.return_value = step
        lab.LabRun.step(instance, step, 1)
        instance.save_gps_seed.assert_called_once_with("tasker", step, "b")
        instance.save_gps_seed.reset_mock()
        lab.LabRun.step(instance, apply, 2)
        instance.inject_gps.assert_called_with(base, step)
        instance.save_gps_seed.assert_not_called()
        instance.saved_gps_seed.return_value = None
        with self.assertRaises(ValueError):
            lab.LabRun.step(instance, apply, 3)
        instance.inject_gps.side_effect = ValueError("Rejected")
        with self.assertRaises(ValueError):
            lab.LabRun.step(instance, step, 4)
        instance.save_gps_seed.assert_not_called()

    def test_gps_seed_restore_ack_and_no_route_override(self):
        instance = mock.Mock()
        instance.text.return_value = "OK"
        instance.report = {"simulated": False}
        lab.LabRun.inject_gps(instance, ["adb", "-s", "emulator-5554"], {"latitude": 14.5, "longitude": 121})
        instance.text.assert_called_once_with(["adb", "-s", "emulator-5554", "emu", "geo", "fix", "121", "14.5"], "Inject simulated emulator location")
        self.assertTrue(instance.report["simulated"])
        instance.text.return_value = "KO"
        with self.assertRaises(ValueError):
            lab.LabRun.inject_gps(instance, ["adb"], {"latitude": 0, "longitude": 0})

    def test_boot_restores_only_saved_seed_after_device_verification(self):
        instance = mock.Mock()
        instance.adb = "adb"
        instance.pair = {"client": {"avd": "Client", "serial": "emulator-5554"}}
        instance.text.return_value = "List of devices attached\nemulator-5554\tdevice\n"
        base = ["adb", "-s", "emulator-5554"]
        instance.require_device.return_value = base
        seed = {"latitude": 14.5, "longitude": 121}
        instance.saved_gps_seed.return_value = seed
        self.assertEqual(lab.LabRun.boot(instance, "client"),
                         {"ready": True, "started": False, "gps_seed_restored": True})
        instance.require_device.assert_called_once_with("client")
        instance.inject_gps.assert_called_once_with(base, seed)
        instance.inject_gps.reset_mock()
        instance.saved_gps_seed.return_value = None
        self.assertEqual(lab.LabRun.boot(instance, "client"), {"ready": True, "started": False})
        instance.inject_gps.assert_not_called()

    def test_manual_gps_and_route_do_not_replace_seed(self):
        instance = mock.Mock()
        instance.pair = {"client": {"avd": "Client", "serial": "emulator-5554"}}
        base = ["adb", "-s", "emulator-5554"]
        instance.require_device.return_value = base
        point = {"latitude": 14.5, "longitude": 121}
        lab.LabRun.step(instance, {"role": "client", "action": "gps", **point}, 1)
        lab.LabRun.step(instance, {"role": "client", "action": "gps_route",
                                   "points": [{**point, "seconds": 0}]}, 2)
        instance.save_gps_seed.assert_not_called()
        seed_step = {"role": "client", "action": "gps_seed", **point}
        lab.LabRun.step(instance, seed_step, 3)
        instance.save_gps_seed.assert_called_once_with("client", seed_step)
        instance.inject_gps.side_effect = ValueError("Rejected")
        instance.save_gps_seed.reset_mock()
        with self.assertRaises(ValueError):
            lab.LabRun.step(instance, seed_step, 4)
        instance.save_gps_seed.assert_not_called()

    def test_recovery_and_smart_wait_step_validation(self):
        for step in ({"role":"client","action":"relaunch"},
                     {"role":"tasker","action":"assert_app_foreground"},
                     {"role":"client","action":"wait_view","selector":"Book","seconds":15},
                     {"role":"tasker","action":"wait_absent","selector":"Loading","seconds":20}):
            self.assertEqual(lab.validate_steps([step]), [step])
        for step in ({"role":"client","action":"wait_view","selector":"Book","seconds":31},
                     {"role":"client","action":"wait_absent","selector":"","seconds":5},
                     {"role":"client","action":"relaunch","package":"other.app"}):
            with self.assertRaises(ValueError):
                lab.validate_steps([step])

    def test_missing_view_is_distinct_from_ambiguous_view(self):
        with self.assertRaises(lab.ViewMissing):
            lab.matched_view(b'<hierarchy/>',"Book",{"com.example.app"})
        node = b'<node package="com.example.app" text="Book" bounds="[0,1][20,21]" enabled="true"/>'
        with self.assertRaises(ValueError) as error:
            lab.matched_view(b'<hierarchy>'+node+node+b'</hierarchy>',"Book",{"com.example.app"})
        self.assertNotIsInstance(error.exception,lab.ViewMissing)

    def test_smart_wait_checks_only_the_authorized_hierarchy(self):
        instance = mock.Mock()
        view = {"enabled":True,"bounds":[0,1,2,3]}
        instance.locate.side_effect = [lab.ViewMissing("Missing"),view]
        self.assertEqual(lab.LabRun.wait_for_view(instance,[], "Book",5),{"present":True,"view":view})
        instance.locate.side_effect = lab.ViewMissing("Missing")
        self.assertEqual(lab.LabRun.wait_for_view(instance,[], "Book",5,absent=True),{"present":False})
        instance.locate.side_effect = ValueError("Foreground violation")
        with self.assertRaisesRegex(ValueError,"Foreground violation"):
            lab.LabRun.wait_for_view(instance,[], "Book",5,absent=True)

    def test_verified_screen_tap_requires_digest(self):
        step={"role":"client","action":"tap_verified","x":10,"y":20,"screen_sha256":"a"*64}
        self.assertEqual(lab.validate_steps([step]),[step])
        with self.assertRaises(ValueError):
            lab.validate_steps([dict(step,screen_sha256="invalid")])

    def test_exact_avd_and_screen_geometry(self):
        self.assertTrue(lab.avd_matches("Client","Client\nOK"))
        self.assertFalse(lab.avd_matches("Client","Wrong\nOK"))
        header=b"\x89PNG\r\n\x1a\n"+struct.pack(">I",13)+b"IHDR"+struct.pack(">II",1080,2400)
        self.assertEqual(lab.screen_size(header),(1080,2400))
        with self.assertRaises(ValueError):
            lab.screen_size(b"invalid")

    def test_view_is_scoped_exact_and_unambiguous(self):
        xml=b'<hierarchy><node package="com.example.app" text="Book" bounds="[0,1][20,21]" enabled="true" clickable="true"/><node package="other.app" text="Book" bounds="[0,0][20,20]" enabled="true"/></hierarchy>'
        self.assertEqual(lab.matched_view(xml,"Book",{"com.example.app"})["bounds"],[0,1,20,21])
        with self.assertRaises(ValueError):
            lab.matched_view(xml,"Boo",{"com.example.app"})
        with self.assertRaises(ValueError):
            lab.matched_view(xml,"Book",{"com.example.app","other.app"})

    def test_crash_summary_omits_unrelated_logs_and_exception_messages(self):
        log="""FATAL EXCEPTION: main
Process: com.example.app, PID: 123
java.lang.IllegalStateException: private customer content
    at com.example.app.Job.run(Job.java:20)
FATAL EXCEPTION: main
Process: other.app, PID: 222
java.lang.SecurityException: unrelated
    at other.app.Hidden.run(Hidden.java:20)
"""
        result=lab.crash_summary(log,"com.example.app")
        self.assertEqual(result,[{"exception":"java.lang.IllegalStateException","frames":["com.example.app.Job.run"]}])

    def test_authorization_and_artifact_scope(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(adm_store,"ROOT",pathlib.Path(root)):
            with adm_store.database() as db:
                project=adm_store.save_project(db,{"name":"Lab","repo":root,"adapter":"android"})
                pair={"client":{"avd":"Client","serial":"emulator-5554"},"tasker":{"avd":"Tasker","serial":"emulator-5556"}}
                adm_store.put_setting(db,"device_lab:"+project["id"],pair)
                boot={"approved":True,"steps":[{"role":"client","action":"boot"}]}
                with self.assertRaises(ValueError):
                    lab.prepare_request(db,project,boot)
                adm_store.put_setting(db,"device_lab_enabled:"+project["id"],True)
                self.assertEqual(lab.prepare_request(db,project,boot)["pair"],pair)
                with self.assertRaises(ValueError):
                    lab.prepare_request(db,project,{**boot,"approved":False})
                with self.assertRaises(ValueError):
                    lab.prepare_request(db,project,{"approved":True,"artifact":999,"steps":[{"role":"client","action":"launch"}]})
                adm_store.put_setting(db,"device_lab_network:"+project["id"]+":client",{"wifi":"1","data":"1","row":pair["client"]})
                with self.assertRaises(ValueError):
                    lab.prepare_request(db,project,{"approved":True,"steps":[{"role":"client","action":"stop"}]})
                self.assertEqual(lab.prepare_request(db,project,{"approved":True,"steps":[{"role":"client","action":"online"}]})["pair"],pair)

    def test_signing_preflight_requires_pins(self):
        self.assertEqual(lab.signing_preflight({"android":{"package":"","sha1":"","sha256":""}}, {})["status"], "blocked")

    def test_identity_attestation_is_scoped(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(adm_store,"ROOT",pathlib.Path(root)):
            with adm_store.database() as db:
                p=adm_store.save_project(db,{"name":"Lab","repo":root,"adapter":"android"})["id"]
                pair={"client":{"avd":"Client","serial":"emulator-5554"},"tasker":{"avd":"Tasker","serial":"emulator-5556"}}
                adm_store.put_setting(db,"device_lab:"+p,pair)
            self.assertEqual(lab.confirm_identity(p,"client",True)["client"]["serial"],"emulator-5554")
            self.assertEqual(lab.confirm_identity(p,"client",False),{})
            with self.assertRaises(ValueError):
                lab.confirm_identity(p,"other",True)


class LocalMirrorPolicyTests(unittest.TestCase):
    def test_mirror_requires_local_only_single_step(self):
        import adm_device_lab as lab
        step={"role":"client","action":"local_mirror","seconds":60}
        with self.assertRaises(ValueError):
            lab.validate_steps([step])
        self.assertEqual(lab.validate_steps([step],local_mirror=True),[step])
        with self.assertRaises(ValueError):
            lab.validate_steps([dict(step,seconds=121)],local_mirror=True)
        with self.assertRaises(ValueError):
            lab.validate_steps([step,{"role":"client","action":"screenshot"}],local_mirror=True)


class RemotePreviewTests(unittest.TestCase):
    def test_bounded_remote_preview(self):
        import adm_device_lab as lab
        step={"role":"client","action":"remote_preview","seconds":60}
        self.assertEqual(lab.validate_steps([step]),[step])
        for invalid in ([dict(step,seconds=121)],[step,{"role":"client","action":"screenshot"}]):
            with self.assertRaises(ValueError):
                lab.validate_steps(invalid)
