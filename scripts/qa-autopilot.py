#!/usr/bin/env python3
"""Use Autopilot's screens the way the owner does: throwaway ADM, real worker, real Claude Code, a stand-in for the model.

Usage: scripts/qa-autopilot.py OUTPUT_DIR [--chromium PATH]
"""
import argparse
import importlib
import json
import os
import pathlib
import shutil
import signal
import sys
import tempfile
import time

from playwright.sync_api import expect, sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "worker/tests")]
ui = importlib.import_module("qa-workspace-ui")
from claude_api import Server, results, say, use


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=pathlib.Path)
    parser.add_argument("--chromium")
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="adm-autopilot-ui-", ignore_cleanup_errors=True) as folder, sync_playwright() as play:
        fixture = ui.Fixture(folder, ROOT)

        def model(messages, request):
            done = results(messages)
            said = json.dumps([message["content"] for message in messages if message["role"] == "user"])
            if "rehearsal" in said:
                return [use("job_progress", note="Rehearsed", tasks=[{"title": "Shell", "done": True}]), use("job_finish", report="Every step worked."), say("Done.")][min(len(done), 2)]
            if not done:
                return use("job_progress", note="Read the project", tasks=[{"title": "Read the project", "done": True}, {"title": "Test the login screen", "done": False}])
            if "interrupted" not in said:
                return [*say("Testing the login screen."), *use("host_run", project=fixture.mobile, command="sleep 200", timeout_seconds=300)]
            after = done[2 if len(done) > 2 and "sleep" not in done[1] else 1:]  # What came back since the interruption.
            steps = [use("job_state"), use("job_blocked", what="Payments were not tested.", needed="Add a test card."), use("job_finish", report="The login screen works."), say("Done.")]
            return steps[min(sum("adm" in text or "saved" in text or "goal" in text for text in after), 3)]
        api = Server(model)
        # exec keeps the process that ADM started, so ADM still recognizes it.
        program = fixture.dir / "bin/claude"
        program.write_text(f"#!/bin/sh\n[ \"$1\" = auth ] && echo '{{\"loggedIn\":true,\"authMethod\":\"claude.ai\",\"subscriptionType\":\"max\"}}' && exit 0\n"
                           f"ANTHROPIC_BASE_URL={api.address} CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-not-real exec '{shutil.which('claude')}' \"$@\"\n")
        program.chmod(0o755)
        fixture.build()
        server = ui.serve(fixture, ROOT / "dist")
        browser = play.chromium.launch(executable_path=options.chromium)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            problems = []
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.add_init_script(ui.SHIM)
            page.goto(f"http://127.0.0.1:{server.server_port}")
            ui.nav(page, "Autopilot")
            page.get_by_role("button", name="Finish the setup").click(timeout=20000)
            expect(page.get_by_text("Signed in with your Claude plan (max).")).to_be_visible(timeout=20000)
            page.get_by_role("button", name="Turn on: ADM may work on this Mac").click()
            expect(page.get_by_role("button", name="Turn on: ADM may work on this Mac")).to_have_count(0, timeout=15000)
            page.get_by_label("Backend of Mobile app").select_option("test")
            page.get_by_label("Test accounts of Mobile app").fill("Two test users on the emulator. Codes arrive in the test inbox.")
            page.get_by_role("button", name="Save accounts").click()
            expect(page.get_by_text("A test backend: jobs may create test data.")).to_be_visible(timeout=15000)
            expect(page.get_by_role("button", name="Save accounts")).to_have_count(0, timeout=15000)
            page.get_by_label("Websites for jobs of Mobile app").fill("example.com")
            page.get_by_role("button", name="Save websites").click()
            expect(page.get_by_text("https://example.com", exact=True).first).to_be_visible(timeout=15000)
            old = [fixture.dir / f"adm/database-backups/jobs-{number}.sqlite" for number in (1, 2, 3)]
            old[0].parent.mkdir(exist_ok=True)
            for path in old:
                path.write_text("x" * 5000)
                time.sleep(.02)
            page.get_by_role("button", name="Find what can go").click()
            expect(page.get_by_text("Older ADM database backup").first).to_be_visible(timeout=20000)
            assert all(path.exists() for path in old), "looking deletes nothing"
            page.screenshot(path=options.out / "1b-space.png", full_page=True)
            page.get_by_role("button", name="Delete 2 items").click()
            ui.confirm(page)
            expect(page.get_by_text("Nothing to remove.")).to_be_visible(timeout=20000)
            assert [path.exists() for path in old] == [False, False, True], "only the newest stays"
            page.screenshot(path=options.out / "1-setup.png", full_page=True)
            page.get_by_role("tab", name="Jobs").click()
            page.get_by_label("What should be done?").fill("Test all of the mobile app")
            page.get_by_label("Project of the job").select_option(fixture.mobile)
            page.screenshot(path=options.out / "2-goal.png")
            page.get_by_role("button", name="Start job").click()
            page.screenshot(path=options.out / "3-confirm.png")
            ui.confirm(page)
            expect(page.get_by_text("Testing the login screen.")).to_be_visible(timeout=60000)
            page.screenshot(path=options.out / "4-running.png", full_page=True)
            job = fixture.ok("autopilot_status")["jobs"][0]
            pid = json.loads((fixture.dir / "adm/host-jobs" / (job["process"] + ".json")).read_text())["pid"]
            os.killpg(pid, signal.SIGKILL)
            expect(page.get_by_text("Finished", exact=True)).to_be_visible(timeout=90000)
            expect(page.get_by_label("Report", exact=True)).to_contain_text("The login screen works.")
            job = fixture.ok("autopilot_status")["jobs"][0]
            assert job["launches"] == 2 and len(job["resumed"]) == 1, job
            assert "TEST backend" in json.dumps(api.requests[0]["messages"]) and "test inbox" in json.dumps(api.requests[0]["messages"]), "the job knows the owner's answers"
            page.get_by_text("Details", exact=True).click()
            page.screenshot(path=options.out / "5-finished.png", full_page=True)
            page.get_by_role("tab", name="Setup").click()
            page.get_by_role("button", name="Run the rehearsal").click()
            ui.confirm(page)
            expect(page.get_by_text("Last rehearsal: passed.")).to_be_visible(timeout=90000)
            page.screenshot(path=options.out / "6-rehearsal.png", full_page=True)
            page.set_viewport_size({"width": 700, "height": 900})
            page.get_by_role("tab", name="Jobs").click()
            page.screenshot(path=options.out / "7-narrow.png", full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "nothing is wider than the window"
            assert not problems, problems
        finally:
            browser.close()
            server.shutdown()
            fixture.process.terminate()
            api.close()
    print("Autopilot screens: passed")


if __name__ == "__main__":
    main()
