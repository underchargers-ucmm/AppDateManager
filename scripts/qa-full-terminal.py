#!/usr/bin/env python3
"""Use the full terminal's screen the way the owner does, in a throwaway ADM with the real worker.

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
            page.get_by_label("Project filter").select_option(fixture.mobile)
            ui.nav(page, "Terminal")
            panel = page.get_by_label("Full terminal", exact=True)
            expect(panel.get_by_text("Off. Only you can turn this on, here.")).to_be_visible(timeout=15000)
            expect(page.get_by_label("Full terminal tabs", exact=True)).to_have_count(0)
            place = str(fixture.repo)
            page.get_by_label("Folders of Mobile app").fill(place)
            panel.get_by_role("button", name="Turn on").click()
            page.screenshot(path=options.out / "1-confirm.png")
            ui.confirm(page)
            expect(panel.get_by_text("On for every project. ChatGPT is always refused.")).to_be_visible(timeout=15000)
            panel.get_by_text("What is protected, and what is not").click()
            page.screenshot(path=options.out / "2-on.png", full_page=True)
            panel.get_by_text("What is protected, and what is not").click()
            page.get_by_label("Command", exact=True).fill("for i in 1 2 3 4 5 6; do echo line-$i; sleep 1; done; sleep 60")
            page.get_by_role("button", name="Run", exact=True).last.click()
            log = page.get_by_label("Command log")
            expect(log).to_contain_text("line-1", timeout=10000)
            assert "line-6" not in log.inner_text(), "the log is live, not shown at the end"
            expect(log).to_contain_text("line-6", timeout=15000)
            page.get_by_label("Start again after a restart").first.click()
            expect(page.get_by_label("Start again after a restart").first).to_be_checked(timeout=10000)
            page.get_by_role("button", name="New tab").click()
            screen = page.locator(".xterm-rows")
            expect(screen).to_be_visible(timeout=15000)
            page.get_by_label("Shell command").fill("echo tab-$((6*7)); pwd")
            page.get_by_label("Shell command").press("Enter")
            expect(screen).to_contain_text("tab-42", timeout=15000)
            expect(screen).to_contain_text(fixture.repo.name)
            page.screenshot(path=options.out / "3-working.png", full_page=True)
            page.get_by_role("button", name="Stop", exact=True).click()
            expect(page.get_by_text("Cancelled").first).to_be_visible(timeout=15000)
            for width, height in ((1280, 900), (680, 700)):
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(400)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"scrolls sideways at {width}"
            page.screenshot(path=options.out / "4-narrow.png", full_page=True)
            panel.get_by_role("button", name="Turn off").click()
            ui.confirm(page)
            expect(panel.get_by_text("Off. Only you can turn this on, here.")).to_be_visible(timeout=15000)
            expect(page.get_by_label("Full terminal tabs", exact=True)).to_have_count(0)
            assert not problems, problems
            print("PASS the full terminal's screen")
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
