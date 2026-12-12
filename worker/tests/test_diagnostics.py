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
