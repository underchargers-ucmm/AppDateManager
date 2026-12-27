"""Dedicated, locally authorized browser scenarios. No personal browser or arbitrary JS."""
import base64
import json
import os
import pathlib
import re
import sys
import time
import hashlib
import shutil
import urllib.parse

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

from adm_store import ROOT, database, project_row, setting, put_setting, digest_file
from adm_files import PRIVATE_TEXT

VERSION = "1.65.2"
ACTIONS = {"goto": {"path"}, "goto_origin": {"origin","path"}, "click": {"label"}, "fill": {"label", "text"},
           "assert_text": {"text"}, "screenshot": set(), "hierarchy": set(),
           "oauth_assert_authorization": {"origin","path"}, "oauth_assert_return": {"path","text"}}
JOB_KINDS = {"browser_install", "browser_lab"}
MAX_SCREEN = 8 * 1024 * 1024


def origin(value):
    if not isinstance(value, str) or len(value) > 250 or re.search(r"[\s\\]", value):
        raise ValueError("Enter a test origin, not a URL with credentials or a path")
    parsed = urllib.parse.urlsplit(value)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise ValueError("Use an origin with no credentials, path, query or fragment")
    host = parsed.hostname
    if not host or parsed.scheme not in ("http", "https"):
        raise ValueError("Use an HTTP loopback or HTTPS test origin")
    if parsed.scheme == "http" and host not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("HTTP is restricted to a local test server")
    if not re.fullmatch(r"[a-zA-Z0-9.-]+|::1", host):
        raise ValueError("Use a valid test host")
    port = parsed.port
    return parsed.scheme + "://" + ("[" + host + "]" if ":" in host else host) + (":" + str(port) if port and port != (443 if parsed.scheme == "https" else 80) else "")


def url_origin(url):
    p = urllib.parse.urlsplit(url)
    try:
        return origin(p.scheme + "://" + p.netloc)
    except ValueError:
        return None


def validate_steps(steps, oauth_test=False):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 30:
        raise ValueError("Provide 1–30 Browser Lab steps")
    if not isinstance(steps[0], dict) or steps[0].get("action") != "goto":
        raise ValueError("Start each isolated browser run with goto")
    screens = 0
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("action"), str) or step["action"] not in ACTIONS:
            raise ValueError("Unsupported Browser Lab action")
        action = step["action"]
        if action.startswith("oauth_") and not oauth_test:
            raise ValueError("Locally authorize synthetic OAuth testing first")
        if oauth_test and action in {"screenshot","hierarchy"}:
            raise ValueError("OAuth test reports contain assertions only, not screenshots or page hierarchy")
        if set(step) != {"action"} | ACTIONS[action]:
            raise ValueError("Unexpected or missing Browser Lab fields")
        for field in ACTIONS[action]:
            text = step[field]
            if not isinstance(text, str) or not text or len(text) > 500 or PRIVATE_TEXT.search(text) or any(ord(c) < 32 for c in text):
                raise ValueError("Use bounded, synthetic browser test inputs")
        if action in ("goto","goto_origin","oauth_assert_authorization","oauth_assert_return"):
            if "origin" in step:
                origin(step["origin"])
            p = step["path"]
            if not p.startswith("/") or p.startswith("//") or "\\" in p or urllib.parse.urlsplit(p).netloc:
                raise ValueError("Navigation must use a relative path on the approved test origin")
        if action == "screenshot":
            screens += 1
    if screens > 8:
        raise ValueError("Capture at most eight screenshots per run")
    if oauth_test:
        actions = [s["action"] for s in steps]
        if ("oauth_assert_authorization" not in actions or "oauth_assert_return" not in actions
                or actions.index("oauth_assert_authorization") >= actions.index("oauth_assert_return")):
            raise ValueError("Include ordered OAuth authorization and return assertions")
    return steps


def approved_redirect(request_url, location, status, method, allowed):
    if status not in (301,302,303,307,308) or not isinstance(location,str) or len(location)>8192:
        raise ValueError("Unsupported synthetic OAuth redirect")
    destination = urllib.parse.urljoin(request_url,location)
    if url_origin(destination) not in allowed or any(ord(c)<32 for c in destination):
        raise ValueError("OAuth redirect outside approved test origins")
    # Only GET-style navigations are replayed. A 307/308 with a POST must
    # preserve its body and is deliberately unsupported.
    if method!="GET" and not (method=="POST" and status in (302,303)):
        raise ValueError("OAuth redirect method cannot be safely replayed")
    return destination


def authorization_assertion(url, provider, path, app):
    parsed=urllib.parse.urlsplit(url)
    params=urllib.parse.parse_qs(parsed.query,keep_blank_values=True)
    def one(name):
        values=params.get(name,[])
        return values[0] if len(values)==1 else ""
    if (url_origin(url)!=provider or parsed.path!=path or one("response_type")!="code"
            or not 16<=len(one("state"))<=2048 or one("code_challenge_method")!="S256"
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}",one("code_challenge"))
            or url_origin(one("redirect_uri"))!=app or parsed.fragment
            or not one("client_id")):
        raise ValueError("Expected authorization-code request with state, S256 PKCE and approved application callback")
    return True


def return_assertion(url, app, path):
    parsed=urllib.parse.urlsplit(url)
    params=urllib.parse.parse_qs(parsed.query,keep_blank_values=True)
    if (url_origin(url)!=app or parsed.path!=path or parsed.fragment
            or set(params)&{"code","state","error","error_description","access_token","refresh_token","id_token","token"}):
        raise ValueError("Expected a clean application return URL without authorization secrets or error")
    return True


def config(db, project):
    current = project_row(db, project)
    result = setting(db, "browser_lab:" + project, {})
    if result.get("repo") != current["repo"]:
        return {}
    return result


def configure(project, value, enabled, approved, extra_origins=None, oauth_test=False):
    if approved is not True or type(enabled) is not bool:
        raise ValueError("Approve the dedicated test origin locally")
    if type(oauth_test) is not bool:
        raise ValueError("Explicit synthetic OAuth testing preference required")
    target = origin(value) if enabled else None
    if extra_origins is not None and (not isinstance(extra_origins,list) or len(extra_origins)>12):
        raise ValueError("Approve at most 12 additional trusted test origins")
    allowed = sorted({origin(x) for x in (extra_origins or [])} | {target}) if enabled else []
    if enabled and oauth_test and len(allowed)<2:
        raise ValueError("Authorize the test application and a separate synthetic identity provider origin")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = project_row(db, project)
        put_setting(db, "browser_lab:" + project, {"repo": current["repo"], "origin": target, "enabled": enabled, "allowed_origins": allowed, "oauth_test":enabled and oauth_test})
    return status(project)


def venv_python():
    return ROOT / "browser-venv" / "bin" / "python"


def status(project):
    with database() as db:
        cfg = config(db, project)
        jobs = [dict(r) for r in db.execute("SELECT id,state,kind,detail FROM jobs WHERE project=? AND kind IN ('browser_lab','browser_install') ORDER BY id DESC LIMIT 10", (project,))]
        profiles={provider:profile_info(db,project,provider) for provider in PROVIDER_ORIGINS}
    return {"profiles":profiles,"enabled": bool(cfg.get("enabled")), "origin": cfg.get("origin"), "allowed_origins":cfg.get("allowed_origins",[cfg["origin"]] if cfg.get("origin") else []),
            "runtime_present": venv_python().is_file(), "oauth_test":bool(cfg.get("oauth_test")), "runs": jobs}


def prepare(db, project, data):
    if data.get("approved") is not True:
        raise ValueError("Approve this browser operation")
    cfg = config(db, project["id"])
    if not cfg.get("enabled"):
        raise ValueError("Configure and authorize a test origin locally")
    result = {"configuration": cfg}
    if data["kind"] == "browser_lab":
        result["steps"] = validate_steps(data.get("steps"), oauth_test=bool(cfg.get("oauth_test")))
    return result


def isolated_env():
    home = ROOT / "browser-home"
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    return {"HOME": str(home), "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "TMPDIR": str(home), "PYTHONNOUSERSITE": "1", "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "PLAYWRIGHT_BROWSERS_PATH": str(ROOT / "browser-binaries"),
            "PIP_CONFIG_FILE": os.devnull, "PIP_DISABLE_PIP_VERSION_CHECK": "1"}


PROVIDER_ORIGINS = {"google":"https://accounts.google.com", "apple":"https://appleid.apple.com"}

PROFILE_LIFETIME = 7 * 86400


def profile_path(project, provider):
    if not isinstance(provider,str) or provider not in PROVIDER_ORIGINS:
        raise ValueError("Select Google or Apple")
    root=ROOT/"oauth-test-profiles"
    path=root/hashlib.sha256(project.encode()).hexdigest()/provider
    if path.resolve()!=path:
        raise ValueError("OAuth profile path is linked or outside ADM")
    return path


def profile_key(project,provider):
    return "browser_oauth_profile:"+project+":"+provider


def profile_info(db,project,provider):
    item=setting(db,profile_key(project,provider),None)
    cfg=config(db,project)
    path=profile_path(project,provider)
    if not item:
        return {"state":"orphaned" if path.exists() else "empty"}
    valid=(cfg.get("enabled") and item.get("configuration")==cfg and item.get("expires_at",0)>time.time())
    state="ready" if valid else "expired_or_changed"
    if valid and (not path.is_dir() or item.get("reauthentication_required")):
        state="reauthentication_required"
    return {"state":state,"expires_at":item.get("expires_at"),"last_check":item.get("last_check")}


def clear_profile(project,provider,approved):
    if approved is not True:
        raise ValueError("Approve clearing only the dedicated local test profile")
    from adm_store import ACTIVE
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db,project)
        if db.execute(f"SELECT 1 FROM jobs WHERE project=? AND kind IN ('browser_lab','browser_install') AND state IN {ACTIVE}",(project,)).fetchone():
            raise ValueError("Finish the active browser job before clearing a test session")
        path=profile_path(project,provider)
        if path.exists():
            shutil.rmtree(path)
        put_setting(db,profile_key(project,provider),None)
    return {"cleared":True}


def reuse_request(db,project,provider,approved):
    if approved is not True:
        raise ValueError("Approve verification of the retained dedicated test session")
    cfg=config(db,project["id"])
    if profile_info(db,project["id"],provider)["state"]!="ready":
        raise ValueError("Enroll or renew the dedicated test session locally first")
    item=setting(db,profile_key(project["id"],provider),None)
    return {"configuration":cfg,"provider_acceptance":{**item["acceptance"],"session_mode":"reuse"},
            "profile_expires_at":item["expires_at"]}



def validate_authenticated_checks(checks):
    if not isinstance(checks,list) or len(checks)>10:
        raise ValueError("Configure up to 10 read-only authenticated page checks")
    for check in checks:
        if not isinstance(check,dict) or set(check)!={"path","text"}:
            raise ValueError("Each check needs a relative path and exact visible test marker")
        path,text=check["path"],check["text"]
        if (not isinstance(path,str) or not path.startswith("/") or path.startswith("//") or len(path)>500
                or "\\" in path or any(ord(c)<32 for c in path) or urllib.parse.urlsplit(path).query
                or urllib.parse.urlsplit(path).fragment):
            raise ValueError("Use an application-relative path without query or fragment")
        if not isinstance(text,str) or not 1<=len(text)<=160 or PRIVATE_TEXT.search(text) or any(ord(c)<32 for c in text):
            raise ValueError("Use a short synthetic visible assertion marker")
    return checks


def renewal_request(db,project,provider,approved):
    if approved is not True:
        raise ValueError("Approve local reauthentication of this dedicated test profile")
    path=profile_path(project["id"],provider)
    cfg=config(db,project["id"])
    item=setting(db,profile_key(project["id"],provider),None)
    if not item or not cfg.get("enabled") or item.get("configuration")!=cfg:
        raise ValueError("Application approval changed; enroll a new profile manually")
    acceptance=item["acceptance"]
    validate_authenticated_checks(acceptance.get("checks",[]))
    if path.exists():
        shutil.rmtree(path)
    put_setting(db,profile_key(project["id"],provider),{**item,"reauthentication_required":True})
    return {"configuration":cfg,"provider_acceptance":{**acceptance,"session_mode":"enroll"}}


def provider_request(db, project, data):
    if data.get("approved") is not True:
        raise ValueError("Locally approve the actual-provider test using a dedicated test account")
    cfg=config(db,project["id"])
    if not cfg.get("enabled"):
        raise ValueError("Authorize the test application origin first")
    provider=data.get("provider")
    if not isinstance(provider,str) or provider not in PROVIDER_ORIGINS:
        raise ValueError("Select Google or Apple")
    for key in ("start_path","return_path"):
        value=data.get(key)
        if (not isinstance(value,str) or not value.startswith("/") or value.startswith("//")
                or len(value)>500 or "\\" in value or any(ord(c)<32 for c in value)
                or urllib.parse.urlsplit(value).query or urllib.parse.urlsplit(value).fragment):
            raise ValueError("Use a plain application-relative path without query or fragment")
    marker=data.get("marker")
    if not isinstance(marker,str) or not 1<=len(marker)<=160 or PRIVATE_TEXT.search(marker) or any(ord(c)<32 for c in marker):
        raise ValueError("Enter a short non-sensitive visible signed-in marker")
    checks=validate_authenticated_checks(data.get("checks",[]))
    retain=data.get("retain_session",False)
    if type(retain) is not bool:
        raise ValueError("Explicitly choose whether to retain the dedicated session")
    if retain and profile_path(project["id"],provider).exists():
        raise ValueError("Clear the previous test profile locally before enrolling a new one")
    return {"configuration":cfg,"provider_acceptance":{"provider":provider,"start_path":data["start_path"],
            "return_path":data["return_path"],"marker":marker,"checks":checks,"session_mode":"enroll" if retain else "fresh"}}


def provider_acceptance(payload):
    """Dedicated Chromium profile only; provider credentials are never extracted."""
    from playwright.sync_api import sync_playwright
    target=origin(payload["origin"])
    cfg=payload["provider_acceptance"]
    provider=cfg["provider"]
    mode=cfg.get("session_mode","fresh")
    official=PROVIDER_ORIGINS[provider]
    report={"passed":False,"steps":[],"mode":"retained_session_check" if mode=="reuse" else "operator_assisted_actual_provider","provider":provider}
    observed={"provider_seen":False}
    work=pathlib.Path(payload["output"])
    try:
        with sync_playwright() as p:
            browser=None
            context=None
            try:
                if mode in ("enroll","reuse"):
                    profile=pathlib.Path(payload["profile"])
                    if profile.resolve()!=profile or not profile.is_dir():
                        raise ValueError("Dedicated profile missing")
                    context=p.chromium.launch_persistent_context(str(profile),headless=(mode=="reuse"),
                        accept_downloads=False,args=["--disable-sync"])
                else:
                    browser=p.chromium.launch(headless=False)
                    context=browser.new_context(accept_downloads=False)
                def observe(frame):
                    if frame.parent_frame is None and url_origin(frame.url)==official:
                        observed["provider_seen"]=True
                def attach(page):
                    page.on("framenavigated",observe)
                context.on("page",attach)
                page=context.pages[0] if context.pages else context.new_page()
                attach(page)
                page.goto(target+(cfg["return_path"] if mode=="reuse" else cfg["start_path"]),wait_until="domcontentloaded",timeout=20000)
                report["steps"].append({"action":"open_test_application","status":"passed"})
                deadline=time.monotonic()+(20 if mode=="reuse" else 180)
                while time.monotonic()<deadline and context.pages:
                    for tab in context.pages:
                        if tab.is_closed():
                            continue
                        if url_origin(tab.url)==official:
                            observed["provider_seen"]=True
                        if mode!="reuse" and not observed["provider_seen"]:
                            continue
                        try:
                            return_assertion(tab.url,target,cfg["return_path"])
                            marker=tab.get_by_text(cfg["marker"],exact=True)
                            if marker.count()==1 and marker.is_visible():
                                if mode!="reuse":
                                    report["steps"].append({"action":"observe_official_provider","status":"passed"})
                                report["steps"].append({"action":"verify_clean_return_and_visible_marker","status":"passed"})
                                report["passed"]=True
                                report["session_valid"]=True
                                break
                        except Exception:
                            pass
                    if report["passed"] or not context.pages:
                        break
                    context.pages[0].wait_for_timeout(500)
                if report["passed"] and mode=="reuse":
                    # Only locally enrolled, read-only checks on the exact app
                    # origin. No raw page data or arbitrary scripts in reports.
                    for index,check in enumerate(validate_authenticated_checks(cfg.get("checks",[])),1):
                        step={"action":"authenticated_page_check","number":index,"status":"failed"}
                        report["steps"].append(step)
                        try:
                            tab=context.pages[0] if context.pages else context.new_page()
                            tab.goto(target+check["path"],wait_until="domcontentloaded",timeout=10000)
                            return_assertion(tab.url,target,check["path"])
                            tab.get_by_text(check["text"],exact=True).wait_for(state="visible",timeout=5000)
                            step["status"]="passed"
                        except Exception:
                            report["passed"]=False
                            break
                elif not report["passed"]:
                    report["session_valid"]=False
                    report["steps"].append({"action":"retained_session_check" if mode=="reuse" else "operator_sign_in_and_return",
                        "status":"failed","reauthentication_required":mode=="reuse",
                        "official_provider_seen":observed["provider_seen"]})
            finally:
                if context:
                    context.close()
                if browser:
                    browser.close()
    except Exception as exc:
        report["steps"].append({"action":"provider_acceptance","status":"failed","error":type(exc).__name__})
    finally:
        (work/"browser-report.json").write_text(json.dumps(report))
    return 0


def run(runner, project, job, request, work, record):
    with database() as db:
        if config(db, project["id"]) != request["configuration"]:
            raise ValueError("Browser origin approval changed; submit a new scenario")
    old = runner.env
    runner.env = isolated_env()
    enrolled=None
    enrollment_passed=False
    try:
        if job["kind"] == "browser_install":
            if not venv_python().is_file():
                runner.run(work, [sys.executable, "-m", "venv", str(ROOT / "browser-venv")], "Create dedicated browser runtime")
            runner.run(work, [str(venv_python()), "-m", "pip", "install", "--index-url", "https://pypi.org/simple",
                              "playwright==" + VERSION], "Install pinned Playwright")
            runner.run(work, [str(venv_python()), "-m", "playwright", "install", "chromium"], "Install dedicated Chromium")
            return "Browser runtime installed; run a synthetic scenario"
        if not venv_python().is_file():
            raise ValueError("Install the dedicated Browser Lab runtime first")
        if request.get("provider_acceptance"):
            acceptance=request["provider_acceptance"]
            session_mode=acceptance.get("session_mode","fresh")
            payload={"origin":request["configuration"]["origin"],"provider_acceptance":acceptance,"output":str(work)}
            if session_mode in ("enroll","reuse"):
                profile=profile_path(project["id"],acceptance["provider"])
                if session_mode=="enroll":
                    profile.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                    profile.mkdir(mode=0o700,exist_ok=False)
                    enrolled=profile
                else:
                    with database() as db:
                        current=reuse_request(db,project,acceptance["provider"],True)
                        if current!=request:
                            raise ValueError("Retained session approval changed or expired")
                payload["profile"]=str(profile)
            mode="--provider-acceptance"
            label="Check retained test session" if session_mode=="reuse" else "Open local browser for operator-assisted actual-provider sign-in (180s)"
        else:
            oauth_test = bool(request["configuration"].get("oauth_test"))
            validate_steps(request["steps"], oauth_test=oauth_test)
            payload = {"origin": request["configuration"]["origin"], "allowed_origins":request["configuration"].get("allowed_origins",[]), "steps": request["steps"], "output": str(work), "oauth_test":oauth_test}
            mode="--scenario"
            label="Run isolated browser scenario"
        try:
            runner.run(work, [str(venv_python()), str(pathlib.Path(__file__).resolve()), mode], label,
                       input_data=json.dumps(payload).encode(), quiet=True)
        finally:
            for path in sorted(work.glob("browser-*.png")):
                if path.is_file() and path.resolve() == path and path.stat().st_size <= MAX_SCREEN:
                    record(path, "browser-screen", {})
            report = work / "browser-report.json"
            if report.is_file() and report.resolve() == report and report.stat().st_size <= 262144:
                record(report, "browser-report", {})
        if not report.is_file():
            raise ValueError("Browser runtime produced no report")
        result = json.loads(report.read_text())
        if request.get("provider_acceptance",{}).get("session_mode")=="reuse":
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                if config(db,project["id"])!=request["configuration"] or request["profile_expires_at"]<=time.time():
                    raise ValueError("Retained session authorization changed or expired during testing")
                name=profile_key(project["id"],acceptance["provider"])
                item=setting(db,name,None)
                if item is None or item["expires_at"]!=request["profile_expires_at"]:
                    raise ValueError("Retained session changed during testing")
                item["last_check"]={"at":time.time(),"passed":bool(result.get("passed")),"session_valid":result.get("session_valid")}
                if result.get("session_valid") is False:
                    item["reauthentication_required"]=True
                put_setting(db,name,item)
        if not result.get("passed"):
            raise ValueError("Retained test session or an enrolled assertion failed; inspect the report" if request.get("provider_acceptance",{}).get("session_mode")=="reuse" else "Browser scenario failed; inspect its recorded report")
        if enrolled:
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                if config(db,project["id"])!=request["configuration"]:
                    raise ValueError("Browser approval changed during enrollment")
                put_setting(db,profile_key(project["id"],acceptance["provider"]),{"configuration":request["configuration"],
                    "acceptance":{k:v for k,v in acceptance.items() if k!="session_mode"},
                    "expires_at":time.time()+PROFILE_LIFETIME})
            enrollment_passed=True
        return "Browser Lab completed " + str(len(result["steps"])) + " steps"
    finally:
        if enrolled and not enrollment_passed and enrolled.resolve()==enrolled:
            shutil.rmtree(enrolled,ignore_errors=True)
        runner.env = old


def scenario(payload):
    from playwright.sync_api import sync_playwright
    target = origin(payload["origin"])
    allowed = {target} | {origin(x) for x in payload.get("allowed_origins",[])}
    oauth_test = payload.get("oauth_test") is True
    steps = validate_steps(payload["steps"], oauth_test=oauth_test)
    work = pathlib.Path(payload["output"])
    report = {"passed": False, "steps": []}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(viewport={"width":1280,"height":800}, accept_downloads=False, service_workers="block")
                redirects = []
                redirect_failure = []
                page = None
                def route_request(route):
                    # Never let Chromium automatically follow a redirect.
                    # Synthetic OAuth tests replay bounded main-frame GET redirects
                    # explicitly, through the same allowlisted route handler.
                    if url_origin(route.request.url) not in allowed:
                        route.abort()
                        return
                    try:
                        response = route.fetch(max_redirects=0, timeout=5000)
                        if 300 <= response.status < 400 and response.headers.get("location"):
                            if oauth_test and route.request.is_navigation_request() and page is not None and route.request.frame==page.main_frame:
                                try:
                                    destination=approved_redirect(route.request.url,response.headers["location"],response.status,route.request.method,allowed)
                                    if len(redirects)>=8:
                                        raise ValueError("Too many redirects")
                                    redirects.append(destination)
                                    # Preserve cookies already applied by route.fetch's context;
                                    # never emit redirect URLs or tokens to the evidence report.
                                    route.fulfill(status=200,content_type="text/html",body="<html><body>ADM test redirect</body></html>")
                                except ValueError:
                                    redirect_failure.append(True)
                                    route.fulfill(status=409,body="Synthetic OAuth redirect blocked")
                            else:
                                route.fulfill(status=409,body="Redirect requires explicit navigation")
                        else:
                            route.fulfill(response=response)
                    except Exception:
                        route.abort()
                context.route("**/*", route_request)
                context.route_web_socket("**/*", lambda websocket: websocket.close())
                page = context.new_page()
                context.on("page", lambda popup: popup.close() if popup != page else None)
                page.set_default_timeout(5000)
                page.set_default_navigation_timeout(10000)
                def follow_redirects():
                    hops=0
                    while redirects:
                        if redirect_failure or hops>=8 or len(redirects)!=1:
                            raise ValueError("OAuth redirect chain blocked or ambiguous")
                        next_url=redirects.pop(0)
                        response=page.goto(next_url,wait_until="domcontentloaded")
                        if response is None or response.status>=400:
                            raise ValueError("OAuth redirect navigation failed")
                        hops+=1
                    if redirect_failure:
                        raise ValueError("OAuth redirect blocked")
                    return hops
                for index, step in enumerate(steps, 1):
                    action = step["action"]
                    item = {"number": index, "action": action, "status": "running"}
                    report["steps"].append(item)
                    try:
                        if action in ("goto","goto_origin"):
                            destination = target if action == "goto" else origin(step["origin"])
                            if destination not in allowed:
                                raise ValueError("Unapproved test origin")
                            response = page.goto(destination + step["path"], wait_until="domcontentloaded")
                            if response is None or response.status >= 400:
                                raise ValueError("Navigation failed")
                        elif action == "click":
                            page.get_by_text(step["label"], exact=True).click()
                        elif action == "fill":
                            field = page.get_by_label(step["label"], exact=True)
                            if (field.get_attribute("type") or "").lower() in {"password","file","hidden"}:
                                raise ValueError("Sensitive or file input is not supported")
                            field.fill(step["text"])
                        elif action == "oauth_assert_authorization":
                            provider=origin(step["origin"])
                            if provider not in allowed or provider==target:
                                raise ValueError("Use the approved synthetic provider")
                            follow_redirects()
                            authorization_assertion(page.url,provider,step["path"],target)
                            item["authorization_code_pkce_state"] = True
                        elif action == "oauth_assert_return":
                            follow_redirects()
                            return_assertion(page.url,target,step["path"])
                            page.get_by_text(step["text"],exact=True).wait_for(state="visible")
                            item["clean_return_and_visible_marker"] = True
                        elif action == "assert_text":
                            page.get_by_text(step["text"], exact=True).wait_for(state="visible")
                        elif action == "hierarchy":
                            value = page.locator("body").aria_snapshot()
                            item["hierarchy"] = "[redacted]" if PRIVATE_TEXT.search(value) else value[:12000]
                        elif action == "screenshot":
                            path = work / ("browser-%02d.png" % index)
                            page.screenshot(path=str(path), full_page=False, timeout=5000)
                            if path.stat().st_size > MAX_SCREEN:
                                path.unlink()
                                raise ValueError("Screenshot exceeds evidence size limit")
                            item["screenshot"] = path.name
                        if oauth_test:
                            item["redirect_hops"] = follow_redirects()
                        if url_origin(page.url) not in allowed:
                            raise ValueError("Browser left the approved test origin")
                        item["status"] = "passed"
                    except Exception as exc:
                        item["status"] = "failed"
                        item["error"] = type(exc).__name__
                        raise
                report["passed"] = True
            finally:
                browser.close()
    except Exception as exc:
        report["error"] = type(exc).__name__
    finally:
        (work / "browser-report.json").write_text(json.dumps(report, ensure_ascii=False))
    return 0


def evidence(project, job, artifact=None):
    with database() as db:
        if not config(db, project).get("enabled"):
            raise ValueError("Browser Lab evidence sharing is disabled")
        row = db.execute("SELECT id,state,detail FROM jobs WHERE project=? AND id=? AND kind='browser_lab'", (project,job)).fetchone()
        if not row or row["state"] in ("queued","running","publishing"):
            raise ValueError("Choose a completed browser scenario")
        files = [dict(r) for r in db.execute("SELECT id,kind,path,sha256 FROM artifacts WHERE project=? AND job=? AND kind IN ('browser-screen','browser-report')", (project,job))]
    result = {"job": dict(row), "report": None, "screenshots": []}
    for f in files:
        path = pathlib.Path(f["path"])
        if not path.is_file() or path.resolve()!=path or not path.is_relative_to(ROOT/"artifacts"/str(job)) or path.stat().st_size>MAX_SCREEN or digest_file(path)!=f["sha256"]:
            continue
        if f["kind"] == "browser-screen":
            if f["id"] == artifact:
                return base64.b64encode(path.read_bytes()).decode()
            result["screenshots"].append({"id":f["id"],"name":path.name,"sha256":f["sha256"]})
        elif path.stat().st_size <= 262144:
            result["report"] = json.loads(path.read_text())
    if artifact is not None:
        raise ValueError("Verified screenshot unavailable")
    return result


if __name__ == "__main__":
    if sys.argv[1:] == ["--provider-acceptance"]:
        raise SystemExit(provider_acceptance(json.load(sys.stdin)))
    if sys.argv[1:] == ["--scenario"]:
        raise SystemExit(scenario(json.load(sys.stdin)))
    raise SystemExit(2)
