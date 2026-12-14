import json
import pytest
import adm_device_lab as lab
import adm_diagnostics as diag
import adm_store


def test_catalog():
    for key, item in diag.PROFILES.items():
        lab.validate_steps([dict(action="display_profile", role="client",profile=key)])
        assert item["source"].startswith("https://") and "Approximate" in item["density_source"]
        diag.validate(dict(action="display_custom",**item))


@pytest.mark.parametrize("step",[
    dict(action="network_custom",up=True,down=100,minimum=0,maximum=300),
    dict(action="network_custom",up=1,down=100,minimum=10,maximum=3),
    dict(action="display_custom",width=500,height=2400,dpi=490),
    dict(action="font_scale",percent="123;id"),
    dict(action="runtime_watch",seconds=61),
    dict(action="backend_test",url="https://example.org/"),
    dict(action="display_profile",profile="unknown")])
def test_bounds(step):
    with pytest.raises(ValueError):
        lab.validate_steps([dict(step,role="client")])


def test_restore_original(tmp_path,monkeypatch):
    monkeypatch.setattr(adm_store,"ROOT",tmp_path)
    run = object.__new__(lab.LabRun)
    run.project = dict(id="test")
    run.report = {}
    run.pair = dict(client=dict(avd="A"))
    values = dict(size="880x2000", density="reset",font="null")
    original = values.copy()
    def shell(args):
        if args[0]=="wm":
            key = args[1]
            if len(args)==3:
                values[key]=args[2]
                return ""
            raw = f"Physical {key}: "+("1080x2400" if key=="size" else "420")
            if values[key]!="reset":
                raw+=f"\nOverride {key}: {values[key]}"
            return raw
        if args[1]=="get":
            return values["font"]
        values["font"] = args[-1] if args[1]=="put" else "null"
    run.configure_display("client",dict(action="display_profile",profile="iphone15"),shell)
    run.configure_display("client",dict(action="font_scale",percent=125),shell)
    assert values == dict(size="1179x2556",density="480",font="1.25")
    run.configure_display("client",dict(action="display_reset"),shell)
    assert values == original


def test_runtime_privacy():
    log = """01-01 12:34:56.789  11  12 E ReactNativeJS: TypeError: Bearer SECRET
    at SECRET
01-01 12:34:56.789  11  12 F AndroidRuntime: FATAL EXCEPTION {"password":"SECRET"}
01-01 12:34:56.789  21  12 E another: SECRET"""
    events = diag.signals(log,"11")
    assert [x["category"] for x in events]==["JavaScript","crash"]
    assert "SECRET" not in json.dumps(events)


@pytest.mark.parametrize("status,code,label",[(200,0,"reachable"),(401,0,"authentication required"),
    (403,0,"authentication required"),(503,0,"HTTP error"),(0,6,"dns"),(0,7,"connect"),
    (0,35,"tls"),(0,60,"certificate"),(0,28,"timeout")])
def test_probe(status,code,label):
    def shell(args):
        assert "https://speed.cloudflare.com/" in args[0]
        return f"{status:03} 1000000 0.1 0.2 0.3 0.4 2.0 {code}"
    result = diag.probe(shell,"p",True)
    assert result["outcome"] == label
    assert result.get("download_mbps_including_setup")== (4 if status==200 else None)


def test_backend_allowlist(tmp_path,monkeypatch):
    monkeypatch.setattr(diag,"ROOT",tmp_path)
    (tmp_path/"diagnostic-endpoints.json").write_text('{"p":"https://example.org/?token=a"}')
    for key in ("p","q"):
        with pytest.raises(ValueError):
            diag.probe(lambda _:pytest.fail("must not execute"),key,False)


def test_system_events():
    log = """01-01 12:34:56.789  11  12 I am_anr  : [0,45,org.demo,1,secret]
01-01 12:34:56.789  11  12 I am_crash: [0,45,org.demo:service,1,private]
01-01 12:34:56.789  11  12 I am_crash: [0,46,org.demo.other,1,secret]"""
    events = diag.lifecycle(log,"org.demo")
    assert [e["category"] for e in events]==["anr","crash"]
    assert "secret" not in json.dumps(events)


def test_rotate_tracks_baseline_and_actual_size(tmp_path, monkeypatch):
    monkeypatch.setattr(adm_store, "ROOT", tmp_path)
    run = object.__new__(lab.LabRun)
    run.project = {"id": "project"}
    run.report = {}
    run.display_receipts = {}
    run.pair = {"client": {"avd": "A", "serial": "emulator-5560"}}
    run.require_device = lambda role: ["adb"]
    run.wait = lambda seconds: None
    settings = {"accelerometer_rotation": "1", "user_rotation": "0", "font_scale": "1"}
    original = settings.copy()
    policy = ["false"]
    fixed = ["default"]

    def text(args, *_, **kwargs):
        cmd = args[2:]
        if cmd[:2] == ["settings", "get"]:
            return settings[cmd[-1]]
        if cmd[:2] == ["settings", "put"]:
            settings[cmd[-2]] = cmd[-1]
            return ""
        if cmd[:2] == ["wm", "fixed-to-user-rotation"]:
            if len(cmd) == 3:
                fixed[0] = cmd[2]
            return fixed[0]
        if cmd[:2] == ["wm", "get-ignore-orientation-request"]:
            return "ignoreOrientationRequest " + policy[0] + " for displayId=0"
        if cmd[:2] == ["wm", "set-ignore-orientation-request"]:
            policy[0] = cmd[2]
            return ""
        if cmd[:2] == ["wm", "user-rotation"]:
            settings["accelerometer_rotation"] = "1" if cmd[2] == "free" else "0"
            if cmd[2] == "lock":
                settings["user_rotation"] = cmd[3]
            return ""
        if cmd[0] == "wm":
            return "Physical size: 1080x2400" if cmd[1] == "size" else "Physical density: 420"
        if cmd[0] == "dumpsys":
            rotated = fixed[0] == "enabled" and policy[0] == "true" and settings["user_rotation"] == "1"
            return ("Display: mDisplayId=2\ncur=2160x3840\nDisplay: mDisplayId=0\nprivate title cur="
                    + ("2400x1080" if rotated else "1080x2400"))
        assert cmd[:3] == ["cmd", "overlay", "list"]
        return ""

    run.text = text
    result = run.step(dict(action="rotate", role="client", orientation="landscape"), 1)
    assert result["viewport"] == dict(width=2400, height=1080, orientation="landscape")
    assert "private" not in json.dumps(result)
    run.step(dict(action="display_reset", role="client"), 2)
    assert settings == original and policy == ["false"] and fixed == ["default"]
    assert diag.viewport("no geometry") is None


def test_physical_display_values_need_no_override():
    def shell(cmd):
        if cmd[0] == "settings":
            return "1"
        return "Physical size: 1080x2400" if cmd[1] == "size" else "Physical density: 420"
    state = diag.display(shell)
    actual = diag.apply_display(shell, state, dict(state, size="1080x2400", density="420"))
    assert actual["effective_size"] == "1080x2400"
