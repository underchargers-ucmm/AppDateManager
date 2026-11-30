"""Dedicated, locally authorized browser scenarios. No personal browser or arbitrary JS."""
import base64
import json
import os
import pathlib
import re
import sys
import urllib.parse

from adm_store import ROOT, database, project_row, setting, put_setting, digest_file
from adm_files import PRIVATE_TEXT

VERSION = "1.65.2"
ACTIONS = {"goto": {"path"}, "goto_origin": {"origin","path"}, "click": {"label"}, "fill": {"label", "text"},
           "assert_text": {"text"}, "screenshot": set(), "hierarchy": set()}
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


def validate_steps(steps):
    if not isinstance(steps, list) or not 1 <= len(steps) <= 30:
        raise ValueError("Provide 1–30 Browser Lab steps")
    if not isinstance(steps[0], dict) or steps[0].get("action") != "goto":
        raise ValueError("Start each isolated browser run with goto")
    screens = 0
    for step in steps:
        if not isinstance(step, dict) or not isinstance(step.get("action"), str) or step["action"] not in ACTIONS:
            raise ValueError("Unsupported Browser Lab action")
        action = step["action"]
        if set(step) != {"action"} | ACTIONS[action]:
            raise ValueError("Unexpected or missing Browser Lab fields")
        for field in ACTIONS[action]:
            text = step[field]
            if not isinstance(text, str) or not text or len(text) > 500 or PRIVATE_TEXT.search(text) or any(ord(c) < 32 for c in text):
                raise ValueError("Use bounded, synthetic browser test inputs")
        if action in ("goto","goto_origin"):
            if action == "goto_origin":
                origin(step["origin"])
            p = step["path"]
            if not p.startswith("/") or p.startswith("//") or "\\" in p or urllib.parse.urlsplit(p).netloc:
                raise ValueError("Navigation must use a relative path on the approved test origin")
        if action == "screenshot":
            screens += 1
    if screens > 8:
        raise ValueError("Capture at most eight screenshots per run")
    return steps


def config(db, project):
    current = project_row(db, project)
    result = setting(db, "browser_lab:" + project, {})
    if result.get("repo") != current["repo"]:
        return {}
    return result


def configure(project, value, enabled, approved, extra_origins=None):
    if approved is not True or type(enabled) is not bool:
        raise ValueError("Approve the dedicated test origin locally")
    target = origin(value) if enabled else None
    if extra_origins is not None and (not isinstance(extra_origins,list) or len(extra_origins)>12):
        raise ValueError("Approve at most 12 additional trusted test origins")
    allowed = sorted({origin(x) for x in (extra_origins or [])} | {target}) if enabled else []
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = project_row(db, project)
        put_setting(db, "browser_lab:" + project, {"repo": current["repo"], "origin": target, "enabled": enabled, "allowed_origins": allowed})
    return status(project)


def venv_python():
    return ROOT / "browser-venv" / "bin" / "python"


def status(project):
    with database() as db:
        cfg = config(db, project)
        jobs = [dict(r) for r in db.execute("SELECT id,state,kind,detail FROM jobs WHERE project=? AND kind IN ('browser_lab','browser_install') ORDER BY id DESC LIMIT 10", (project,))]
    return {"enabled": bool(cfg.get("enabled")), "origin": cfg.get("origin"), "allowed_origins":cfg.get("allowed_origins",[cfg["origin"]] if cfg.get("origin") else []),
            "runtime_present": venv_python().is_file(), "runs": jobs}


def prepare(db, project, data):
    if data.get("approved") is not True:
        raise ValueError("Approve this browser operation")
    cfg = config(db, project["id"])
    if not cfg.get("enabled"):
        raise ValueError("Configure and authorize a test origin locally")
    result = {"configuration": cfg}
    if data["kind"] == "browser_lab":
        result["steps"] = validate_steps(data.get("steps"))
    return result


def isolated_env():
    home = ROOT / "browser-home"
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    return {"HOME": str(home), "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "TMPDIR": str(home), "PYTHONNOUSERSITE": "1", "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1", "PLAYWRIGHT_BROWSERS_PATH": str(ROOT / "browser-binaries"),
            "PIP_CONFIG_FILE": os.devnull, "PIP_DISABLE_PIP_VERSION_CHECK": "1"}


def run(runner, project, job, request, work, record):
    with database() as db:
        if config(db, project["id"]) != request["configuration"]:
            raise ValueError("Browser origin approval changed; submit a new scenario")
    old = runner.env
    runner.env = isolated_env()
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
        validate_steps(request["steps"])
        payload = {"origin": request["configuration"]["origin"], "allowed_origins":request["configuration"].get("allowed_origins",[]), "steps": request["steps"], "output": str(work)}
        try:
            runner.run(work, [str(venv_python()), str(pathlib.Path(__file__).resolve()), "--scenario"], "Run isolated browser scenario",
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
        if not result.get("passed"):
            raise ValueError("Browser scenario failed; inspect its recorded report")
        return "Browser Lab completed " + str(len(result["steps"])) + " steps"
    finally:
        runner.env = old


def scenario(payload):
    from playwright.sync_api import sync_playwright
    target = origin(payload["origin"])
    allowed = {target} | {origin(x) for x in payload.get("allowed_origins",[])}
    steps = validate_steps(payload["steps"])
    work = pathlib.Path(payload["output"])
    report = {"passed": False, "steps": []}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(viewport={"width":1280,"height":800}, accept_downloads=False, service_workers="block")
                def route_request(route):
                    # Allow only locally approved test origins; browser redirects
                    # are intercepted again before their destination is requested.
                    if url_origin(route.request.url) not in allowed:
                        route.abort()
                        return
                    try:
                        response = route.fetch(max_redirects=0, timeout=5000)
                        if 300 <= response.status < 400 and response.headers.get("location"):
                            destination = urllib.parse.urljoin(route.request.url,response.headers["location"])
                            if url_origin(destination) not in allowed:
                                route.fulfill(status=409,body="Unapproved redirect blocked")
                                return
                            # Do not use route.fulfill with redirect responses: Playwright
                            # may skip the route handler on the redirected request.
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
    if sys.argv[1:] != ["--scenario"]:
        raise SystemExit(2)
    raise SystemExit(scenario(json.load(sys.stdin)))
