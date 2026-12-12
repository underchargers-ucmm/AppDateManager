#!/usr/bin/env python3
"""Run the built Projects UI against the real CLI in isolated state using Playwright."""
import argparse
import base64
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
import time

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "worker" / "adm_worker.py"
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAAAAgABSK+kcQAAAABJRU5ErkJggg=="


def validate(chromium):
    with tempfile.TemporaryDirectory(prefix="adm-enrollment-ui-") as directory:
        fixture = Path(directory).resolve()
        src = fixture / "sample-source"
        src.mkdir()
        (src / "pyproject.toml").write_text('[project]\nname = "browser-fixture"\nversion = "1.0.0"\n')
        env = {**os.environ, "ADM_DATA_DIR": str(fixture / "adm"), "PYTHONDONTWRITEBYTECODE": "1"}
        release = threading.Event()
        calls = []
        bridge_polls = []

        def adm(action, data=None):
            args = [sys.executable, str(WORKER), "call"]
            if action == "ui_control_capture":
                # ScreenCaptureKit is native. Keep mailbox, permission, and checksum checks real.
                script = ("import adm_screen, adm_worker; "
                          f"adm_screen.capture = lambda _pid: {base64.b64decode(PNG)!r}; "
                          "adm_worker.main()")
                args = [sys.executable, "-c", script, "call"]
            result = subprocess.run(args, input=json.dumps({"action": action, "data": data or {}}), env=env,
                                    cwd=WORKER.parent, capture_output=True, text=True, check=True, timeout=20)
            return json.loads(result.stdout)

        class Handler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                if self.path != "/__adm":
                    self.send_error(404)
                    return
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                action, data = body["action"], body["data"]
                if action == "enroll_project":
                    calls.append(data["project"]["repo"])
                    if data["project"]["repo"] == str(src):
                        release.wait(timeout=15)
                response = adm(action, data)
                if action == "ui_control_poll":
                    bridge_polls.append({"page": data["page"], "ready": data["ready"],
                                         "interactive": data.get("interactive"), "response": response})
                result = json.dumps(response).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(result)))
                self.end_headers()
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    self.wfile.write(result)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=ROOT / "dist"))
        serving = threading.Thread(target=server.serve_forever, daemon=True)
        serving.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=chromium)
                page = browser.new_page(viewport={"width": 1280, "height": 940})
                page.add_init_script("""
                    window.projectCaptureMasks = [];
                    window.__TAURI_INTERNALS__ = {invoke: async (command, payload) => {
                        if (command !== 'adm') throw new Error(command);
                        if (payload.action === 'ui_control_capture') {
                            const visible = selector => getComputedStyle(document.querySelector(selector)).visibility;
                            window.projectCaptureMasks.push([visible('[data-adm-target="project-name"]'),
                              visible('[data-adm-target="project-source-location"]'), visible('[data-adm-target="source-type"]')]);
                        }
                        const response = await fetch('/__adm', {method: 'POST', body: JSON.stringify(payload)});
                        const result = await response.json();
                        if ('error' in result) throw new Error(result.error);
                        return result.ok;
                    }};
                """)
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.get_by_role("button", name="Enroll project", exact=True).click()
                page.get_by_label("Project name").fill("Browser fixture")
                source_type = page.get_by_label("Source type")
                for kind, label in (("remote_git", "GitHub HTTPS URL"), ("local_git", "Local Git repository path"),
                                    ("git_bundle", "Git bundle path"), ("zip_archive", "ZIP archive path"),
                                    ("local_folder", "Local source folder path")):
                    source_type.select_option(kind)
                    expect(page.get_by_label(label)).to_be_visible()
                    expect(page.get_by_label("Tracked branch", exact=True)).to_have_count(0 if kind in ("zip_archive", "local_folder") else 1)
                    expect(page.get_by_label("Expected SHA-256 (optional)")).to_have_count(1 if kind in ("git_bundle", "zip_archive") else 0)
                path = page.get_by_label("Local source folder path")
                invalid = str(fixture / "missing")
                path.fill(invalid)
                submit = page.get_by_role("button", name="Enroll project", exact=True)
                submit.click()
                page.keyboard.press("Escape")
                expect(page.get_by_text("Action cancelled", exact=False)).to_be_visible()
                assert calls == []
                submit.click()
                page.get_by_role("button", name="Confirm", exact=True).click()
                expect(page.get_by_role("alert").filter(has_text="does not exist")).to_be_visible()
                expect(path).to_have_value(invalid)
                expect(page.get_by_label("Project name")).to_have_value("Browser fixture")
                path.fill(str(src))
                submit.click()
                page.get_by_role("button", name="Confirm", exact=True).click()
                expect(page.get_by_role("button", name="Enrolling…")).to_be_disabled()
                expect(page.get_by_text("Verifying source and enrolling project…")).to_be_visible()
                page.locator("form.editor").evaluate("form => form.dispatchEvent(new Event('submit', {bubbles:true, cancelable:true}))")
                release.set()
                expect(page.get_by_text("Project enrolled.", exact=True)).to_be_visible()
                expect(page.get_by_role("heading", name="Browser fixture")).to_be_visible()
                assert calls == [invalid, str(src)], calls
                project = adm("overview")["ok"]["projects"][0]["id"]
                page.reload()
                page.get_by_role("button", name="Projects", exact=True).click()
                expect(page.get_by_role("heading", name="Browser fixture")).to_be_visible()
                page.get_by_label("Project filter").select_option(project)
                remote = page.get_by_label("Allow remote UI control for selected project")
                remote.click()
                expect(remote).to_be_checked()

                def wait(check):
                    deadline = time.monotonic() + 16
                    while time.monotonic() < deadline:
                        if result := check():
                            return result
                        page.wait_for_timeout(200)
                    receipt = adm("ui_control_status", {"project": project})
                    raise AssertionError(f"Desktop mailbox timed out. {receipt!r}. Recent polls {bridge_polls[-4:]!r}. "
                                         f"Visibility {page.evaluate('document.visibilityState')}")

                def bridge(operation, **fields):
                    ticket = adm("ui_control_submit", {"project": project, "operation": operation, **fields})["ok"]["id"]
                    return wait(lambda: next((item for item in [adm("ui_control_status", {"project": project})["ok"]["command"]]
                        if item and item["id"] == ticket and item["state"] in ("applied", "rejected")), None))

                wait(lambda: adm("ui_control_status", {"project": project})["ok"]["connected"])
                expect(page.get_by_role("button", name="Enroll project", exact=True)).to_be_enabled()
                opened = bridge("click", interaction={"target": "project-enroll"})
                assert opened["state"] == "applied", opened
                page.get_by_label("Project name").fill("private fixture value")
                page.get_by_label("Source type").select_option("local_git")
                page.get_by_label("Local Git repository path").fill(str(src))
                hierarchy = bridge("hierarchy")
                assert hierarchy["result"]["projectState"] == "enrollment"
                assert hierarchy["result"]["sourceType"] == "local_git"
                assert any(control["target"] == "project-submit" and control["localOnly"]
                           for control in hierarchy["result"]["controls"])
                assert "private fixture value" not in json.dumps(hierarchy)
                assert "error" in adm("ui_control_submit", {"project": project, "operation": "click",
                                                            "interaction": {"target": "project-submit"}})
                captured = bridge("screenshot")
                assert captured["state"] == "applied", captured
                assert page.evaluate("window.projectCaptureMasks") == [["hidden", "hidden", "visible"]]
                browser.close()
        finally:
            release.set()
            server.shutdown()
            server.server_close()
    print("Projects browser acceptance passed: source fields, local review, cancel, errors, single submission, persistence, and masked bridge evidence.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", help="Use an existing Chromium executable.")
    validate(parser.parse_args().chromium)
