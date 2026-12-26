#!/usr/bin/env python3
"""Use the Tasks screens the way the owner does: throwaway ADM and real worker. First a task of the Claude chat, over a real connection. Then the optional
Autopilot with the real Claude Code and a stand-in for the model.

Usage: scripts/qa-autopilot.py OUTPUT_DIR [--chromium PATH]
"""
import argparse
import asyncio
import importlib
import json
import re
import os
import pathlib
import shutil
import signal
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

from playwright.sync_api import expect, sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "worker/tests")]
ui = importlib.import_module("qa-workspace-ui")
from claude_api import Server, results, say, use


def chat(fixture, *calls):
    """What the owner's Claude chat does. Only the answer to "who is it" is a stand-in: this computer has no Claude app."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    server, wrapper = ROOT / "worker/mcp_server.py", fixture.dir / "chat.py"
    wrapper.write_text(f"import runpy, sys\nsys.path.insert(0, {str(server.parent)!r})\nimport adm_caller\nadm_caller.identify = lambda pid=None: 'claude'\n"
                       f"sys.argv[0] = {str(server)!r}\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")

    async def ask():
        params = StdioServerParameters(command=sys.executable, args=[str(wrapper), "--permission-profile", "work"], env=fixture.env)
        async with stdio_client(params) as (receive, send), ClientSession(receive, send) as session:
            await session.initialize()
            said, code = [], None
            for name, arguments in calls:
                said.append((await session.call_tool(name, {**arguments, **({"chat": code + " Tests the screen"} if code else {})})).content[0].text)
                code = code or (re.search(r"\b\d+-[0-9a-f]{6}\b", said[-1]) or [None])[0]
            return said
    with ThreadPoolExecutor(1) as other:  # Playwright already has an event loop in this thread.
        return other.submit(lambda: asyncio.run(asyncio.wait_for(ask(), 60))).result()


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
        import adm_permissions as permissions
        import adm_store as store
        from unittest.mock import patch
        with patch.object(store, "ROOT", fixture.dir / "adm"), store.database() as db:
            store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {fixture.mobile: []}})
        server = ui.serve(fixture, ROOT / "dist")
        browser = play.chromium.launch(executable_path=options.chromium)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            problems = []
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.add_init_script(ui.SHIM)
            page.goto(f"http://127.0.0.1:{server.server_port}")
            ui.nav(page, "Tasks")
            page.get_by_role("button", name="Finish the setup").click(timeout=20000)
            expect(page.get_by_text("ADM may work on this Mac")).to_be_visible(timeout=20000)
            expect(page.get_by_text("Off. ADM works fully without it, from your Claude chats.")).to_be_visible()
            expect(page.get_by_text("Claude Code", exact=True)).to_have_count(0)
            page.get_by_role("button", name="Turn on: ADM may work on this Mac").click()
            expect(page.get_by_role("button", name="Turn on: ADM may work on this Mac")).to_have_count(0, timeout=15000)
            page.get_by_label("Backend of Mobile app").select_option("test")
            page.get_by_label("Test accounts of Mobile app").fill("Two test users on the emulator. Codes arrive in the test inbox.")
            page.get_by_role("button", name="Save accounts").click()
            expect(page.get_by_text("A test backend: tasks may create test data.")).to_be_visible(timeout=15000)
            expect(page.get_by_role("button", name="Save accounts")).to_have_count(0, timeout=15000)
            page.get_by_label("Websites for tasks of Mobile app").fill("example.com")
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
            always = page.get_by_label("Always allow", exact=True)
            always.get_by_role("button", name="Turn on for all projects").click()
            ui.confirm(page)
            expect(always.get_by_role("switch", name="Always allow for Mobile app")).to_be_checked(timeout=20000)
            page.screenshot(path=options.out / "1b-always.png", full_page=True)
            for switch in always.get_by_role("switch").all():
                switch.click()
                ui.confirm(page)
                expect(switch).not_to_be_checked(timeout=20000)
            page.get_by_role("tab", name="Tasks").click()
            page.get_by_label("What should be done?").fill("Test the profile screen")
            page.get_by_label("Project of the task").select_option(fixture.mobile)
            page.get_by_label("Time for the task").select_option("60")
            page.get_by_role("button", name="Start task").click()
            page.screenshot(path=options.out / "2-chat-confirm.png")
            ui.confirm(page)
            expect(page.get_by_text('Now type "continue" in any Claude chat, and name the project.')).to_be_visible(timeout=20000)
            said = chat(fixture, ("job_state", {}), ("host_run", {"project": fixture.mobile, "command": "echo works-$((6*7))", "mode": "background"}),
                        ("job_progress", {"note": "Opened the app", "tasks": [{"title": "Open the app", "done": True}, {"title": "Check the photo", "done": False}]}), ("get_setup", {}))
            assert "Test the profile screen" in said[0] and "works-42" in said[1] and "TEST backend" in said[0] and '"ready": false' in said[3], said
            expect(page.get_by_text("Check the photo")).to_be_visible(timeout=20000)
            chat(fixture, ("control_device", {"project": fixture.mobile, "device": "avd:Pixel", "operation": "click"}), ("control_device", {"project": fixture.mobile, "device": "avd:Pixel", "operation": "click"}))
            used = page.get_by_label("In use now")
            expect(used.get_by_text("The device Pixel")).to_be_visible(timeout=20000)
            page.screenshot(path=options.out / "3b-in-use.png", full_page=True)
            used.get_by_role("button", name=re.compile("Stop Chat")).click()
            ui.confirm(page)
            expect(used.get_by_text("Stopped by you. ADM refuses its calls.")).to_be_visible(timeout=20000)
            expect(used.get_by_text("The device Pixel")).to_have_count(0)
            used.get_by_role("button", name="Allow again").click()
            expect(used.get_by_role("button", name="Allow again")).to_have_count(0, timeout=20000)
            page.screenshot(path=options.out / "3-chat-running.png", full_page=True)
            import sqlite3
            base = sqlite3.connect(fixture.dir / "adm/jobs.sqlite", timeout=20)  # The hour passes.
            every = json.loads(base.execute("SELECT value FROM settings WHERE key='autopilot'").fetchone()[0])
            next(iter(every.values()))["until"] = 1
            with base:
                base.execute("UPDATE settings SET value=? WHERE key='autopilot'", (json.dumps(every),))
            base.close()
            page.get_by_role("button", name="Continue").click(timeout=30000)
            expect(page.get_by_role("button", name="Continue")).to_have_count(0, timeout=20000)
            said = chat(fixture, ("job_state", {}), ("job_finish", {"report": "The profile screen works."}), ("job_state", {}))
            assert "Opened the app" in said[0] and "No task is open" in said[2], said
            expect(page.get_by_text("The profile screen works.")).to_be_visible(timeout=20000)
            page.screenshot(path=options.out / "4-chat-finished.png", full_page=True)
            page.get_by_role("button", name="Remove").click()
            ui.confirm(page)
            # The optional part, only after the owner turns it on.
            page.get_by_role("tab", name="Setup").click()
            page.get_by_label("Optional: Claude Code").get_by_role("button", name="Turn on").click()
            ui.confirm(page)
            expect(page.get_by_text("Signed in with your Claude plan (max).")).to_be_visible(timeout=20000)
            page.get_by_role("tab", name="Tasks").click()
            page.get_by_text("Use Claude Code instead of my chats").click(timeout=20000)
            page.get_by_label("What should be done?").fill("Test all of the mobile app")
            page.get_by_label("Project of the task").select_option(fixture.mobile)
            page.screenshot(path=options.out / "2-goal.png")
            page.get_by_role("button", name="Start task").click()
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
            expect(page.get_by_text("Last rehearsal: Running.")).to_be_visible(timeout=30000)
            chat(fixture, ("job_state", {}), ("job_progress", {"note": "Done", "tasks": [{"title": "Shell", "done": True}]}), ("job_finish", {"report": "Every step worked."}))
            expect(page.get_by_text("Last rehearsal: passed.")).to_be_visible(timeout=30000)
            page.screenshot(path=options.out / "6-rehearsal.png", full_page=True)
            page.set_viewport_size({"width": 700, "height": 900})
            page.get_by_role("tab", name="Tasks").click()
            page.screenshot(path=options.out / "7-narrow.png", full_page=True)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), "nothing is wider than the window"
            assert not problems, problems
        finally:
            browser.close()
            server.shutdown()
            fixture.process.terminate()
            api.close()
    print("Tasks screens: passed")


if __name__ == "__main__":
    main()
