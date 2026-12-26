#!/usr/bin/env python3
"""Capture the refined settings screens from a built dist/ against the real worker CLI in isolated state.

Usage: scripts/capture-settings-ui.py OUTPUT_DIR [--dist DIR] [--chromium PATH] [--checks]
--checks also asserts unsaved-changes protection, the editor footer, sidebar collapse and that no page
scrolls horizontally at 1024x768 through 3440x1440 (screenshots for each size are written either way).
Browser evidence only: native Terminal, launchd, the tunnel, fullscreen and macOS prompts are not exercised here.
"""
import argparse
import contextlib
from functools import partial
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "worker" / "adm_worker.py"
BLANK = {"name": "", "repo": "", "branch": "", "directory": ".", "adapter": "custom", "source_type": "local_folder",
         "auto": False, "poll_seconds": 60, "timeout": 3600, "retries": 1, "cache_prepare": False,
         "commands": {"prepare": [], "unit": ["python3", "-V"], "integration": [], "ui": [], "build": []},
         "env": {}, "artifacts": [], "distribution": "local",
         "android": {"package": "", "sha1": "", "sha256": "", "keystore": "", "alias": "", "bundletool": "", "avd": "",
                     "serial": "", "maestro": "", "version_floor": 0},
         "ota": {"project": "", "channel": "", "environment": "", "profile": "", "rollout": 100, "auto": False}}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output")
    parser.add_argument("--dist", default=str(ROOT / "dist"))
    parser.add_argument("--chromium")
    parser.add_argument("--checks", action="store_true")
    args = parser.parse_args()
    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="adm-settings-ui-") as directory:
        fixture = Path(directory)
        env = {**os.environ, "ADM_DATA_DIR": str(fixture / "adm"), "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(fixture)}

        def adm(action, data=None):
            result = subprocess.run([sys.executable, str(WORKER), "call"], input=json.dumps({"action": action, "data": data or {}}),
                                    env=env, cwd=WORKER.parent, capture_output=True, text=True, check=True, timeout=60)
            return json.loads(result.stdout)

        for name in ("Mobile app", "Web console"):
            src = fixture / name.replace(" ", "-")
            src.mkdir()
            (src / "README.md").write_text(name)
            reply = adm("enroll_project", {"project": {**BLANK, "name": name, "repo": str(src)}, "confirmed": True})
            assert "ok" in reply, reply

        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                result = json.dumps(adm(body["action"], body["data"])).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(result)))
                self.end_headers()
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    self.wfile.write(result)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=args.dist))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(**({"executable_path": args.chromium} if args.chromium else {}))
                page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
                page.add_init_script("""window.__TAURI_INTERNALS__ = {invoke: async (command, payload) => {
                    if (command !== 'adm') throw new Error(command);
                    const result = await (await fetch('/__adm', {method: 'POST', body: JSON.stringify(payload)})).json();
                    if ('error' in result) throw new Error(result.error);
                    return result.ok;}};""")
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.get_by_role("button", name="Projects", exact=True).click()
                expect(page.get_by_role("heading", name="Mobile app")).to_be_visible()
                page.screenshot(path=str(out / "all-projects-header.png"))
                page.locator(".project-open").first.click()  # Edit is on the page of one project.
                page.get_by_role("button", name="Edit", exact=True).first.click()
                expect(page.locator("form.editor")).to_be_visible()
                page.screenshot(path=str(out / "project-editor.png"))
                page.get_by_role("button", name="Cancel", exact=True).click()
                page.get_by_role("button", name="Settings", exact=True).click()
                page.get_by_role("tab", name="AI access").click()
                expect(page.get_by_text("Owner host access").first).to_be_visible()
                page.get_by_label("MCP project scope").select_option(label="Mobile app")
                page.locator("label.toggle", has_text="Mobile app").locator("input").check()
                page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
                # The workspace pane scrolls, not the page, so grow the viewport to its content height.
                height = page.evaluate("document.querySelector('.workspace-main').scrollHeight")
                page.set_viewport_size({"width": 1280, "height": min(height + 40, 8000)})
                page.screenshot(path=str(out / "mcp-access.png"))
                page.close()
                responsive(browser, server.server_port, out, args.checks)
                if args.checks:
                    unsaved(browser, server.server_port, adm)
                browser.close()
        finally:
            server.shutdown()


SHIM = """window.__TAURI_INTERNALS__ = {invoke: async (command, payload) => {
    if (command !== 'adm') throw new Error(command);
    const result = await (await fetch('/__adm', {method: 'POST', body: JSON.stringify(payload)})).json();
    if ('error' in result) throw new Error(result.error);
    return result.ok;}};"""
SIZES = [(1024, 768), (1280, 800), (1440, 900), (1920, 1080), (2560, 1440), (3440, 1440)]


def open_app(browser, port, width=1280, height=800):
    page = browser.new_page(viewport={"width": width, "height": height})
    page.add_init_script(SHIM)
    page.goto(f"http://127.0.0.1:{port}")
    expect(page.locator(".sidebar")).to_be_visible()
    return page


def no_horizontal_scroll(page, label):
    widths = page.evaluate("""() => {const m = document.querySelector('.workspace-main');
        return [document.documentElement.scrollWidth, innerWidth, m.scrollWidth, m.clientWidth]}""")
    assert widths[0] <= widths[1] and widths[2] <= widths[3] + 1, (label, widths)


def responsive(browser, port, out, checks):
    page = open_app(browser, port)
    for width, height in SIZES:
        page.set_viewport_size({"width": width, "height": height})
        tag = f"{width}x{height}"
        for name in page.locator(".sidebar nav button").evaluate_all("nodes => nodes.map(n => n.getAttribute('aria-label'))"):
            page.get_by_role("button", name=name, exact=True).click()
            if checks:
                no_horizontal_scroll(page, (tag, name))
        page.get_by_role("button", name="Projects", exact=True).click()
        page.locator(".project-open").first.click()
        page.get_by_role("button", name="Edit", exact=True).first.click()
        footer = page.locator("form.editor > .editor-footer")
        expect(footer).to_be_visible()
        page.screenshot(path=str(out / f"editor-{tag}.png"))
        if checks:
            no_horizontal_scroll(page, (tag, "editor"))
            box = footer.bounding_box()
            assert box["y"] + box["height"] <= height, (tag, box)
            # Scrolling to the last section keeps Save visible and the fields above the footer.
            page.locator(".project-editor-fields").evaluate("node => node.scrollTo(0, node.scrollHeight)")
            expect(page.get_by_role("button", name="Save project")).to_be_in_viewport()
            last = page.locator(".project-editor-fields .editor-section").last.bounding_box()
            assert last["y"] + last["height"] <= box["y"] + 1, (tag, last, box)
        page.get_by_role("button", name="Cancel", exact=True).click()
        page.get_by_role("button", name="Settings", exact=True).click()
        page.get_by_role("tab", name="AI access").click()
        page.get_by_label("MCP project scope").select_option(label="Mobile app")
        page.locator("label.toggle", has_text="Mobile app").locator("input").check()
        page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
        page.screenshot(path=str(out / f"mcp-{tag}.png"))
        if checks:
            no_horizontal_scroll(page, (tag, "AI access"))
            columns = page.locator(".grant-grid").first.evaluate("n => getComputedStyle(n).gridTemplateColumns.split(' ').length")
            assert columns >= (2 if width < 1440 else 4), (tag, columns)
    if checks:
        page.set_viewport_size({"width": 1440, "height": 900})
        page.get_by_role("button", name="Collapse sidebar").click()
        assert page.locator(".sidebar").bounding_box()["width"] < 80
        page.screenshot(path=str(out / "sidebar-collapsed.png"))
        page.reload()
        expect(page.get_by_role("button", name="Expand sidebar")).to_be_visible()
        page.get_by_role("button", name="Expand sidebar").click()
        assert page.locator(".sidebar").bounding_box()["width"] > 200
    page.close()


def unsaved(browser, port, adm):
    page = open_app(browser, port)
    dialog = page.get_by_role("dialog", name="Unsaved changes")
    name = page.get_by_label("Project name")

    def edit():
        page.get_by_role("button", name="Projects", exact=True).click()
        page.locator(".project-open").first.click()
        page.get_by_role("button", name="Edit", exact=True).first.click()
        expect(name).to_be_visible()

    edit()  # unchanged: leaves without asking
    page.get_by_role("button", name="Dashboard", exact=True).click()
    expect(dialog).to_have_count(0)
    expect(page.locator("form.editor")).to_have_count(0)

    edit()
    name.fill("Mobile app draft")
    for width, height in SIZES[::2]:  # resizing keeps the draft
        page.set_viewport_size({"width": width, "height": height})
    expect(name).to_have_value("Mobile app draft")
    page.get_by_role("button", name="Dashboard", exact=True).click()
    expect(dialog).to_be_visible()
    dialog.get_by_role("button", name="Continue editing").click()
    expect(name).to_have_value("Mobile app draft")
    page.get_by_role("button", name="Cancel", exact=True).click()
    dialog.get_by_role("button", name="Discard changes").click()
    expect(page.locator("form.editor")).to_have_count(0)
    assert "Mobile app draft" not in [p["name"] for p in adm("overview")["ok"]["projects"]]

    edit()  # a failed save keeps the entered data and stays in the editor
    name.fill("Mobile app saved")
    env = page.get_by_label("Public environment variables (JSON)")
    env.fill("{broken")
    page.get_by_role("button", name="Builds", exact=True).click()
    dialog.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("form.editor [role=alert]")).to_be_visible()
    expect(name).to_have_value("Mobile app saved")
    expect(env).to_have_value("{broken")
    env.fill("{}")
    page.get_by_role("button", name="Builds", exact=True).click()
    dialog.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("heading", name="Builds")).to_be_visible()
    assert "Mobile app saved" in [p["name"] for p in adm("overview")["ok"]["projects"]]
    page.close()
    print("Layout and unsaved-changes checks passed at", ", ".join(f"{w}x{h}" for w, h in SIZES))


if __name__ == "__main__":
    main()
