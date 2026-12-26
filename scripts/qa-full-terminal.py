#!/usr/bin/env python3
"""Use the Terminal page and its access setting the way the owner does, in a throwaway ADM with the real worker.

Usage: scripts/qa-full-terminal.py OUTPUT_DIR [--chromium PATH]
"""
import argparse
import importlib
import pathlib
import sys
import tempfile

from playwright.sync_api import expect, sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
ui = importlib.import_module("qa-workspace-ui")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=pathlib.Path)
    parser.add_argument("--chromium")
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="adm-full-ui-", ignore_cleanup_errors=True) as folder, sync_playwright() as play:
        fixture = ui.Fixture(folder, ROOT)
        fixture.build()
        fixture.ok("host_access_set", {"enabled": True, "confirmed": True, "revision": fixture.ok("host_access_status")["revision"]})
        server = ui.serve(fixture, ROOT / "dist")
        browser = play.chromium.launch(executable_path=options.chromium)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            problems = []
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.add_init_script(ui.SHIM)
            page.goto(f"http://127.0.0.1:{server.server_port}")
            ui.nav(page, "Terminal")
            screen = page.locator(".xterm-rows")
            expect(screen).to_be_visible(timeout=15000)  # The owner's own tab opens by itself, without the AI switch.
            page.keyboard.type("echo tab-$((6*7)); cd /tmp\n")
            expect(screen).to_contain_text("tab-42", timeout=15000)
            expect(page.get_by_role("tab", name="tmp — zsh")).to_be_visible(timeout=15000)
            page.keyboard.press("Meta+t")
            expect(page.get_by_role("tab")).to_have_count(2, timeout=15000)
            page.keyboard.press("Meta+w")
            expect(page.get_by_role("tab")).to_have_count(1, timeout=15000)
            page.screenshot(path=options.out / "1-own-tab.png")
            ui.nav(page, "Settings")
            page.get_by_role("tab", name="AI access").click()
            panel = page.get_by_label("Terminal access", exact=True)
            panel.get_by_role("button", name="Turn on", exact=True).click()
            page.screenshot(path=options.out / "2-confirm.png")
            ui.confirm(page)
            expect(panel.get_by_text("On for every project.")).to_be_visible(timeout=15000)
            job = fixture.ok("full_terminal_run", {"project": fixture.mobile, "command": "for i in 1 2 3 4 5 6; do echo line-$i; sleep 1; done; sleep 60", "name": "Long check"})
            ui.nav(page, "Terminal")
            page.get_by_role("tab", name="Long check").click(timeout=15000)
            expect(screen).to_contain_text("line-1", timeout=10000)
            assert "line-6" not in screen.inner_text(), "the log is live, not shown at the end"
            expect(screen).to_contain_text("line-6", timeout=15000)
            page.get_by_label("Start again after a restart").click()
            expect(page.get_by_label("Start again after a restart")).to_be_checked(timeout=10000)
            for width, height in ((1280, 900), (680, 700)):
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(400)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"scrolls sideways at {width}"
            page.screenshot(path=options.out / "3-command.png")
            page.get_by_label("Close Long check").click()
            ui.confirm(page)
            expect(page.get_by_role("tab", name="Long check")).to_have_count(0, timeout=15000)
            assert fixture.ok("full_terminal_job", {"job": job["id"], "operation": "read"})["state"] == "cancelled"
            assert not problems, problems
            print("PASS the Terminal page and its access setting")
        except BaseException:
            page.screenshot(path=options.out / "failed.png", full_page=True)
            raise
        finally:
            browser.close()
            server.shutdown()
            fixture.process.terminate()
            fixture.process.wait(timeout=15)


if __name__ == "__main__":
    main()
