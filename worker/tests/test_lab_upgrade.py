import json
import os
import sys
import time

import pytest
import adm_diagnostics as diag
import adm_device_lab as lab
import adm_runtime as runtime
import adm_store
from adm_process import Runner


def test_catalog_variants():
    apple=[v for v in diag.PROFILES.values() if v["platform"]=="iOS"]
    assert len(apple)==26
    assert {p["model"] for p in apple} >= {"iPhone 13 mini","iPhone 14 Plus","iPhone 15 Pro Max",
        "iPhone 16e","iPhone 17e","iPhone Air","iPhone 18 Pro","iPhone Duo inner","iPhone Duo outer"}
    assert diag.PROFILES["iphoneduoouter"]["width"]==1398


@pytest.mark.parametrize("action,args",[
    ("display_layout",dict(orientation="auto",cutout="x;id")),
    ("intermittent",dict(cycles=6,offline_seconds=1,online_seconds=1)),
    ("gsm_signal",dict(asu=32)),("jitter",dict(latency=50,variation=51)),
    ("runtime_start",dict(package="org.other")),("upload_test",dict(url="https://other")),
    ("packet_loss",dict(rate=100))])
def test_invalid_steps(action,args):
    with pytest.raises(ValueError):
        lab.validate_steps([dict(role="tasker",action=action,**args)])


def test_layout_recovery():
    settings={"user_rotation":"0","accelerometer_rotation":"1"}
    enabled=set()
    def shell(cmd):
        if cmd[:2] == ["wm", "user-rotation"]:
            settings["accelerometer_rotation"] = "1" if cmd[2] == "free" else "0"
            if cmd[2] == "lock":
                settings["user_rotation"] = cmd[3]
        elif cmd[0]=="settings":
            if cmd[1]=="get":
                return settings[cmd[-1]]
            settings[cmd[-2]]=cmd[-1]
        elif cmd[2]=="list":
            return "\n".join(("[x] " if name in enabled else "[ ] ")+diag.PREFIX+name for name in ("corner","tall"))
        else:
            (enabled.add if cmd[2]=="enable" else enabled.remove)(cmd[-1].split(".")[-1])
    initial=diag.layout(shell)
    diag.apply_layout(shell,dict(initial,cutout="corner",auto="0",angle="1"))
    assert enabled=={"corner"}
    assert diag.apply_layout(shell,initial)==initial
    with pytest.raises(ValueError):
        diag.apply_layout(shell,dict(initial,cutout="wide"))
    assert diag.insets("DisplayCutout{insets=Rect(0, 82 - 0, 0)")["top"]==82
    assert diag.insets("unavailable") is None


def test_gsm():
    raw="mSignalStrength=SignalStrength:{mGsm=CellSignalStrengthGsm: rssi=-93 ber=99 primary=CellSignalStrengthGsm}"
    assert diag.gsm(raw)==[10,99]
    with pytest.raises(ValueError):
        diag.gsm(raw.replace("primary=CellSignalStrengthGsm","primary=CellSignalStrengthLte"))


def test_device_measures():
    def shell(args):
        assert "__up" in args[0] and "size_upload" in args[0] and "/dev/zero" in args[0]
        return "200 1000000 0.01 0.02 0.03 0.4 0.5 0"
    assert diag.probe(shell,"demo","upload")["upload_mbps_including_setup"]==16
    fallback=diag.probe(lambda _:"127","demo",True,lambda mode,url:"200 1000000 0 0 0 0 2 0")
    assert fallback["download_mbps_including_setup"]==4 and "curl_exit" not in fallback
    results=diag.ping_result("time=10 ms\ntime=25 ms\ntime=15 ms\n10 packets transmitted, 3 received")
    assert results["loss_percent"]==70 and results["mean_absolute_rtt_change_ms"]==12.5
    assert diag.ping_result("10 packets transmitted, 0 received")["mean_absolute_rtt_change_ms"] is None


def test_collector_restart_correlation_and_rotation():
    stream=runtime.Collector("project",2,"client","org.demo")
    def emit(pid,text):
        b=f"12-01 11:12:13.123  {pid} 12 E ReactNativeJS: {text}\n".encode()
        stream.feed(b[:15])
        stream.feed(b[15:])
    emit(10,"TypeError SECRET")
    emit(10,"at fn (private.js:42:3)")
    emit(14,"TypeError Bearer SECRET")
    assert stream.events[0]["frames"]==[dict(line=42,column=3)]
    assert stream.events[-1]["pid"]==14
    for _ in range(150):
        emit(15,"Unhandled promise rejection SECRET")
    assert len(stream.events)==128 and stream.total==152
    assert "SECRET" not in json.dumps(stream.snapshot())


def test_iphone_scope():
    stream=runtime.Collector("project",3,"iphone","org.demo","Demo")
    stream.feed(b"Dec 12 iPhone Other[22] <Error>: SECRET\nDec 12 iPhone Demo[23] <Error>: TypeError SECRET\n")
    assert stream.total==1 and stream.events[0]["pid"]==23
    assert "SECRET" not in json.dumps(stream.snapshot())


def test_guarded_stream_stop(tmp_path):
    runner=object.__new__(Runner)
    runner.env=dict(os.environ)
    runner.check=lambda:None
    runner.log=lambda label:None
    stream=runtime.Collector("project",2,"client","org.demo")
    start=time.monotonic()
    class Stop(Exception):
        pass
    def tick():
        if stream.total:
            raise Stop()
        assert time.monotonic()-start<5
    with (tmp_path/"lock").open("w") as lock:
        runner.lock_fd=lock.fileno()
        with pytest.raises(Stop):
            runner.run(tmp_path,[sys.executable,"-c","import time;print('12-01 11:12:13.123  1 2 E Demo: TypeError',flush=True);time.sleep(10)"],
                       "stream",quiet=True,on_output=stream.feed,on_tick=tick)
    assert stream.total==1


def test_live_scope(tmp_path,monkeypatch):
    monkeypatch.setattr(adm_store,"ROOT",tmp_path)
    stream=runtime.Collector("project",2,"client","org.demo")
    stream.flush()
    with adm_store.database() as db:
        assert runtime.live(db,"project",2,"client")["role"]=="client"
        assert not runtime.live(db,"project",3,"client")
        assert not runtime.live(db,"project",2,"tasker")
        assert not runtime.live(db,"other",2,"client")


def test_automatic_image_requires_local_opt_in(tmp_path,monkeypatch):
    monkeypatch.setattr(runtime,"ROOT",tmp_path)
    assert not runtime.capture_allowed("p","client","abc")
    (tmp_path/"diagnostic-screens.json").write_text('{"p":{"client":"abc"}}')
    assert runtime.capture_allowed("p","client","abc")
    assert not runtime.capture_allowed("p","tasker","abc")
    assert not runtime.capture_allowed("p","client","changed")
    assert not runtime.capture_allowed("other","client","abc")


def test_intermittent_recovery_on_cancellation(monkeypatch):
    from adm_process import Cancelled
    run=object.__new__(lab.LabRun)
    events=[]
    run.require_device=lambda role:["adb"]
    run.require_installed=lambda role,base:None
    run.offline=lambda role,base:events.append(("offline",role))
    run.online=lambda role:events.append(("online",role))
    def cancel(_):
        raise Cancelled("Cancel test")
    run.wait=cancel
    with pytest.raises(Cancelled):
        run.step(dict(role="tasker",action="intermittent",cycles=2,offline_seconds=1,online_seconds=1),1)
    assert events==[("offline","tasker"),("online","tasker")]


def test_history_filters_roles(tmp_path,monkeypatch):
    monkeypatch.setattr(adm_store,"ROOT",tmp_path)
    monkeypatch.setattr(lab,"ROOT",tmp_path)
    with adm_store.database() as db:
        project=adm_store.save_project(db,{"name":"local","repo":str(tmp_path)})
        pid=project["id"]
        steps=[dict(role=role,action="ping_test") for role in lab.ROLES]
        job=adm_store.queue(db,project,"device_lab",dict(steps=steps))
        db.execute("UPDATE jobs SET state='success' WHERE id=?",(job,))
        path=tmp_path/"artifacts"/str(job)/"lab-report.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(dict(steps=steps)))
        db.execute("INSERT INTO artifacts(project,job,kind,path,sha256,metadata) VALUES(?,?,?,?,?,?)",
                   (pid,job,"lab-report",str(path),adm_store.digest_file(path),"{}"))
    with pytest.raises(ValueError):
        lab.history(pid,"client",1)
    with adm_store.database() as db:
        adm_store.put_setting(db,"device_lab_enabled:"+pid,True)
    assert lab.history(pid,"client",1)["runs"][0]["steps"]==steps[:1]
    path.write_text("tampered")
    assert lab.history(pid,"client",1)["runs"]==[]


def test_native_frame_excludes_addresses():
    stream=runtime.Collector("app",1,"client","org.demo")
    stream.feed(b"12-01 12:00:00.000 22 11 F DEBUG: Fatal signal 6\n12-01 12:00:00.001 22 11 F DEBUG: #01 pc 00abcde /data/secret.so\n")
    assert stream.events[0]["frames"]==[{"native_index":1}]
    assert "abcde" not in json.dumps(stream.snapshot()) and "secret" not in json.dumps(stream.snapshot())
