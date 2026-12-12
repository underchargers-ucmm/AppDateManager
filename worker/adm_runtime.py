"""Stream scoped device diagnostics through the existing guarded job process."""
from collections import deque
import json
import re
import time

from adm_store import ROOT, database, put_setting, setting
from adm_diagnostics import signals, lifecycle, display
from adm_process import Failed


def capture_allowed(project, role, digest):
    """Local consent is scoped to one role and exact synthetic APK."""
    try:
        config = json.loads((ROOT/"diagnostic-screens.json").read_text())
        return bool(digest) and config[project][role] == digest
    except (OSError, ValueError, TypeError, KeyError):
        return False


class Collector:
    def __init__(self, project, job, role, package, executable=None):
        self.key = f"runtime:{project}:{role}"
        self.job, self.role, self.package = job, role, package
        self.executable = executable
        self.events = deque(maxlen=128)
        self.system = deque(maxlen=32)
        self.pending = b""
        self.last_flush = self.total = 0
        self.dirty = True
        self.fatal = False
        self.evidence = []

    def snapshot(self):
        return dict(job=self.job, role=self.role, package=self.package, total=self.total,
                    events=[{k:v for k,v in e.items() if k!="_when"} for e in self.events],
                    lifecycle=list(self.system), evidence=self.evidence.copy())

    def flush(self):
        with database() as db:
            put_setting(db,self.key,self.snapshot())
        self.last_flush = time.monotonic()
        self.dirty = False

    def feed(self, chunk):
        parts = (self.pending+chunk).split(b"\n")
        self.pending = parts.pop()[:8192]
        for raw in parts:
            self.line(raw[:8192].decode(errors="replace"))

    def line(self, line):
        if self.executable:
            match = re.search(r"\s"+re.escape(self.executable)+r"(?:\([^)]*\))?\[(\d+)\]\s*<([A-Za-z]+)>:\s*(.*)",line)
            if not match:
                return
            pid, priority, message = match.groups()
            if priority not in ("Error","Fault","Warning","Critical","Emergency"):
                return
            level = "W" if priority=="Warning" else "E" if priority=="Error" else "F"
            stamp = time.strftime("%m-%d %H:%M:%S")+".000"
            line = f"{stamp} {pid} 0 {level} iOS: {message}"
        match = re.match(r"^(\d\d-\d\d \d\d:\d\d:\d\d\.\d{3})\s+(\d+)\s+(\d+)\s+([WEF])\s+([^:]+):\s*(.*)",line)
        if not match:
            return
        stamp,pid,tid,level,tag,body = match.groups()
        # Only retain frame positions, never URLs, arguments, paths or messages.
        frame = re.search(r"(?:\.java|\.kt|\.js|\.bundle):(\d{1,7})(?::(\d{1,6}))?",body)
        native = re.match(r"^\s*#(\d{1,3})\s+pc\s+[0-9a-fA-F]+\s+",body)
        if frame or native:
            for event in reversed(self.events):
                if event["pid"]==int(pid) and event["thread"]==int(tid) and event["channel"]==channel(tag):
                    if time.monotonic()-event["_when"] <= 3 and len(event["frames"])<16:
                        event["frames"].append(dict(native_index=int(native[1])) if native else
                                               dict(line=int(frame[1]),column=int(frame[2] or 0)))
                        self.dirty = True
                        return
                    break
        if re.search(r"^\s*at (?:[\w$.]+)\((?:Native Method|Unknown Source)\)",body):
            for event in reversed(self.events):
                if event["pid"]==int(pid) and event["thread"]==int(tid) and event["channel"]==channel(tag):
                    if time.monotonic()-event["_when"] <= 3:
                        event["unresolved_frames"] = min(100,event.get("unresolved_frames",0)+1)
                        return
                    break
        parsed = signals(line,pid)
        if parsed:
            event = parsed[0]
            event.update(thread=int(tid),channel=channel(tag),frames=[],_when=time.monotonic(),
                         observed_ms=int(time.time()*1000))
            if self.executable:
                event["source"]="iOS syslog"
            self.events.append(event)
            self.total += 1
            self.dirty = True
            self.fatal |= event["severity"] in ("error","fatal")


def channel(tag):
    return tag.strip() if tag.strip() in ("ReactNativeJS","AndroidRuntime","Hermes","iOS","libc","DEBUG") else "other"


def android(lab, role, base, number, item):
    package = lab.package
    raw = lab.text(base+["shell","pm","list","packages","-U",package],"Read app UID")
    uid = re.search(r"(?m)^package:"+re.escape(package)+r" uid:(\d+)$",raw)
    if not uid or int(uid[1]) < 10000:
        raise ValueError("A dedicated application UID is required")
    owners = lab.text(base+["shell","pm","list","packages","--uid",uid[1]],"Check exclusive UID")
    if owners not in ("package:"+package, "package:"+package+" uid:"+uid[1]):
        raise ValueError("Shared application UIDs cannot be monitored")
    stream = Collector(lab.project["id"],lab.job["id"],role,package)
    next_check = next_capture = 0
    def tick():
        nonlocal next_check,next_capture
        now = time.monotonic()
        if now >= next_check:
            next_check = now+5
            lab.require_device(role)
            if lab.text(base+["shell","pm","list","packages","--uid",uid[1]],"Verify stream owner") != owners:
                raise ValueError("App UID assignment changed")
            log = lab.text(base+["logcat","-d","-b","events","-v","threadtime","-t","200",
                                 "am_anr:I","am_crash:I","am_proc_died:I","*:S"],"Check system events")
            rows = lifecycle(log,package)
            for row in rows:
                if row not in stream.system:
                    if stream.last_flush and row["severity"]=="fatal":
                        stream.fatal=True
                    stream.system.append(row)
                    stream.dirty=True
        if stream.fatal and now>=next_capture and len(stream.evidence)<3:
            stream.fatal=False
            next_capture=now+20
            evidence = dict(observed_ms=int(time.time()*1000),screenshot="disabled",
                            event_count=stream.total,sha=lab.request.get("sha"),
                            apk_sha256=lab.request["artifact_sha256"])
            lab.require_device(role)
            try:
                evidence["display"]=display(lambda args:lab.text(base+["shell",*args],"Read evidence display"))
                evidence["network_kbps_ms"]=lab.network_state(base)
            except (ValueError,Failed):
                evidence["context_incomplete"]=True
            stream.evidence.append(evidence)
            try:
                if capture_allowed(lab.project["id"],role,lab.request["artifact_sha256"]):
                    evidence["screenshot"]="app unavailable"
                    if lab.foreground(base)!={package}:
                        raise ValueError("External foreground")
                    image=lab.png(base)
                    if lab.foreground(base)=={package}:
                        path=lab.work/f"{number:03}-error-{len(stream.evidence)}-{role}.png"
                        path.write_bytes(image)
                        lab.record(path,"lab-screen",{"automatic":True})
                        evidence["screenshot"]=path.name
            except (ValueError,Failed):
                pass
            stream.dirty=True
        if stream.dirty and now-stream.last_flush>=1:
            stream.flush()
    try:
        lab.runner.run(lab.work,base+["logcat","-b","main","-b","crash","--uid="+uid[1],
                       "-v","threadtime","-T","1","*:W"],"Stream app errors",quiet=True,
                       on_output=stream.feed,on_tick=tick)
        raise ValueError("Android log stream disconnected")
    finally:
        item["result"]=stream.snapshot()
        stream.flush()


def live(db, project, job, role):
    data=setting(db,f"runtime:{project}:{role}",{})
    return data if data.get("job")==job else None


def ios(runner, project, request, work):
    """Observe a paired physical iPhone using the signed archive's executable name."""
    import plistlib
    import zipfile
    import shutil
    from adm_ios import configuration, install_request
    from adm_store import project_row
    from adm_artifacts import select, checked_path

    cfg = configuration(project)
    with database() as db:
        current = project_row(db,project["id"])
        expected = install_request(db,current,{**request,"approved":True})
        if cfg!=configuration(current) or any(request.get(k)!=v for k,v in expected.items()):
            raise ValueError("iPhone assignment or artifact changed")
        path = checked_path(select(db,project["id"],request["artifact"]))
    with zipfile.ZipFile(path) as archive:
        entries = [i for i in archive.infolist() if re.fullmatch(r"[^/]+\.app/Info.plist",i.filename)]
        if len(entries)!=1 or entries[0].file_size>1048576:
            raise ValueError("Invalid signed archive metadata")
        info = plistlib.loads(archive.read(entries[0]))
    name = info.get("CFBundleExecutable","")
    if info.get("CFBundleIdentifier")!=cfg["bundle"] or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_. -]{0,99}",name):
        raise ValueError("Missing verified iPhone executable")
    tool = shutil.which("idevicesyslog",path=runner.env["PATH"])
    if not tool:
        raise ValueError("Install libimobiledevice and pair the assigned iPhone locally")
    stream = Collector(project["id"],runner.id,"iphone",cfg["bundle"],name)
    def check():
        if time.monotonic()-stream.last_flush >= 2:
            with database() as db:
                if configuration(project_row(db,project["id"]))!=cfg:
                    raise ValueError("iPhone assignment changed")
            stream.flush()
    try:
        runner.run(work,[tool,"-u",cfg["device"],"-p",name],"Read assigned iPhone errors",
                   quiet=True,on_output=stream.feed,on_tick=check)
        raise ValueError("iPhone log stream ended")
    finally:
        stream.flush()
