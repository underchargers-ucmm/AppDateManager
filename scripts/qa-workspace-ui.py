#!/usr/bin/env python3
"""Drive the built desktop UI against the real worker CLI with synthetic projects in isolated state.

Usage: scripts/qa-workspace-ui.py OUTPUT_DIR [--root CHECKOUT] [--chromium PATH] [--checks]
--root captures another built checkout, for before/after comparison. --checks asserts the repository
replacement review, project editor, AI Workspace, approvals and layout. Chrome, ChatGPT, launchd, Keychain
and the signed desktop window are not exercised here.
"""
import argparse
import contextlib
from functools import partial
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zlib

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SIZES = [(680, 530), (820, 640),  # 680x530 is the desktop window's minimum
          (1024, 768), (1280, 800), (1440, 900), (1920, 1080), (2560, 1440)]
LONG = "Regional operations console with an unusually long project name for layout checks"
CHAT = "https://chatgpt.com/c/33333333-3333-4333-8333-333333333333"
SHIM = """window.__calls = []; window.__TAURI_INTERNALS__ = {invoke: async (command, payload) => {
    if (command === 'adm_update_check') return {current: 'fixture', configured: false, update: null};
    if (command !== 'adm') throw new Error(command);
    window.__calls.push(payload.action);
    const result = await (await fetch('/__adm', {method: 'POST', body: JSON.stringify(payload)})).json();
    if ('error' in result) throw new Error(result.error);
    return result.ok;}};"""


def portrait(width, height):
    row = b"\0" + b"\x30\x70\xb0" * width
    chunk = lambda name, data: struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(row * height, 9)) + chunk(b"IEND", b""))


class Fixture:
    def __init__(self, directory, root):
        self.dir, self.worker = Path(directory).resolve(), root / "worker" / "adm_worker.py"
        self.env = {**os.environ, "ADM_DATA_DIR": str(self.dir / "adm"), "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(self.dir)}
        self.repo = self.dir / "projects" / "mobile-app"
        # A stand-in for Xcode's simctl, so no real simulator is touched.
        sys.path[:0] = [str(root / "worker"), str(root / "worker/tests")]
        import test_devices as fake
        import test_touch as touch
        import test_web_browser as web
        self.simulators, tools = self.dir / "simulators.json", self.dir / "bin"
        tools.mkdir()
        self.simulators.write_text(json.dumps({"com.apple.CoreSimulator.SimRuntime.iOS-26-2": [
            {"udid": fake.ONE, "name": "iPhone 17", "state": "Shutdown", "apps": ["com.example.shop"]},
            {"udid": fake.TWO, "name": "iPhone Air", "state": "Booted", "lastBootedAt": "earlier"}]}))
        (tools / "simctl.py").write_text(fake.XCRUN)
        (tools / "xcrun").write_text(f"#!/bin/sh\nFAKE_SIMULATORS='{self.simulators}' FAKE_PNG=$(cat '{tools}/screen') exec '{sys.executable}' '{tools}/simctl.py' \"$@\"\n")
        (tools / "screen").write_text(portrait(390, 844).hex())
        (tools / "xcrun").chmod(0o755)
        (tools / "appium").write_text(touch.APPIUM.format(python=sys.executable, home=self.dir))
        (tools / "appium").chmod(0o755)
        (self.dir / "ios.json").write_text(json.dumps({"front": "com.example.shop", "secure": False, "focused": True}))
        (tools / "chrome").write_text(f"#!/bin/bash\nexec '{web.CHROME}' {'--no-sandbox' if os.getuid() == 0 else ''} \"$@\"\n")
        (tools / "chrome").chmod(0o755)
        self.env["ADM_CHROME"] = str(tools / "chrome")
        self.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.Site)
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.env["PATH"] = f"{tools}{os.pathsep}{os.environ['PATH']}"

    def adm(self, action, data=None):
        result = subprocess.run([sys.executable, str(self.worker), "call"], input=json.dumps({"action": action, "data": data or {}}),
                                env=self.env, cwd=self.worker.parent, capture_output=True, text=True, check=True, timeout=60)
        return json.loads(result.stdout)

    def ok(self, action, data=None):
        reply = self.adm(action, data)
        assert "ok" in reply, (action, reply)
        return reply["ok"]

    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
                                       cwd=self.repo, text=True).strip()

    def commit(self, text):
        (self.repo / "apps/mobile/app.json").write_text(json.dumps({"expo": {"name": text}}))
        self.git("add", "-A")
        self.git("commit", "-qm", text)
        return self.git("rev-parse", "HEAD")

    def job(self, project, kind, **fields):
        number = self.ok("queue", {"project": project, "kind": kind, **fields})
        for _ in range(200):
            state = self.ok("job_status", {"id": number})
            if state["state"] not in ("queued", "running"):
                return state
            time.sleep(.2)
        raise AssertionError("Fixture job did not finish")

    def start(self):
        # Owned here, so the queue never leaves a detached worker behind.
        self.process = subprocess.Popen([sys.executable, str(self.worker), "worker", "--wait-lock"], env=self.env, cwd=self.worker.parent,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while not self.ok("overview")["worker"]:
            time.sleep(.2)

    def build(self):
        self.start()
        (self.repo / "apps/mobile").mkdir(parents=True)
        self.git("init", "-qb", "main")
        first = self.commit("Accepted build")
        python = [sys.executable, "-c"]
        common = {"directory": ".", "auto": False, "artifacts": ["out.txt"], "retries": 0, "branch": "",
                  "commands": {"unit": [*python, "print('ok')"], "build": [*python, "open('out.txt','w').write('x')"]}}
        enroll = lambda **fields: self.ok("enroll_project", {"project": {**common, **fields}, "confirmed": True})["id"]
        self.mobile = enroll(name="Mobile app", adapter="expo", source_type="local_git", repo=str(self.repo), directory="apps/mobile",
                             platforms=["android", "ios"], branch="main")
        folder = self.dir / "projects" / "web-console"
        folder.mkdir()
        (folder / "index.html").write_text("<h1>Fixture</h1>")
        self.web = enroll(name="Web console", adapter="custom", source_type="local_folder", repo=str(folder), platforms=["web"])
        self.long = enroll(name=LONG, adapter="custom", source_type="remote_git", branch="main",
                           repo="https://github.com/example-organization/regional-operations-console-monorepo-with-a-long-name.git")
        head = self.ok("source_status", {"project": self.web})["head"]
        self.ok("source_approve", {"project": self.web, "sha": head, "confirmed": True})
        assert self.job(self.web, "build", sha=head)["state"] == "success"
        # The enrolled directory is swapped for an equivalent copy, then receives new commits.
        self.repo.rename(self.dir / "projects" / "old")
        shutil.copytree(self.dir / "projects" / "old", self.repo)
        self.git("branch", "batch-1", first)
        self.commit("Fix checkout keyboard overlap")
        self.first, self.newest = first, self.commit("Add booking receipt")
        assert self.job(self.mobile, "fetch")["state"] == "failed"
        config = {"enabled": True, "browser_enabled": True, "daily_limit": 12, "rules": "ADM builds only.", "revision": 0,
                  "confirmed": True, "chat_url": CHAT}
        self.ok("ai_bridge_configure", {"project": self.mobile, **config})
        for number, (kind, question, owner) in enumerate((
                ("qa_plan", "Which booking screens should the next emulator pass cover?", False),
                ("qa_build", "Approve one paid Expo build to test push notifications?", True)), 1):
            self.ok("ai_bridge_submit", {"project": self.mobile, "request_id": f"0000000{number}-1111-4111-8111-111111111111",
                    "kind": kind, "question": question, "evidence": "Synthetic fixture.", "requires_owner": owner})


def serve(fixture, dist):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            result = json.dumps(fixture.adm(body["action"], body["data"])).encode()
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                self.send_response(200)
                self.send_header("Content-Length", str(len(result)))
                self.end_headers()
                self.wfile.write(result)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(dist)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def nav(page, name):
    page.get_by_role("button", name=name, exact=True).first.click()


def shots(page, fixture, out):
    page.set_viewport_size({"width": 1280, "height": 800})
    nav(page, "Dashboard")
    page.wait_for_timeout(1200)
    page.screenshot(path=out / "dashboard.png")
    nav(page, "Projects")
    page.wait_for_timeout(1500)
    page.screenshot(path=out / "projects.png")
    page.get_by_label("Project filter").select_option(fixture.mobile)
    page.get_by_role("button", name="Edit", exact=True).first.click()
    page.wait_for_timeout(300)
    page.screenshot(path=out / "editor.png")
    page.get_by_role("button", name="Cancel", exact=True).click()
    page.get_by_label("Project filter").select_option(fixture.mobile)
    for name in ("Files", "Terminal", "Browser", "AI Workspace", "Builds", "Testing", "Accounts", "Settings"):
        nav(page, name)
        page.wait_for_timeout(1200)
        page.screenshot(path=out / (name.lower().replace(" ", "-") + ".png"))
    nav(page, "Projects")
    page.get_by_label("Project filter").select_option("")


def fits(page, label):
    page.wait_for_timeout(120)
    widths = page.evaluate("""() => {const m = document.querySelector('.workspace-main');
        const over = [...m.querySelectorAll('button, input, select, textarea, code, h2, h3, p, dd')].filter(e => {
            if (!e.getClientRects().length || e.closest('.table-scroll, .terminal, .xterm, pre')) return false;
            const panel = e.closest('.panel'); if (!panel) return false;
            return e.getBoundingClientRect().right > panel.getBoundingClientRect().right + 1;
        }).map(e => e.outerHTML.slice(0, 120));
        return {doc: document.documentElement.scrollWidth - innerWidth, main: m.scrollWidth - m.clientWidth, over};}""")
    assert widths["doc"] <= 0 and widths["main"] <= 1 and not widths["over"], (label, widths)


def confirm(page, choice="Confirm"):
    page.locator("dialog[open]").get_by_role("button", name=choice, exact=True).click()
    expect(page.locator("dialog[open]")).to_have_count(0)


def count(page, action):
    return page.evaluate("name => window.__calls.filter(x => x === name).length", action)


def replacement(page, fixture, out):
    config = lambda: {k: v for k, v in next(p for p in fixture.ok("overview")["projects"] if p["id"] == fixture.mobile).items()
                      if k not in ("remote_sha", "poll_error")}
    before = config()
    nav(page, "Dashboard")
    page.get_by_role("button", name="Review Source for Mobile app").click()  # The inbox leads straight to the blocked project.
    card = page.get_by_role("article", name="Mobile app")
    expect(card.get_by_role("alert")).to_contain_text("This Git repository needs your review")
    expect(card.get_by_role("alert")).to_have_count(1)
    expect(card.get_by_role("button", name="Build APK")).to_be_disabled()
    expect(card.get_by_role("button", name="Build APK")).to_have_attribute("title", re.compile("needs your review"))
    assert card.locator("button.primary:not(:disabled)").count() == 1
    page.screenshot(path=out / "replacement-blocked.png")
    review = page.get_by_role("region", name="Repository replacement review")

    def stage():
        card.get_by_role("button", name="Review repository replacement").focus()
        page.keyboard.press("Enter")
        expect(review).to_be_visible()

    stage()
    for text in (fixture.first[:8], fixture.newest[:8], "2 new commits", str(fixture.repo), "apps/mobile", "different Git folder"):
        expect(review).to_contain_text(text)
    page.set_viewport_size({"width": 1280, "height": 1050})
    page.screenshot(path=out / "replacement-review.png")
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        fits(page, ("replacement review", width))
    page.set_viewport_size({"width": 1280, "height": 800})
    # Cancel, reject and a stale approval all leave the accepted revision alone.
    review.get_by_role("button", name="Approve replacement").click()
    page.keyboard.press("Escape")
    assert count(page, "source_apply") == 0
    review.get_by_role("button", name="Reject").click()
    confirm(page)
    expect(card.get_by_text("Rejected. The accepted revision is unchanged.")).to_be_visible()
    expect(card.get_by_role("button", name="Review repository replacement")).to_be_visible()
    stage()
    fixture.newest = fixture.commit("Committed during the review")
    review.get_by_role("button", name="Approve replacement").click()
    confirm(page)
    expect(card.get_by_text("changed after this review")).to_be_visible()
    assert fixture.ok("source_status", {"project": fixture.mobile})["head"] == fixture.first
    review.get_by_role("button", name="Compare again").click()
    expect(review).to_contain_text("3 new commits")
    review.get_by_role("button", name="Approve replacement").click()
    page.locator("dialog[open]").wait_for()
    page.screenshot(path=out / "replacement-confirm.png")
    confirm(page)
    expect(card.locator(".project-facts")).to_contain_text("Up to date", timeout=15000)
    expect(card.get_by_role("alert")).to_have_count(0)
    status = fixture.ok("source_status", {"project": fixture.mobile})
    assert status["head"] == fixture.newest and not status["replaced"] and config() == before
    fetch = next(job for job in fixture.ok("overview")["jobs"] if job["project"] == fixture.mobile)
    assert (fetch["kind"], fetch["state"]) == ("fetch", "success"), fetch
    expect(card.get_by_role("heading", name="Approve this revision to run it")).to_be_visible()
    card.get_by_role("button", name="Approve execution").click()
    confirm(page)
    expect(card.get_by_role("button", name="Build APK")).to_be_enabled()
    card.get_by_text("Source details").click()
    expect(card.locator("details").first).to_contain_text("Approved replacements")
    page.screenshot(path=out / "replacement-done.png")
    card.get_by_text("Source details").click()


def editor(page, fixture, out):
    page.get_by_label("Project filter").select_option(fixture.mobile)
    page.get_by_role("article", name="Mobile app").get_by_role("button", name="Edit").click()
    tabs = page.get_by_role("navigation", name="Project settings sections")
    names = lambda: tabs.get_by_role("button").all_inner_texts()
    assert names() == ["General", "Pipeline", "Environment", "Android", "iOS"], names()
    page.get_by_label("Android", exact=True).uncheck()
    assert names() == ["General", "Pipeline", "Environment", "iOS"], names()
    expect(page.get_by_text("Unsaved changes")).to_be_visible()
    page.get_by_label("Android", exact=True).check()
    name = page.get_by_label("Project name")
    name.fill("Mobile app draft")
    for section in ("Android", "Pipeline", "iOS", "Environment"):
        tabs.get_by_role("button", name=section).click()
        expect(tabs.get_by_role("button", name=section)).to_have_attribute("aria-current", "true")
        expect(page.get_by_role("button", name="Save project")).to_be_in_viewport()
        expect(page.get_by_role("button", name="Cancel", exact=True)).to_be_in_viewport()
    expect(name).to_have_value("Mobile app draft")
    page.screenshot(path=out / "editor-environment.png")
    env = page.get_by_label("Public environment variables (JSON)")
    env.fill("{broken")
    page.get_by_role("button", name="Save project").click()
    expect(page.locator("form.editor [role=alert]")).to_contain_text("Public environment variables: enter valid JSON")
    expect(env).to_be_focused()
    page.screenshot(path=out / "editor-invalid.png")
    env.fill("{}")
    name.fill("")
    page.get_by_role("button", name="Save project").click()
    expect(page.locator("form.editor [role=alert]")).to_contain_text("Project name:")
    expect(name).to_be_focused()
    timeout = page.get_by_label("Job timeout (seconds)")  # Scrolling over a focused number must not change it.
    timeout.focus()
    value = timeout.input_value()
    timeout.hover()
    page.mouse.wheel(0, 240)
    expect(timeout).to_have_value(value)
    name.fill("Mobile app")
    saves = count(page, "save")
    page.get_by_role("button", name="Save project").dblclick()
    expect(page.locator("form.editor")).to_have_count(0)
    assert count(page, "save") == saves + 1
    project = next(p for p in fixture.ok("overview")["projects"] if p["id"] == fixture.mobile)
    assert project["android"]["version_floor"] == 0 and sorted(project["platforms"]) == ["android", "ios"], project["platforms"]


def supervisor(page, fixture, out):
    page.get_by_label("Project filter").select_option(fixture.mobile)
    nav(page, "AI Workspace")
    page.get_by_role("button", name="Test connection").click()
    result = page.get_by_role("status", name="Connection test")
    expect(result).to_contain_text("Routing is not ready")
    expect(result).to_contain_text("No message was sent")
    page.screenshot(path=out / "ai-connection-test.png")
    expect(page.get_by_text("Needs your decision").first).to_be_visible()
    page.get_by_label("Project filter").select_option(fixture.web)
    url = page.get_by_label("ChatGPT conversation URL")
    url.fill(CHAT)
    page.get_by_role("button", name="Save permissions").click()
    confirm(page)
    expect(page.get_by_role("alert")).to_contain_text("Another project uses this conversation")
    page.get_by_label("Allow sharing this conversation").check()
    page.get_by_role("button", name="Save permissions").click()
    expect(page.locator("dialog[open]")).to_contain_text("shared with another project")
    confirm(page)
    expect(page.get_by_text("Project permissions saved.")).to_be_visible()
    page.get_by_label("Project filter").select_option("")
    expect(page.get_by_text("Chat assigned · sending off · shared")).to_have_count(2)


def approvals(page, fixture, out):
    """An agent call held by a rule, decided and closed through the real worker."""
    fixture.ok("mcp_permissions_save", {"profile": "homebrew-arm", "revision": 0, "projects": {}, "scope": "*", "confirmed": True, "inherit": False,
               "project_ids": [p["id"] for p in fixture.ok("overview")["projects"]], "changes": {"@member": True, "run_tests": True}})
    code = """import json, sys, adm_policy as p
try: print(json.dumps({"ran": p.gate({"source": "mcp", "profile": "homebrew-arm"}, sys.argv[1], "run_tests", "run_tests", {"sha": "a" * 40, "note": "x" * 300}, "s1", "Claude") or True}))
except p.ApprovalRequired as e: print(json.dumps({"asked": e.request}))
except ValueError as e: print(json.dumps({"refused": str(e)}))"""
    agent = lambda: json.loads(subprocess.run([sys.executable, "-c", code, fixture.mobile], env=fixture.env, cwd=fixture.worker.parent,
                                              capture_output=True, text=True, check=True).stdout)
    assert agent() == {"ran": True}
    nav(page, "AI Workspace")
    page.get_by_role("tab", name="Approvals").click()
    rules = page.get_by_role("region", name="Permission rules")
    expect(rules).to_contain_text("Every granted operation runs without asking")
    expect(rules.get_by_role("button", name="Save rule")).to_be_disabled()
    rules.get_by_label("When an agent wants to").select_option("*")
    rules.get_by_label("Then").select_option("allow")
    expect(rules.get_by_role("button", name="Save rule")).to_be_disabled()
    rules.get_by_label("Then").select_option("ask")
    rules.get_by_label("When an agent wants to").select_option("run_tests")
    rules.get_by_role("button", name="Save rule").click()
    page.keyboard.press("Escape")
    assert count(page, "policy_save") == 0
    rules.get_by_role("button", name="Save rule").click()
    confirm(page)
    expect(rules.get_by_role("button", name="Remove rule: Ask me Run tests in all projects")).to_be_visible()
    assert "asked" in agent()
    nav(page, "Dashboard")
    page.get_by_role("button", name="Review Permission for Mobile app").click()
    request = page.get_by_role("article", name="Mobile app: Run tests")
    expect(request).to_contain_text("a" * 40)
    page.screenshot(path=out / "approval-request.png")
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        fits(page, ("approvals", width))
        if width in (680, 1440):
            page.screenshot(path=out / f"approvals-{width}.png", full_page=True)
    page.set_viewport_size({"width": 1280, "height": 800})
    request.get_by_role("button", name="Allow once").dblclick()
    expect(request).to_have_count(0)
    assert count(page, "policy_decide") == 1
    assert len(agent()["ran"]) == 32 and "asked" in agent()
    expect(request).to_be_visible(timeout=8000)
    request.get_by_role("button", name="Reject").click()
    expect(request).to_have_count(0)
    assert "rejected" in agent()["refused"]
    rules.get_by_role("button", name=re.compile("^Remove rule")).click()
    confirm(page)
    expect(rules).to_contain_text("No rules")
    telegram = page.get_by_role("region", name="Approve in Telegram")
    expect(telegram.get_by_role("button", name="Connect Telegram")).to_be_disabled()
    expect(page.get_by_role("region", name="Approve from your phone")).to_contain_text("Sign in under Settings")
    terminal = page.get_by_role("region", name="Agent terminal")
    terminal.get_by_label("Project").select_option(fixture.mobile)
    terminal.get_by_label("Agents can run commands without asking").check()
    expect(terminal.get_by_role("button", name="Save boundaries")).to_be_disabled()
    terminal.get_by_label("Folders they can change").fill(str(fixture.dir))
    terminal.get_by_role("button", name="Save boundaries").click()
    confirm(page)
    expect(terminal.get_by_role("alert")).to_contain_text("Choose a project folder")
    terminal.get_by_label("Folders they can change").fill(str(fixture.dir / "projects/web-console"))
    terminal.get_by_role("textbox", name=re.compile("^Commands")).fill("node npm")
    terminal.get_by_role("button", name="Save boundaries").click()
    page.keyboard.press("Escape")
    assert count(page, "scoped_terminal_save") == 1
    terminal.get_by_role("button", name="Save boundaries").click()
    confirm(page)
    expect(page.get_by_text("Terminal boundaries saved.").first).to_be_visible()  # The save runs after the dialog closes.
    expect(terminal.get_by_role("alert")).to_have_count(0)
    boundaries = fixture.ok("scoped_terminal_status", {"project": fixture.mobile})
    assert boundaries["enabled"] and boundaries["commands"] == ["node", "npm"] and boundaries["network"] == "off", boundaries
    terminal.scroll_into_view_if_needed()
    page.screenshot(path=out / "agent-terminal.png")
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        fits(page, ("agent terminal", width))
    page.set_viewport_size({"width": 1280, "height": 800})
    nav(page, "Settings")
    page.get_by_role("tab", name="This Mac").click()
    resources = page.get_by_role("region", name="Mac resources")
    expect(resources).to_contain_text("Free disk")
    resources.get_by_role("button", name="Measure storage").click()
    expect(resources).to_contain_text("Release and build artifacts", timeout=20000)
    page.screenshot(path=out / "resources.png")
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        fits(page, ("resources", width))
    page.set_viewport_size({"width": 1280, "height": 800})


def layout(page, fixture, out):
    pages = page.locator(".sidebar nav button").evaluate_all("nodes => nodes.map(n => n.getAttribute('aria-label'))")
    for project in ("", fixture.mobile):
        nav(page, "Dashboard")
        page.get_by_label("Project filter").select_option(project)
        for name in pages:
            nav(page, name)
            page.wait_for_timeout(400)
            for width, height in SIZES:
                page.set_viewport_size({"width": width, "height": height})
                fits(page, (name, bool(project), width))
                if not project and name in ("Projects", "Dashboard"):
                    page.screenshot(path=out / f"{name.lower()}-{width}.png")
    page.set_viewport_size({"width": 1280, "height": 800})
    nav(page, "Projects")
    page.get_by_label("Project filter").select_option("")
    page.get_by_role("button", name="Collapse sidebar").click()
    assert page.locator(".sidebar").bounding_box()["width"] < 80
    fits(page, "collapsed")
    page.screenshot(path=out / "sidebar-collapsed.png")
    page.get_by_role("button", name="Expand sidebar").click()
    # Every control reached by Tab shows a focus outline.
    page.locator(".sidebar nav button").first.focus()
    for _ in range(40):
        page.keyboard.press("Tab")
        shown = page.evaluate("() => {const e = document.activeElement, s = getComputedStyle(e); return e === document.body || s.outlineStyle !== 'none' || e.scrollHeight > e.clientHeight}")
        assert shown, page.evaluate("document.activeElement.outerHTML.slice(0, 200)")
    # Text and status chips meet WCAG AA against their own background.
    low = page.evaluate("""() => {
        const lum = c => {const v = c.map(x => (x /= 255) <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4); return .2126*v[0]+.7152*v[1]+.0722*v[2];};
        const rgb = s => (s.match(/[\\d.]+/g) ?? []).map(Number);
        const back = e => {for (; e; e = e.parentElement) {const c = rgb(getComputedStyle(e).backgroundColor); if (c.length === 3 || c[3] === 1) return c;} return [248,247,244];};
        return [...document.querySelectorAll('.workspace-main *, .sidebar *')].filter(e => e.getClientRects().length && !e.closest(':disabled')
            && [...e.childNodes].some(n => n.nodeType === 3 && n.data.trim())).flatMap(e => {
            const a = lum(rgb(getComputedStyle(e).color)), b = lum(back(e)), ratio = (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
            return ratio < 4.5 ? [e.textContent.slice(0,40) + ' ' + ratio.toFixed(2)] : [];});}""")
    assert not low, low
    # A failing local service is explained once and does not blank the page.
    page.evaluate("() => {const real = window.__TAURI_INTERNALS__.invoke; window.__TAURI_INTERNALS__.invoke = async (c, p) => {if (p?.action === 'attention') throw new Error('Synthetic outage'); return real(c, p);};}")
    nav(page, "Dashboard")
    expect(page.get_by_role("alert")).to_contain_text("The approval inbox could not load")
    expect(page.get_by_role("heading", name="Recent activity")).to_be_visible()


def browser(page, fixture, out):
    """ADM's page drives real Chrome through the worker and the live helper."""
    url = f"http://127.0.0.1:{fixture.site.server_port}"
    nav(page, "Projects")
    page.get_by_label("Project filter").select_option(fixture.mobile)
    nav(page, "Browser")
    page.get_by_label("Address").fill(url.removeprefix("http://"))
    page.get_by_role("button", name="Open browser").click()
    tab = lambda name: page.get_by_role("group", name="Browser tabs").get_by_role("button", name=name, exact=True)
    expect(tab("Shop")).to_be_visible(timeout=20000)
    screen = page.locator(".live-screen")
    page.wait_for_function("document.querySelector('.live-screen img').naturalWidth > 300", timeout=15000)
    page.wait_for_timeout(1500)  # The view adopts the panel's size.
    boxes = {e["name"]: e["box"] for e in fixture.ok("web_browser", {"profile": fixture.mobile, "operation": "inspect", "fields": {}})["elements"]}

    def point(name):
        size, shown = fixture.ok("web_browser", {"profile": fixture.mobile, "operation": "status", "fields": {}})["size"], screen.locator("img").bounding_box()
        x, y, width, height = boxes[name]
        return shown["x"] + (x + width / 2) * shown["width"] / size[0], shown["y"] + (y + height / 2) * shown["height"] / size[1]
    page.mouse.click(*point("Order"))
    expect(tab("Clicked")).to_be_visible(timeout=10000)
    page.mouse.click(*point("Name"))
    page.keyboard.type("Ana Cruz", delay=30)
    page.keyboard.press("Backspace")
    expect(tab("Name Ana Cru")).to_be_visible(timeout=10000)
    page.wait_for_timeout(600)
    page.screenshot(path=out / "browser.png")
    page.keyboard.press("Shift+Escape")  # The keyboard is never trapped in the page.
    assert not page.evaluate("document.activeElement.classList.contains('live-screen')")
    page.get_by_role("button", name="Network", exact=True).click()
    expect(page.get_by_role("cell", name="200").first).to_be_visible(timeout=10000)
    page.get_by_role("button", name="Network", exact=True).click()
    page.get_by_role("button", name="New tab").click()
    expect(tab("New tab")).to_be_visible(timeout=10000)
    page.get_by_role("button", name="Close New tab").click()
    expect(tab("Name Ana Cru")).to_be_visible(timeout=10000)
    page.get_by_role("button", name="Let agents browse").click()
    page.locator("dialog[open]").wait_for()
    page.screenshot(path=out / "browser-hand-over.png")
    confirm(page)
    expect(page.get_by_text(f"Agents can use {url}")).to_be_visible(timeout=10000)
    page.get_by_label("Address").fill(url + "/act")
    page.get_by_role("button", name="Go", exact=True).click()
    expect(tab("Act")).to_be_visible(timeout=10000)
    page.wait_for_timeout(500)
    boxes = {e["name"]: e["box"] for e in fixture.ok("web_browser", {"profile": fixture.mobile, "operation": "inspect", "fields": {}})["elements"]}
    page.mouse.click(*point("Continue"))
    waiting = page.get_by_role("alert", name="Changes waiting for you")
    expect(waiting).to_contain_text("DELETE", timeout=10000)
    page.screenshot(path=out / "browser-held.png")
    waiting.get_by_role("button", name="Block").click()
    expect(waiting).to_have_count(0, timeout=10000)
    page.get_by_role("button", name="Take control back").click()
    expect(page.get_by_text("Only you can use this browser.")).to_be_visible(timeout=10000)
    page.get_by_label("Address").fill(url)
    page.get_by_role("button", name="Go", exact=True).click()
    expect(tab("Shop")).to_be_visible(timeout=10000)
    page.get_by_text("QA scenarios").click()
    page.get_by_label("Scenario name").fill("Order something")
    page.get_by_role("button", name="Record a scenario").click()
    recording = page.get_by_role("group", name="Recording")
    expect(recording).to_be_visible(timeout=10000)
    page.wait_for_timeout(500)
    boxes = {e["name"]: e["box"] for e in fixture.ok("web_browser", {"profile": fixture.mobile, "operation": "inspect", "fields": {}})["elements"]}
    page.mouse.click(*point("Order"))
    expect(recording.get_by_text("Click Order")).to_be_visible(timeout=10000)
    recording.get_by_label("Text to check").fill("Not on this page")
    recording.get_by_role("button", name="Add check").click()
    expect(page.get_by_role("alert")).to_contain_text("could never pass")
    recording.get_by_label("Text to check").fill("Details")
    recording.get_by_role("button", name="Add check").click()
    expect(recording.get_by_text("Check: shows")).to_be_visible()
    page.screenshot(path=out / "scenario-recording.png", full_page=True)
    recording.get_by_role("button", name="Save scenario").click()
    page.get_by_role("button", name="Run Order something").click()
    expect(page.get_by_role("cell", name="Passed", exact=True)).to_be_visible(timeout=30000)
    page.get_by_role("button", name="Evidence of Order something").click()
    page.wait_for_function("document.querySelector('img.evidence')?.naturalWidth > 100")
    page.screenshot(path=out / "scenario-evidence.png", full_page=True)
    page.get_by_role("button", name="Evidence of Order something").click()
    page.get_by_role("button", name="Delete Order something").click()
    confirm(page)
    expect(page.get_by_role("button", name="Run Order something")).to_have_count(0)
    page.get_by_label("Address").fill("file:///etc/passwd")
    page.get_by_role("button", name="Go", exact=True).click()
    expect(page.get_by_role("alert")).to_contain_text("Enter a web address")
    for width, height in SIZES[:4]:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(900)
        fits(page, ("browser", width))
        if width == 680:
            page.screenshot(path=out / "browser-narrow.png")
    page.set_viewport_size({"width": 1280, "height": 800})
    page.get_by_role("button", name="Close browser").click()
    expect(page.get_by_role("button", name="Open browser")).to_be_visible(timeout=15000)


def team(page, fixture, out):
    """Tasks that AIs added through the real module, as the owner sees and frees them."""
    script = ("import adm_team as t; p=%r; i=t.operate(p,'claude-ai','add',{'title':'Fix login','files':['src/login.tsx'],'note':''})['tasks'][-1]['id'];"
              "t.operate(p,'claude-ai','take',{'task':i}); j=t.operate(p,'ChatGPT','add',{'title':'Check on a phone','files':[],'note':''})['tasks'][-1]['id']") % fixture.mobile
    subprocess.run([sys.executable, "-c", script], cwd=ROOT / "worker", env=fixture.env, check=True)
    nav(page, "Projects")
    page.get_by_label("Project filter").select_option(fixture.mobile)
    nav(page, "AI Workspace")
    table = page.get_by_role("table", name="Tasks")
    expect(table.get_by_role("row", name="Fix login")).to_contain_text("In progress, Claude")
    expect(table.get_by_role("row", name="Check on a phone")).to_contain_text("Whole project")
    page.get_by_label("Who leads this project").select_option("claude")
    expect(page.get_by_text("Claude hands out the tasks.")).to_be_visible()
    page.screenshot(path=out / "team.png", full_page=True)
    table.get_by_role("button", name="Free Fix login").click()
    confirm(page)
    expect(table.get_by_role("row", name="Fix login")).to_contain_text("Open")
    page.get_by_label("Who leads this project").select_option("")
    for width, height in SIZES[:4]:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(300)
        fits(page, ("team", width))
    page.set_viewport_size({"width": 1280, "height": 800})


def devices(page, fixture, out):
    nav(page, "Projects")
    page.get_by_label("Project filter").select_option(fixture.mobile)
    nav(page, "Testing")
    page.get_by_role("tab", name="Devices").click()
    panel = page.get_by_role("tabpanel", name="Devices")
    expect(panel.get_by_text("Running, started outside ADM")).to_be_visible()
    expect(panel.get_by_role("button", name="Let agents control")).to_have_count(0)  # Nothing assigned yet.
    for name in ("iPhone 17", "iPhone Air"):
        panel.get_by_role("button", name=f"Assign {name}").click()
        expect(panel.get_by_role("button", name=f"Remove {name}")).to_be_visible()
    calls = count(page, "devices_control")
    panel.get_by_role("button", name="Start", exact=True).dblclick()
    expect(panel.get_by_text("Running, started by ADM")).to_be_visible()
    assert count(page, "devices_control") == calls + 1
    expect(panel.get_by_role("button", name="Shut down")).to_have_count(1)  # Only the one ADM started.
    panel.get_by_role("button", name="Open app").last.click()
    expect(panel.get_by_role("alert")).to_contain_text("IOS_BUNDLE_IDENTIFIER")  # The error names what to fix.
    project = next(p for p in fixture.ok("overview")["projects"] if p["id"] == fixture.mobile)
    fixture.ok("save", {"project": {**project, "env": {"IOS_BUNDLE_IDENTIFIER": "com.example.shop"}}})
    panel.get_by_role("button", name="Show screen").first.click()
    image = panel.locator(".live-screen img")
    expect(image).to_be_visible(timeout=10000)
    page.wait_for_function("document.querySelector('.live-screen img').naturalWidth === 390", timeout=20000)
    expect(panel.get_by_role("group", name="iPhone 17 controls").get_by_role("button", name="Home")).to_be_enabled(timeout=20000)
    image.click(position={"x": 20, "y": 30})
    page.keyboard.type("Hi")
    page.wait_for_function("true")
    touched = fixture.dir / "appium.calls"
    for _ in range(100):
        if touched.exists() and "/value" in touched.read_text():
            break
        page.wait_for_timeout(100)
    rows = [json.loads(line) for line in touched.read_text().splitlines()]
    assert any(path.endswith("/actions") for _, path, _ in rows) and any(path.endswith("/value") and body["text"] == "Hi" for _, path, body in rows), rows
    page.screenshot(path=out / "device-screen.png", full_page=True)
    page.get_by_role("tab", name="Physical devices").click()
    page.get_by_role("tab", name="Devices").click()
    agents = lambda: fixture.ok("devices_status", {"project": fixture.mobile})["agents"]
    panel.get_by_role("button", name="Let agents control").click()
    page.locator("dialog[open]").wait_for()
    page.screenshot(path=out / "device-hand-over.png")
    page.keyboard.press("Escape")
    assert agents() is False
    panel.get_by_role("button", name="Let agents control").click()
    confirm(page)
    expect(panel.get_by_text("Agents can now control the assigned devices.")).to_be_visible()
    assert agents() is True
    panel.get_by_role("button", name="Take control back").click()
    expect(panel.get_by_text("You have control. Agents can no longer see or use the devices.")).to_be_visible()
    assert agents() is False
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        fits(page, ("devices", width))
        if width == 680:
            page.screenshot(path=out / "device-narrow.png", full_page=True)
    page.set_viewport_size({"width": 1280, "height": 800})
    panel.get_by_role("button", name="Hide screen").click()
    panel.get_by_role("button", name="Shut down").click()
    expect(panel.get_by_text("iPhone 17: shut down.")).to_be_visible()


def checks(page, fixture, out):
    for step in (replacement, editor, supervisor, approvals, browser, team, devices, layout):
        step(page, fixture, out)
        print("passed:", step.__name__)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--chromium")
    parser.add_argument("--checks", action="store_true")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    root = args.root.resolve()
    with tempfile.TemporaryDirectory(prefix="adm-ui-", ignore_cleanup_errors=True) as directory:
        fixture = Fixture(directory, root)
        fixture.build()
        server = serve(fixture, root / "dist")
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(**({"executable_path": args.chromium} if args.chromium else {}))
                page = browser.new_page(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")  # Contrast is not read halfway through a color change.
                page.add_init_script(SHIM)
                page.goto(f"http://127.0.0.1:{server.server_port}")
                expect(page.locator(".sidebar")).to_be_visible()
                shots(page, fixture, args.output)
                if args.checks:
                    checks(page, fixture, args.output)
                    for scale in (1.25, 1.5, 2):  # Display scaling changes both density and usable size.
                        scaled = browser.new_page(viewport={"width": int(1440 / scale), "height": int(900 / scale)}, device_scale_factor=scale)
                        scaled.add_init_script(SHIM)
                        scaled.goto(f"http://127.0.0.1:{server.server_port}")
                        for name in ("Projects", "AI Workspace", "Settings", "Dashboard"):
                            nav(scaled, name)
                            scaled.wait_for_timeout(500)
                            fits(scaled, (name, "scale", scale))
                        scaled.close()
                    print("passed: display scaling")
                browser.close()
        finally:
            server.shutdown()
            fixture.process.terminate()
            fixture.process.wait(timeout=15)


if __name__ == "__main__":
    main()
