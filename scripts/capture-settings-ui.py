#!/usr/bin/env python3
"""Capture the refined settings screens from a built dist/ against the real worker CLI in isolated state.

Usage: scripts/capture-settings-ui.py OUTPUT_DIR [--dist DIR] [--chromium PATH]
Browser evidence only: native Terminal, launchd, the tunnel and macOS prompts are not exercised here.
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
                page.get_by_role("button", name="Edit", exact=True).first.click()
                expect(page.locator("form.editor")).to_be_visible()
                page.screenshot(path=str(out / "project-editor.png"))
                page.get_by_role("button", name="Cancel", exact=True).click()
                page.get_by_role("button", name="Settings", exact=True).click()
                page.get_by_role("tab", name="MCP access").click()
                expect(page.get_by_text("Owner host access").first).to_be_visible()
                page.locator("label.toggle", has_text="Mobile app").locator("input").check()
                page.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
                # The workspace pane scrolls, not the page, so grow the viewport to its content height.
                height = page.evaluate("document.querySelector('.workspace-main').scrollHeight")
                page.set_viewport_size({"width": 1280, "height": min(height + 40, 8000)})
                page.screenshot(path=str(out / "mcp-access.png"))
                browser.close()
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
