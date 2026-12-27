"""Bounded continuous video transport for dedicated Android test emulators.

ADB screenrecord supplies a continuous H.264 stream. FFmpeg decodes it into
a multipart MJPEG HTTP response; clients do not request individual screenshots.
The HTTP listener is loopback-only, with an ephemeral per-job capability.
No video is written to disk, logged or uploaded.
"""
import contextlib
import hmac
import http.server
import json
import os
import pathlib
import re
import secrets
import selectors
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

import adm_store as store

ROLES = ("client", "tasker")
MAX_JPEG = 2 * 1024 * 1024
STALE_SECONDS = 3.0
MAX_VIEWERS = 8


def ffmpeg_path():
    return shutil.which("ffmpeg", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin")


def key(job, suffix):
    store.integer(job, 1, 2**53-1, "Job")
    return "device_video:" + str(job) + ":" + suffix


def authorize(db, project, job):
    row = db.execute("SELECT project,state,cancel,request,snapshot FROM jobs WHERE id=?", (job,)).fetchone()
    if not row or row["project"] != project or row["state"] != "running" or row["cancel"]:
        raise ValueError("Video job is not running")
    request = json.loads(row["request"])
    snapshot = json.loads(row["snapshot"])
    current = store.project_row(db, project)
    if (not request.get("steps") or any(s["action"] != "continuous_video" for s in request["steps"])
            or store.setting(db,"device_lab_enabled:"+project,False) is not True
            or store.setting(db,"device_lab_live_frames:"+project,False) is not True
            or store.setting(db,"device_lab:"+project,None) != request["pair"]
            or current["android"] != snapshot["android"]
            or current["repo"] != snapshot["repo"]):
        raise ValueError("Video authorization, device assignment or project changed")
    return request


def status(project, job, viewer=False):
    with store.database() as db:
        request = authorize(db, project, job)
        state = store.setting(db,key(job,"status"),None)
    if not state or time.time()-state["heartbeat"] > STALE_SECONDS or time.time()>=state["expires_at"]:
        return {"job":job,"state":"starting_or_recovering","roles":{s["role"]:{"state":"waiting"} for s in request["steps"]}}
    result = {"job":job,"state":"running","roles":state["roles"],"port":state["port"],
              "expires_at":state["expires_at"],"transport":"multipart_mjpeg","loopback_only":True,
              "last_input":state.get("last_input")}
    if viewer:
        result["urls"] = {role:"http://127.0.0.1:"+str(state["port"])+"/video/"+state["token"]+"/"+role
                          for role in state["roles"] if state["roles"][role]["state"]!="stopped"}
    return result


def control(project, job, role, operation, fields, approved):
    if approved is not True or role not in ROLES:
        raise ValueError("Approve a typed interaction on an assigned test device")
    if not isinstance(fields,dict):
        raise ValueError("Provide typed video interaction fields")
    if operation in ("stop","restart","back"):
        if fields:
            raise ValueError("Unexpected interaction fields")
    elif operation in ("tap","swipe"):
        expected={"x","y"} if operation=="tap" else {"x","y","x2","y2","duration_ms"}
        if set(fields)!=expected:
            raise ValueError("Provide normalized integer coordinates 0–10000")
        for name in expected-{"duration_ms"}:
            store.integer(fields[name],0,10000,"Normalized coordinate")
        if operation=="swipe":
            store.integer(fields["duration_ms"],100,1500,"Swipe duration")
    else:
        raise ValueError("Unsupported video interaction")
    with store.database() as db:
        db.execute("BEGIN IMMEDIATE")
        request=authorize(db,project,job)
        if role not in {s["role"] for s in request["steps"]}:
            raise ValueError("Role is not part of this stream")
        state=store.setting(db,key(job,"status"),None)
        if not state or time.time()-state["heartbeat"]>STALE_SECONDS or time.time()>=state["expires_at"]:
            raise ValueError("Wait for video session to start")
        if store.setting(db,key(job,"input"),None):
            raise ValueError("A video interaction is already pending")
        receipt={"id":uuid.uuid4().hex,"role":role,"operation":operation,"fields":fields,"created_at":time.time()}
        store.put_setting(db,key(job,"input"),receipt)
    return {"id":receipt["id"],"queued":True}


def jpeg_frames(chunks):
    """Incrementally parse bounded FFmpeg image2pipe JPEG output."""
    buf=bytearray()
    for chunk in chunks:
        buf.extend(chunk)
        while True:
            start=buf.find(b"\xff\xd8")
            if start<0:
                if len(buf)>1:
                    del buf[:-1]
                break
            if start:
                del buf[:start]
            end=buf.find(b"\xff\xd9",2)
            if end<0:
                if len(buf)>MAX_JPEG:
                    raise ValueError("Oversized video frame")
                break
            end+=2
            if end>MAX_JPEG:
                raise ValueError("Oversized video frame")
            frame=bytes(buf[:end])
            del buf[:end]
            yield frame


def process_output(argv, env, timeout=5, binary=False):
    data=subprocess.check_output(argv,env=env,stderr=subprocess.DEVNULL,timeout=timeout)
    return data if binary else data.decode(errors="replace").strip()


def verify_device(base, avd, package, env):
    if process_output(base+["get-state"],env)!="device":
        raise ValueError("Assigned emulator unavailable")
    if process_output(base+["emu","avd","name"],env).splitlines()!=[avd,"OK"]:
        raise ValueError("Assigned AVD changed")
    if process_output(base+["shell","getprop","sys.boot_completed"],env)!="1":
        raise ValueError("Emulator is not fully booted")
    foreground(base,package,env)


def foreground(base, package, env):
    state=process_output(base+["shell","dumpsys","activity","activities"],env)
    rows=[line for line in state.splitlines() if "topResumedActivity" in line or "mResumedActivity" in line]
    packages={match for line in rows for match in re.findall(r"([A-Za-z0-9_.]+)/[A-Za-z0-9_.$]+",line)}
    if packages!={package}:
        raise ValueError("Verified app must remain in foreground")


def installed_digest(base, package, env):
    paths=process_output(base+["shell","pm","path",package],env).splitlines()
    if len(paths)!=1 or not paths[0].startswith("package:") or not re.fullmatch(r"/[A-Za-z0-9_./=+~-]+\.apk",paths[0][8:]):
        raise ValueError("Expected exact standalone APK")
    path=paths[0][8:]
    try:
        digest=process_output(base+["shell","sha256sum",path],env,timeout=30).split()
        if digest and re.fullmatch(r"[a-f0-9]{64}",digest[0]):
            return digest[0]
    except (OSError,subprocess.SubprocessError):
        pass
    # Older devices may prevent shell sha256sum; the existing APK verifier
    # uses the same read-only ADB pull fallback.
    with tempfile.TemporaryDirectory(prefix="adm-video-verify-") as folder:
        local=pathlib.Path(folder)/"base.apk"
        process_output(base+["pull",path,str(local)],env,timeout=60)
        return store.digest_file(local)


class Channel:
    def __init__(self,role,base,avd,package,expected,env,ffmpeg):
        self.role,self.base,self.avd,self.package,self.expected,self.env,self.ffmpeg=role,base,avd,package,expected,env,ffmpeg
        self.lock=threading.Condition()
        self.stop_event=threading.Event()
        self.processes=[]
        self.thread=None
        self.frame=None
        self.sequence=0
        self.at=0.0
        self.allowed_until=0.0
        self.state="starting"
        self.error=None

    def invalidate(self,state,error=None):
        with self.lock:
            self.state,self.error,self.frame,self.allowed_until=state,error,None,0.0
            self.lock.notify_all()

    def checked(self, digest=False):
        verify_device(self.base,self.avd,self.package,self.env)
        if digest and installed_digest(self.base,self.package,self.env)!=self.expected:
            raise ValueError("Installed APK changed")
        with self.lock:
            if self.stop_event.is_set():
                raise ValueError("Stream stopped")
            self.allowed_until=time.monotonic()+2.5

    def snapshot(self):
        with self.lock:
            return {"state":self.state,"frames":self.sequence,"error":self.error,
                    "frame_age_seconds":round(max(0,time.monotonic()-self.at),2) if self.at else None}

    def get_frame(self,after,timeout=1):
        deadline=time.monotonic()+timeout
        with self.lock:
            while time.monotonic()<deadline and not self.stop_event.is_set():
                now=time.monotonic()
                if self.frame and self.sequence>after and now<=self.allowed_until and now-self.at<=STALE_SECONDS:
                    return self.sequence,self.frame
                self.lock.wait(min(0.25,max(0,deadline-now)))
        return None

    def begin(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.invalidate("starting")
        self.thread=threading.Thread(target=self.capture,daemon=True)
        self.thread.start()

    def end(self):
        self.stop_event.set()
        self.invalidate("stopped")
        self.terminate()
        if self.thread:
            self.thread.join(timeout=3)

    def terminate(self):
        with self.lock:
            processes=list(self.processes)
        for proc in reversed(processes):
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.terminate()
        for proc in reversed(processes):
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1)

    def chunks(self,process):
        # Each role performs its own foreground and connection checks. A
        # disconnected encoder must not block the other role or the DB heartbeat.
        last_check=0.0
        last_output=time.monotonic()
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout,selectors.EVENT_READ)
            while not self.stop_event.is_set():
                now=time.monotonic()
                if now-last_check>=0.8:
                    self.checked()
                    last_check=time.monotonic()
                if now-last_output>15:
                    raise ValueError("Video encoder stopped producing data")
                events=selector.select(0.15)
                if not events:
                    if process.poll() is not None:
                        break
                    continue
                chunk=os.read(process.stdout.fileno(),65536)
                if not chunk:
                    break
                last_output=time.monotonic()
                yield chunk

    def capture(self):
        attempts=0
        while not self.stop_event.is_set() and attempts<4:
            processes=[]
            try:
                self.checked(digest=True)
                adb=subprocess.Popen(self.base+["exec-out","screenrecord","--output-format=h264","--bit-rate","4000000","--time-limit","180","-"],
                    env=self.env,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL)
                processes.append(adb)
                ff=subprocess.Popen([self.ffmpeg,"-hide_banner","-loglevel","error","-probesize","32768","-analyzeduration","0",
                    "-f","h264","-i","pipe:0","-an","-vf","fps=12,scale=960:960:force_original_aspect_ratio=decrease:force_divisible_by=2",
                    "-c:v","mjpeg","-q:v","5","-f","image2pipe","pipe:1"],env=self.env,stdin=adb.stdout,
                    stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
                processes.append(ff)
                adb.stdout.close()
                with self.lock:
                    self.processes=processes
                    if self.stop_event.is_set():
                        raise ValueError("Stopped")
                    self.state="connecting"
                for frame in jpeg_frames(self.chunks(ff)):
                    if self.stop_event.is_set():
                        break
                    with self.lock:
                        if time.monotonic()<=self.allowed_until:
                            self.frame,self.at=frame,time.monotonic()
                            self.sequence+=1
                            self.state,self.error="streaming",None
                            self.lock.notify_all()
                if not self.stop_event.is_set():
                    self.invalidate("reconnecting","Video source ended")
            except (OSError,ValueError,subprocess.SubprocessError):
                if not self.stop_event.is_set():
                    self.invalidate("reconnecting","Video source unavailable or authorization failed")
            finally:
                with self.lock:
                    self.processes=processes
                self.terminate()
                with self.lock:
                    self.processes=[]
                for proc in processes:
                    if proc.stdout:
                        proc.stdout.close()
            attempts+=1
            if not self.stop_event.is_set():
                self.stop_event.wait(min(2,attempts*0.5))
        if not self.stop_event.is_set():
            self.invalidate("failed","Stream ended; restart this role")


def interaction(channel, operation, fields):
    if operation=="stop":
        channel.end()
        return
    if operation=="restart":
        channel.end()
        if channel.thread and channel.thread.is_alive():
            raise ValueError("Previous capture is still ending")
        channel.begin()
        return
    current=channel.snapshot()
    if current["state"]!="streaming" or current["frame_age_seconds"] is None or current["frame_age_seconds"]>STALE_SECONDS:
        raise ValueError("Wait for a fresh verified stream")
    verify_device(channel.base,channel.avd,channel.package,channel.env)
    if operation=="back":
        args=["keyevent","4"]
    else:
        raw=process_output(channel.base+["exec-out","screencap","-p"],channel.env,timeout=8,binary=True)
        if len(raw)<24 or raw[:8]!=b"\x89PNG\r\n\x1a\n" or raw[12:16]!=b"IHDR":
            raise ValueError("Unable to verify screen dimensions")
        w,h=struct.unpack(">II",raw[16:24])
        if not 1<=w<=8192 or not 1<=h<=8192:
            raise ValueError("Unexpected screen dimensions")
        def coord(x,y):
            return [str(min(w-1,fields[x]*w//10000)),str(min(h-1,fields[y]*h//10000))]
        args=["tap",*coord("x","y")] if operation=="tap" else ["swipe",*coord("x","y"),*coord("x2","y2"),str(fields["duration_ms"])]
    foreground(channel.base,channel.package,channel.env)
    process_output(channel.base+["shell","input",*args],channel.env,timeout=8)


class VideoHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=False

    def __init__(self,channels,token,shutdown_event):
        self.channels,self.token,self.shutdown_event=channels,token,shutdown_event
        self.authorized_until=0.0

        # Bind only the loopback interface; never expose a LAN/public listener.
        self.viewers=threading.BoundedSemaphore(MAX_VIEWERS)
        super().__init__(("127.0.0.1",0),VideoHandler)


class VideoHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_GET(self):
        self.connection.settimeout(3)
        parts=urllib.parse.urlsplit(self.path).path.split("/")
        if (len(parts)!=4 or parts[1]!="video" or not hmac.compare_digest(parts[2],self.server.token)
                or parts[3] not in self.server.channels):
            self.send_error(404)
            return
        if not self.server.viewers.acquire(blocking=False):
            self.send_error(503)
            return
        channel=self.server.channels[parts[3]]
        try:
            self.send_response(200)
            self.send_header("Content-Type","multipart/x-mixed-replace; boundary=admframe")
            self.send_header("Cache-Control","no-store, no-cache, must-revalidate")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Connection","close")
            self.end_headers()
            after=0
            while not self.server.shutdown_event.is_set() and time.monotonic()<self.server.authorized_until:
                if channel.stop_event.is_set() or channel.snapshot()["state"] in ("failed","stopped"):
                    break
                frame=channel.get_frame(after)
                if frame and not self.server.shutdown_event.is_set() and time.monotonic()<self.server.authorized_until:
                    after,data=frame
                    self.wfile.write(b"--admframe\r\nContent-Type: image/jpeg\r\nContent-Length: "+str(len(data)).encode()+b"\r\n\r\n"+data+b"\r\n")
                    self.wfile.flush()
        except (OSError,ValueError):
            pass
        finally:
            self.server.viewers.release()


def serve(payload):
    job,project=payload["job"],payload["project"]
    env={k:v for k,v in os.environ.items() if k in ("PATH","HOME","USER","LOGNAME","TMPDIR","LANG","LC_ALL","ANDROID_HOME","ANDROID_SDK_ROOT","ADB_SERVER_SOCKET")}
    env.pop("ADB_SERVER_SOCKET",None)
    ffmpeg=ffmpeg_path()
    if not ffmpeg:
        raise ValueError("Install FFmpeg locally (brew install ffmpeg)")
    channels={role:Channel(role,[payload["adb"],"-s",device["serial"]],device["avd"],payload["package"],
                            payload["apk_sha256"],env,ffmpeg) for role,device in payload["devices"].items()}
    shutdown=threading.Event()
    token=secrets.token_urlsafe(32)
    server=VideoHTTPServer(channels,token,shutdown)
    server_thread=threading.Thread(target=server.serve_forever,daemon=True)
    deadline=time.monotonic()+payload["seconds"]
    expires=time.time()+payload["seconds"]
    last_input=None
    active_input=None
    input_thread=None
    input_result=[]
    def apply(pending):
        try:
            if time.time()-pending["created_at"]>5 or shutdown.is_set():
                raise ValueError("Interaction expired")
            with store.database() as db:
                authorize(db,project,job)
            interaction(channels[pending["role"]],pending["operation"],pending["fields"])
            value={"id":pending["id"],"status":"applied"}
        except (ValueError,OSError,subprocess.SubprocessError):
            value={"id":pending["id"],"status":"rejected"}
        input_result.append(value)
    try:
        server_thread.start()
        for channel in channels.values():
            channel.begin()
        while time.monotonic()<deadline:
            with store.database() as db:
                db.execute("BEGIN IMMEDIATE")
                authorize(db,project,job)
                if input_thread is not None and not input_thread.is_alive():
                    last_input=input_result.pop() if input_result else {"id":active_input,"status":"rejected"}
                    store.put_setting(db,key(job,"input"),None)
                    input_thread=None
                pending=store.setting(db,key(job,"input"),None)
                store.put_setting(db,key(job,"status"),{"heartbeat":time.time(),"expires_at":expires,
                    "port":server.server_port,"token":token,"roles":{r:c.snapshot() for r,c in channels.items()},
                    "last_input":last_input})
            # Fail closed even when SQLite or the worker stops responding.
            server.authorized_until=min(deadline,time.monotonic()+1.0)
            if pending and input_thread is None:
                active_input=pending["id"]
                input_thread=threading.Thread(target=apply,args=(pending,),daemon=True)
                input_thread.start()
            if all(c.stop_event.is_set() for c in channels.values()) and input_thread is None:
                break
            time.sleep(0.15)
        return {r:c.snapshot() for r,c in channels.items()}
    finally:
        shutdown.set()
        server.authorized_until=0.0
        if input_thread:
            input_thread.join(timeout=2)
        for channel in channels.values():
            channel.end()
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=2)
        with store.database() as db:
            store.put_setting(db,key(job,"status"),None)
            store.put_setting(db,key(job,"input"),None)


def run(lab):
    import adm_device_lab as device_lab
    if not ffmpeg_path():
        raise ValueError("Install FFmpeg locally (brew install ffmpeg)")
    steps=lab.request["steps"]
    devices={}
    for step in steps:
        role=step["role"]
        base=lab.require_device(role)
        lab.require_installed(role,base)
        if lab.foreground(base)!={lab.package}:
            raise ValueError("Open the exact test application before streaming")
        devices[role]=lab.pair[role]
    payload={"job":lab.job["id"],"project":lab.project["id"],"adb":lab.adb,
             "package":lab.package,"apk_sha256":lab.request["artifact_sha256"],
             "devices":devices,"seconds":steps[0]["seconds"],"output":str(lab.work/"video-report.json")}
    try:
        lab.runner.run(lab.work,[sys.executable,str(pathlib.Path(__file__).resolve()),"--serve"],
                       "Run continuous H.264 to MJPEG video transport",input_data=json.dumps(payload).encode(),
                       env={"ADM_DATA_DIR":str(store.ROOT)},quiet=True)
    finally:
        # Also clear capabilities after cancellation or abnormal child exit.
        with store.database() as db:
            store.put_setting(db,key(lab.job["id"],"status"),None)
            store.put_setting(db,key(lab.job["id"],"input"),None)
        report=lab.work/"video-report.json"
        if report.is_file():
            lab.record(report,"lab-report",{})
    report=json.loads((lab.work/"video-report.json").read_text())
    if not report.get("passed"):
        raise ValueError("No continuous video was received for one or more selected devices")
    return "Continuous video session finished"


if __name__=="__main__":
    if sys.argv[1:]!=["--serve"]:
        raise SystemExit(2)
    payload=json.load(sys.stdin)
    result=serve(payload)
    report={"passed":all(s["frames"]>0 for s in result.values()),"steps":[
        {"number":i,"role":role,"action":"continuous_video","status":"passed" if state["frames"] else "failed",
         "result":{"frames":state["frames"],"recorded":False}}
        for i,(role,state) in enumerate(result.items(),1)],"simulated":False,"cleanup":[]}
    pathlib.Path(payload["output"]).write_text(json.dumps(report))
