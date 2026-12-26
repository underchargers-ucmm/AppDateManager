#!/usr/bin/env python3
"""Use the browser profile screen the way the owner does, with real Chrome in a throwaway ADM.

Usage: scripts/qa-browser-profiles.py OUTPUT_DIR [--chromium PATH]
"""
import argparse
import importlib
import pathlib
import subprocess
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
    with tempfile.TemporaryDirectory(prefix="adm-bp-", ignore_cleanup_errors=True) as folder, sync_playwright() as play:
        fixture = ui.Fixture(folder, ROOT)
        fixture.build()
        server = ui.serve(fixture, ROOT / "dist")
        browser = play.chromium.launch(executable_path=options.chromium)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            problems = []
            page.on("pageerror", lambda error: problems.append(str(error)))
            page.add_init_script(ui.SHIM)
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.get_by_label("Project filter").select_option(fixture.mobile)
            ui.nav(page, "Browser")
            panel = page.get_by_label("Browser profiles", exact=True)
            choice = panel.get_by_label("Profile", exact=True)
            expect(choice.locator("option:checked")).to_contain_text("Mobile app (in use)", timeout=15000)

            def add(name, who, project=True, **accounts):
                panel.get_by_role("button", name="New profile").click()
                form = page.get_by_role("form", name="New profile")
                form.get_by_placeholder("Client A").fill(name)
                if not project:
                    form.get_by_label("Project").select_option("")
                    expect(form.get_by_label("Who can use it")).to_be_disabled()
                else:
                    form.get_by_label("Who can use it").select_option(who)
                for label, value in accounts.items():
                    form.get_by_label(f"{label} account").fill(value)
                form.get_by_role("button", name="Save profile").click()
                expect(choice.locator("option:checked")).to_contain_text(name, timeout=10000)
            add("Client A", "claude", GitHub="client-a", Supabase="a@example.test")
            add("Client B", "owner", GitHub="client-b")
            expect(page.get_by_text("Agent access")).to_have_count(0)  # Only the owner uses this one.
            add("My own", "owner", project=False)
            expect(panel.get_by_text("Personal, not linked to a project")).to_be_visible()
            choice.select_option(label="Client A")
            panel.get_by_role("button", name="Use for Mobile app").click()
            expect(choice.locator("option:checked")).to_contain_text("Client A (in use)", timeout=10000)
            page.screenshot(path=options.out / "1-profiles.png", full_page=True)

            # The worker sees another account than the one this profile is for.
            found = next(item for item in fixture.ok("browser_profiles")["profiles"] if item["name"] == "Client A")
            fixture.ok("web_browser", {"profile": found["id"], "operation": "open", "fields": {"url": f"http://127.0.0.1:{fixture.site.server_port}"}})
            helper = "import sys; sys.path.insert(0, sys.argv[1]); import adm_profiles as p; p.saw(sys.argv[2], 'github', sys.argv[3])"
            subprocess.run([sys.executable, "-c", helper, str(ROOT / "worker"), found["id"], "someone-else"], env=fixture.env, check=True)
            expect(panel.get_by_text("Wrong account. This profile uses client-a.")).to_be_visible(timeout=10000)
            expect(page.get_by_role("group", name="Browser tabs").get_by_role("button", name="Shop", exact=True)).to_be_visible(timeout=20000)
            page.wait_for_function("document.querySelector('.live-screen img').naturalWidth > 300", timeout=15000)
            page.screenshot(path=options.out / "2-wrong-account.png", full_page=True)
            choice.select_option(label="Client B")
            expect(page.get_by_role("button", name="Open browser")).to_be_visible(timeout=10000)  # Its own browser, still closed.
            panel.get_by_role("button", name="Delete").click()
            ui.confirm(page)
            expect(choice.locator("option", has_text="Client B")).to_have_count(0, timeout=10000)
            for width, height in ((1280, 900), (680, 700)):
                page.set_viewport_size({"width": width, "height": height})
                page.wait_for_timeout(400)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"scrolls sideways at {width}"
            page.screenshot(path=options.out / "3-narrow.png", full_page=True)
            page.set_viewport_size({"width": 1280, "height": 900})
            page.get_by_label("Project filter").select_option("")
            expect(choice.locator("option:checked")).to_contain_text("My own, personal", timeout=10000)
            assert not problems, problems
            print("PASS the browser profile screen")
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
