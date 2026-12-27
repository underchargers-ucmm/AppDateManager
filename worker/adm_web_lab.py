"""Pinned TSKR Expo Web development jobs. Separate opt-in from the ordinary Browser Lab."""
import base64
import hashlib
import io
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

from adm_store import ROOT, SHA, database, project_row, setting, put_setting, digest_file
from adm_files import PRIVATE_TEXT
import adm_browser as browser

REPOS={"https://github.com/underchargers-ucmm/tskr.git","https://github.com/underchargers-ucmm/tskr"}
ORIGIN="http://127.0.0.1:8088"
ROLES={"client","tasker"}
PILLOW="13.0.0"
MAX_IMAGE=8*1024*1024
MAX_STEPS=80
# Inputs are typed, not JavaScript, shell, arbitrary URL, selector or filesystem access.
ACTIONS={
 "goto":{"path"}, "click":{"label"}, "fill":{"label","text"}, "assert_text":{"text"},
 "assert_absent":{"text"}, "screenshot":set(), "hierarchy":set(), "bounds":{"label"},
 "tap":{"x","y"}, "swipe":{"x","y","to_x","to_y"}, "scroll":{"x","y","dy"},
 "offline":{"enabled"}, "network":{"latency","download","upload"},
 "geolocation":{"latitude","longitude","accuracy"}, "permissions":{"names"},
 "login":set(), "wait":{"milliseconds"}, "upload_fixture":{"label"},
 "compare":{"reference","tolerance","max_changed_percent"}
}
CREDENTIALS={"TSKR_WEB_LAB_PUBLISHABLE_KEY","TSKR_WEB_LAB_MAPBOX_TOKEN",
             "TSKR_WEB_LAB_CLIENT_EMAIL","TSKR_WEB_LAB_CLIENT_PASSWORD",
             "TSKR_WEB_LAB_TASKER_EMAIL","TSKR_WEB_LAB_TASKER_PASSWORD"}

def allowed_repo(project):
    if project["repo"] not in REPOS or project["adapter"]!="expo" or project["directory"]!="mobile":
        raise ValueError("Web Lab is available only for the configured TSKR Expo mobile project")

def test_ref(value):
    if value in ("",None): return None
    if not isinstance(value,str) or not re.fullmatch(r"[a-z0-9]{20}",value):
        raise ValueError("Use the exact isolated Supabase project ref")
    h=2166136261
    for char in value: h=((h^ord(char))*16777619)&0xffffffff
    if h==0x028a7547:
        raise ValueError("The canonical production backend is forbidden in Web Lab")
    return value

def config(db,project):
    current=project_row(db,project)
    value=setting(db,"web_lab:"+project,{})
    return value if value.get("repo")==current["repo"] and current["repo"] in REPOS and current["adapter"]=="expo" and current["directory"]=="mobile" else {}

def configure(project,enabled,approved,backend_ref=None,mapbox=False):
    if approved is not True or type(enabled) is not bool or type(mapbox) is not bool:
        raise ValueError("Explicit local Web Lab authorization is required")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row=project_row(db,project);allowed_repo(row)
        if db.execute("SELECT 1 FROM jobs WHERE project=? AND kind IN ('web_lab','web_lab_install') AND state IN ('queued','running','publishing')",(project,)).fetchone():
            raise ValueError("Finish or cancel the active Web Lab job before changing approval")
        put_setting(db,"web_lab:"+project,{"repo":row["repo"],"enabled":enabled,
            "origin":ORIGIN,"backend_ref":test_ref(backend_ref) if enabled else None,"mapbox":enabled and mapbox})
    return status(project)

def status(project):
    with database() as db:
        cfg=config(db,project)
        rows=[dict(row) for row in db.execute("SELECT id,sha,state,kind,detail FROM jobs WHERE project=? AND kind IN ('web_lab','web_lab_install') ORDER BY id DESC LIMIT 20",(project,))]
    return {"enabled":cfg.get("enabled",False),"origin":ORIGIN,"backend_ref":cfg.get("backend_ref"),
        "mapbox":cfg.get("mapbox",False),"runtime_present":browser.venv_python().is_file(),"runs":rows}

def number(value,lo,hi):
    return type(value) in (int,float) and math.isfinite(value) and lo<=value<=hi

def text(value):
    return isinstance(value,str) and 0<len(value)<=500 and not PRIVATE_TEXT.search(value) and all(ord(c)>=32 for c in value)

def relative_path(value):
    if not text(value) or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return False
    parsed=urllib.parse.urlsplit(value)
    return not parsed.netloc and not parsed.scheme and not parsed.fragment and not re.search(r"(?:token|password|secret|code|session)=",parsed.query,re.I)

def validate(steps,options,has_backend):
    if not isinstance(steps,list) or not 1<=len(steps)<=MAX_STEPS:
        raise ValueError("Provide 1–80 typed Web Lab steps")
    if not isinstance(options,dict) or set(options)-{"width","height","headed","hold_seconds","video","trace"}:
        raise ValueError("Unknown Web Lab option")
    opts={"width":390,"height":844,"headed":False,"hold_seconds":0,"video":False,"trace":False,**options}
    if not all(type(opts[k]) is bool for k in ("headed","video","trace")) or not all(type(opts[k]) is int for k in ("width","height","hold_seconds")) or not (320<=opts["width"]<=1024 and 480<=opts["height"]<=1600 and 0<=opts["hold_seconds"]<=180):
        raise ValueError("Use a mobile viewport and bounded headed hold")
    if opts["hold_seconds"] and not opts["headed"]:raise ValueError("Headed hold requires a visible browser")
    opened=set();login_roles=set();screens=0
    for step in steps:
        if not isinstance(step,dict) or not isinstance(step.get("action"),str) or step["action"] not in ACTIONS or step.get("role") not in ROLES:
            raise ValueError("Use a supported action and Client or Tasker role")
        action=step["action"];role=step["role"]
        if set(step)!={"action","role"}|ACTIONS[action]:raise ValueError("Unexpected or missing step fields")
        if role not in opened and action!="goto":raise ValueError("Start each independent browser session with goto")
        if action=="goto":
            if not relative_path(step["path"]):raise ValueError("Only relative application routes are supported")
            opened.add(role)
        for key in ("label","text"):
            if key in step and not text(step[key]):raise ValueError("Use bounded synthetic test inputs")
        if action=="login":
            if not has_backend or role in login_roles:raise ValueError("Login requires an isolated backend and one login per session")
            login_roles.add(role)
        if action=="offline" and type(step["enabled"]) is not bool:raise ValueError("Choose online or offline")
        if action=="network" and not all(number(step[k],0,limit) for k,limit in (("latency",5000),("download",50_000_000),("upload",50_000_000))):raise ValueError("Invalid network conditions")
        if action=="geolocation" and not all(number(step[k],lo,hi) for k,lo,hi in (("latitude",-90,90),("longitude",-180,180),("accuracy",1,5000))):raise ValueError("Invalid simulated location")
        if action=="permissions" and (not isinstance(step["names"],list) or any(n not in ("geolocation","camera","microphone","notifications") for n in step["names"])):raise ValueError("Unsupported simulated permission")
        for k in ("x","to_x","y","to_y"):
            if k in step and not number(step[k],0,opts["width"]-1 if "x" in k else opts["height"]-1):raise ValueError("Point outside viewport")
        if action=="scroll" and not number(step["dy"],-3000,3000):raise ValueError("Invalid scroll")
        if action=="wait" and not number(step["milliseconds"],0,10000):raise ValueError("Wait is limited to 10 seconds")
        if action=="compare":
            if not isinstance(step["reference"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.png",step["reference"]):raise ValueError("Select a locally enrolled PNG reference by filename")
            if not number(step["tolerance"],0,50) or not number(step["max_changed_percent"],0,100):raise ValueError("Invalid comparison thresholds")
            screens+=2
        if action=="screenshot":screens+=1
    if screens>20:raise ValueError("Capture at most 20 images per run")
    # Raw trace and video can contain session material, including manually entered credentials.
    if has_backend and (opts["trace"] or opts["video"]):raise ValueError("Trace/video are restricted to disconnected synthetic scenarios")
    return steps,opts

def prepare(db,project,data):
    allowed_repo(project)
    cfg=config(db,project["id"])
    if data.get("approved") is not True or not cfg.get("enabled"):raise ValueError("Authorize Web Lab locally first")
    if data["kind"]=="web_lab_install":return {"configuration":cfg}
    sha=data.get("sha")
    if not isinstance(sha,str) or not SHA.fullmatch(sha):raise ValueError("Pin the exact TSKR source commit")
    steps,options=validate(data.get("steps"),data.get("options",{}),bool(cfg.get("backend_ref")))
    return {"configuration":cfg,"steps":steps,"options":options,"sha":sha}

def install(runner,work):
    old=runner.env;runner.env=browser.isolated_env()
    try:
        if not browser.venv_python().is_file():
            runner.run(work,[sys.executable,"-m","venv",str(ROOT/"browser-venv")],"Create dedicated browser runtime")
        runner.run(work,[str(browser.venv_python()),"-m","pip","install","--index-url","https://pypi.org/simple","playwright=="+browser.VERSION,"Pillow=="+PILLOW],"Install pinned Web Lab dependencies")
        runner.run(work,[str(browser.venv_python()),"-m","playwright","install","chromium"],"Install isolated Chromium")
    finally:runner.env=old
    return "Web Lab runtime installed"

def credentials(runner,project,request):
    import adm_keys
    cfg=request["configuration"]
    wanted=set()
    if cfg.get("backend_ref"):wanted.add("TSKR_WEB_LAB_PUBLISHABLE_KEY")
    if cfg.get("mapbox"):wanted.add("TSKR_WEB_LAB_MAPBOX_TOKEN")
    for step in request["steps"]:
        if step["action"]=="login":
            prefix="TSKR_WEB_LAB_"+step["role"].upper()
            wanted.update((prefix+"_EMAIL",prefix+"_PASSWORD"))
    if not wanted:return {}
    with database() as db:
        rows={r["name"]:r for r in adm_keys.assigned(db,project["id"],"web-lab") if r.get("target_environment")=="web-lab" and r["name"] in CREDENTIALS}
    if wanted-rows.keys():raise ValueError("Assign the required synthetic Web Lab credentials in Key Manager, environment web-lab")
    values={}
    for name in wanted:
        if rows[name]["kind"] in adm_keys.FILE_KINDS:raise ValueError("Web Lab accepts only text credentials")
        values[name]=adm_keys.working_value(rows[name]);runner.add_secret(values[name])
    if cfg.get("backend_ref") and not re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+",values["TSKR_WEB_LAB_PUBLISHABLE_KEY"]):raise ValueError("Use a publishable test-project key only")
    if cfg.get("mapbox") and not values["TSKR_WEB_LAB_MAPBOX_TOKEN"].startswith("pk."):raise ValueError("Use a public test Mapbox token only")
    if values.get("TSKR_WEB_LAB_CLIENT_EMAIL","").casefold()==values.get("TSKR_WEB_LAB_TASKER_EMAIL","").casefold() and "TSKR_WEB_LAB_CLIENT_EMAIL" in values and "TSKR_WEB_LAB_TASKER_EMAIL" in values:raise ValueError("Client and Tasker require separate test identities")
    return values

def run(runner,project,job,request,work,record,checkout=None):
    with database() as db:
        if config(db,project["id"])!=request["configuration"]:raise ValueError("Web Lab authorization changed")
    if job["kind"]=="web_lab_install":return install(runner,work)
    if not browser.venv_python().is_file():raise ValueError("Install Web Lab runtime first")
    if checkout is None or not (checkout/"scripts/web-lab.mjs").is_file():raise ValueError("Pinned source does not contain the TSKR Web Lab launcher")
    vals=credentials(runner,project,request)
    refs=ROOT/"web-lab-references"/project["id"]
    refs.mkdir(parents=True,exist_ok=True,mode=0o700)
    if refs.resolve()!=refs:raise ValueError("Reference directory cannot be a symlink")
    payload={"configuration":request["configuration"],"steps":request["steps"],"options":request["options"],
             "output":str(work),"checkout":str(checkout),"reference_dir":str(refs),"sha":request["sha"],"credentials":vals}
    old=runner.env
    # No native signing, production, OAuth, payment or release secrets go into the child.
    runner.env={**browser.isolated_env(),"PATH":old["PATH"]}
    try:
        runner.run(work,[str(browser.venv_python()),str(pathlib.Path(__file__).resolve()),"--scenario"],"Run pinned Expo Web Lab",input_data=json.dumps(payload).encode(),quiet=True)
    finally:
        runner.env=old
        for path in work.glob("browser-*.png"):
            if path.is_file() and path.resolve()==path and path.stat().st_size<=MAX_IMAGE:record(path,"web-lab-screen",{})
        report=work/"browser-report.json"
        if report.is_file() and report.resolve()==report and report.stat().st_size<=262144:record(report,"web-lab-report",{})
    if not report.is_file() or not json.loads(report.read_text()).get("passed"):raise ValueError("Web Lab failed; inspect recorded evidence")
    return "Web Lab scenario passed"

def evidence(project,job,artifact=None):
    with database() as db:
        if not config(db,project).get("enabled"):raise ValueError("Web Lab evidence sharing is not authorized")
        row=db.execute("SELECT id,sha,state,detail FROM jobs WHERE project=? AND id=? AND kind='web_lab'",(project,job)).fetchone()
        if not row or row["state"] in ("queued","running","publishing"):raise ValueError("Select a completed Web Lab job")
        files=[dict(r) for r in db.execute("SELECT id,path,kind,sha256 FROM artifacts WHERE project=? AND job=? AND kind IN ('web-lab-screen','web-lab-report')",(project,job))]
    out={"job":dict(row),"report":None,"screenshots":[]}
    for f in files:
        path=pathlib.Path(f["path"])
        if not path.is_file() or path.resolve()!=path or not path.is_relative_to(ROOT/"artifacts"/str(job)) or path.stat().st_size>MAX_IMAGE or digest_file(path)!=f["sha256"]:continue
        if f["kind"]=="web-lab-screen":
            if artifact==f["id"]:return base64.b64encode(path.read_bytes()).decode()
            out["screenshots"].append({"id":f["id"],"name":path.name,"sha256":f["sha256"]})
        elif path.stat().st_size<=262144:out["report"]=json.loads(path.read_text())
    if artifact is not None:raise ValueError("Verified Web Lab screenshot unavailable")
    return out

def compare(actual,reference,diff,tolerance):
    from PIL import Image,ImageChops
    with Image.open(actual) as a,Image.open(reference) as b:
        if a.size!=b.size:raise ValueError("Reference and capture dimensions differ")
        delta=ImageChops.difference(a.convert("RGB"),b.convert("RGB"))
        r,g,blue=delta.split()
        mask=ImageChops.lighter(ImageChops.lighter(r,g),blue).point(lambda n:255 if n>tolerance else 0)
        changed=mask.histogram()[255]
        heat=Image.new("RGB",a.size,(240,40,70))
        Image.composite(heat,a.convert("RGB"),mask).save(diff)
        return round(100*changed/(a.width*a.height),4)

def safe_reference(root,name):
    path=root/name
    if path.resolve()!=path or not path.is_file() or path.stat().st_size>MAX_IMAGE:raise ValueError("Reference missing or invalid; enroll the original normalized PNG locally")
    return path

def scenario(payload):
    from playwright.sync_api import sync_playwright
    from PIL import Image
    cfg=payload["configuration"];work=pathlib.Path(payload["output"])
    steps,opts=validate(payload["steps"],payload["options"],bool(cfg.get("backend_ref")))
    report={"passed":False,"sha":payload["sha"],"viewport":[opts["width"],opts["height"]],"steps":[],"diagnostics":{}}
    vals=payload["credentials"]
    app_env={k:v for k,v in os.environ.items() if k in ("PATH","HOME","TMPDIR","LANG","LC_ALL","CI","SSL_CERT_FILE")}
    app_env["TSKR_WEB_LAB_PROJECT_REF"]=cfg.get("backend_ref") or ""
    for key in ("TSKR_WEB_LAB_PUBLISHABLE_KEY","TSKR_WEB_LAB_MAPBOX_TOKEN"):
        if key in vals:app_env[key]=vals[key]
    server=None
    allowed={ORIGIN}
    backend="https://"+cfg["backend_ref"]+".supabase.co" if cfg.get("backend_ref") else None
    if backend:allowed.add(backend)
    if cfg.get("mapbox"):allowed.update(("https://api.mapbox.com","https://events.mapbox.com"))
    def websocket_origin(url):
        parsed=urllib.parse.urlsplit(url)
        return browser.url_origin(("https" if parsed.scheme=="wss" else "http")+"://"+parsed.netloc)
    try:
        # Fail if an unrelated process already owns the local port.
        import socket
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1",8088))==0:raise ValueError("Web Lab port already in use")
        server=subprocess.Popen(["node","scripts/web-lab.mjs"],cwd=payload["checkout"],env=app_env,
                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        deadline=time.monotonic()+60
        while time.monotonic()<deadline:
            if server.poll() is not None:raise ValueError("Expo launcher exited")
            try:
                with urllib.request.urlopen(ORIGIN+"/status",timeout=2) as response:
                    if response.read(1024)==b"packager-status:running":break
            except OSError:pass
            time.sleep(.4)
        else:raise ValueError("Expo server did not become ready")
        with sync_playwright() as p:
            chrome=p.chromium.launch(headless=not opts["headed"])
            sessions={}
            private=work/"private-local-evidence"
            if opts["video"] or opts["trace"]:private.mkdir(mode=0o700,exist_ok=True)
            try:
                for role in sorted({s["role"] for s in steps}):
                    context=chrome.new_context(viewport={"width":opts["width"],"height":opts["height"]},
                        device_scale_factor=1,is_mobile=True,has_touch=True,locale="en-PH",timezone_id="Asia/Manila",
                        accept_downloads=False,service_workers="block",**({"record_video_dir":str(private/role)} if opts["video"] else {}))
                    page=context.new_page()
                    diag={"console_errors":0,"page_errors":0,"http_errors":0,"failed_requests":0,"blocked_requests":0}
                    report["diagnostics"][role]=diag
                    def increment(name,d=diag):d[name]+=1
                    def route_request(route,d=diag):
                        target=browser.url_origin(route.request.url)
                        if target not in allowed or (route.request.is_navigation_request() and target!=ORIGIN):
                            d["blocked_requests"]+=1;route.abort();return
                        try:
                            # Redirects are never followed automatically to other origins.
                            response=route.fetch(max_redirects=0,timeout=60000)
                            if 300<=response.status<400 and response.headers.get("location"):
                                route.fulfill(status=409,body="Web Lab redirect blocked")
                            else:route.fulfill(response=response)
                        except Exception:route.abort()
                    context.route("**/*",route_request)
                    def socket_route(ws):
                        target=websocket_origin(ws.url)
                        if target==ORIGIN or backend and target==backend and urllib.parse.urlsplit(ws.url).path.startswith("/realtime/v1/"):
                            ws.connect_to_server()
                        else:ws.close()
                    context.route_web_socket("**/*",socket_route)
                    context.on("page",lambda other,primary=page:other.close() if other!=primary else None)
                    page.on("pageerror",lambda _,d=diag: d.__setitem__("page_errors",d["page_errors"]+1))
                    page.on("console",lambda m,d=diag:d.__setitem__("console_errors",d["console_errors"]+1) if m.type=="error" else None)
                    page.on("response",lambda r,d=diag:d.__setitem__("http_errors",d["http_errors"]+1) if r.status>=400 else None)
                    page.on("requestfailed",lambda _,d=diag:d.__setitem__("failed_requests",d["failed_requests"]+1))
                    page.set_default_timeout(12000);page.set_default_navigation_timeout(90000)
                    if opts["trace"]:context.tracing.start(screenshots=True,snapshots=True,sources=False)
                    sessions[role]=(context,page,context.new_cdp_session(page))
                for index,step in enumerate(steps,1):
                    role=step["role"];action=step["action"];context,page,cdp=sessions[role]
                    item={"number":index,"role":role,"action":action,"status":"running"};report["steps"].append(item)
                    try:
                        if action=="goto":
                            response=page.goto(ORIGIN+step["path"],wait_until="domcontentloaded")
                            if response is None or response.status>=400:raise ValueError("Application route did not load")
                        elif action=="login":
                            prefix="TSKR_WEB_LAB_"+role.upper()
                            page.get_by_label("Test email",exact=True).fill(vals[prefix+"_EMAIL"])
                            page.get_by_label("Test password",exact=True).fill(vals[prefix+"_PASSWORD"])
                            page.get_by_role("button",name="Sign in to test backend",exact=True).click()
                            page.get_by_label("Test password",exact=True).wait_for(state="hidden",timeout=30000)
                        elif action=="click":page.get_by_text(step["label"],exact=True).click()
                        elif action=="fill":
                            field=page.get_by_label(step["label"],exact=True)
                            if (field.get_attribute("type") or "").lower() in ("password","file","hidden"):raise ValueError("Sensitive inputs require dedicated login or synthetic file action")
                            field.fill(step["text"])
                        elif action=="assert_text":page.get_by_text(step["text"],exact=True).wait_for(state="visible")
                        elif action=="assert_absent":page.get_by_text(step["text"],exact=True).wait_for(state="hidden")
                        elif action=="hierarchy":
                            if page.locator('input[type=password]:visible').count():raise ValueError("Evidence unavailable on credential forms")
                            tree=page.locator("body").aria_snapshot()
                            item["hierarchy"]="[redacted]" if PRIVATE_TEXT.search(tree) else tree[:12000]
                        elif action=="bounds":
                            box=page.get_by_label(step["label"],exact=True).bounding_box()
                            if box is None:raise ValueError("Element unavailable")
                            item["bounds"]=box
                        elif action=="tap":page.touchscreen.tap(step["x"],step["y"])
                        elif action=="swipe":
                            cdp.send("Input.dispatchTouchEvent",{"type":"touchStart","touchPoints":[{"x":step["x"],"y":step["y"]}]})
                            for i in range(1,11):
                                cdp.send("Input.dispatchTouchEvent",{"type":"touchMove","touchPoints":[{"x":step["x"]+(step["to_x"]-step["x"])*i/10,"y":step["y"]+(step["to_y"]-step["y"])*i/10}]})
                                page.wait_for_timeout(20)
                            cdp.send("Input.dispatchTouchEvent",{"type":"touchEnd","touchPoints":[]})
                        elif action=="scroll":page.mouse.move(step["x"],step["y"]);page.mouse.wheel(0,step["dy"])
                        elif action=="offline":context.set_offline(step["enabled"])
                        elif action=="network":
                            cdp.send("Network.enable");cdp.send("Network.emulateNetworkConditions",{"offline":False,"latency":step["latency"],"downloadThroughput":step["download"],"uploadThroughput":step["upload"]})
                        elif action=="geolocation":context.set_geolocation({k:step[k] for k in ("latitude","longitude","accuracy")})
                        elif action=="permissions":context.grant_permissions(step["names"],origin=ORIGIN)
                        elif action=="wait":page.wait_for_timeout(step["milliseconds"])
                        elif action=="upload_fixture":
                            fixture=io.BytesIO();Image.new("RGB",(640,480),(75,140,140)).save(fixture,format="JPEG")
                            page.get_by_label(step["label"],exact=True).set_input_files({"name":"synthetic-web-lab.jpg","mimeType":"image/jpeg","buffer":fixture.getvalue()})
                        elif action in ("screenshot","compare"):
                            if page.locator('input[type=password]:visible').count():raise ValueError("Evidence unavailable on credential forms")
                            # Capture actual RN Web output, after fonts settle, at the exact viewport.
                            page.evaluate("document.fonts.ready")
                            path=work/("browser-%02d-%s.png"%(index,role))
                            page.screenshot(path=str(path),animations="disabled",timeout=15000)
                            item["screenshot"]=path.name
                            if action=="compare":
                                reference=safe_reference(pathlib.Path(payload["reference_dir"]),step["reference"])
                                diff=work/("browser-%02d-%s-diff.png"%(index,role))
                                item["reference_sha256"]=digest_file(reference)
                                item["changed_percent"]=compare(path,reference,diff,step["tolerance"])
                                item["difference"]=diff.name
                                if item["changed_percent"]>step["max_changed_percent"]:raise ValueError("Visual mismatch")
                        if browser.url_origin(page.url)!=ORIGIN:raise ValueError("Browser left the authorized application")
                        item["status"]="passed"
                    except Exception as exc:
                        item["status"]="failed";item["error"]=type(exc).__name__
                        # Failure evidence is intentionally omitted during login or when password fields are visible.
                        if action!="login" and not page.locator('input[type=password]:visible').count():
                            try:page.screenshot(path=str(work/("browser-%02d-%s-failure.png"%(index,role))),timeout=3000)
                            except Exception:pass
                        raise
                if opts["hold_seconds"]:
                    # Bounded operator interaction; no persistent profile or browser remote-debug endpoint.
                    next(iter(sessions.values()))[1].wait_for_timeout(opts["hold_seconds"]*1000)
                report["passed"]=True
            finally:
                for role,(context,page,cdp) in sessions.items():
                    if opts["trace"]:
                        try:context.tracing.stop(path=str(private/(role+"-trace.zip")))
                        except Exception:pass
                    context.close()
                chrome.close()
    except Exception as exc:report["error"]=type(exc).__name__
    finally:
        if server is not None:
            server.terminate()
            try:server.wait(timeout=5)
            except subprocess.TimeoutExpired:server.kill();server.wait()
        (work/"browser-report.json").write_text(json.dumps(report,ensure_ascii=False))
    return 0

if __name__=="__main__":
    if sys.argv[1:]==["--scenario"]:raise SystemExit(scenario(json.load(sys.stdin)))
    raise SystemExit(2)
