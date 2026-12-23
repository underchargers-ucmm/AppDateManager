#!/usr/bin/env python3
"""Drive the owner approval page against a synthetic ADM Cloud. Usage: qa-approval-page.py OUTPUT_DIR [--chromium PATH]"""
import argparse
from functools import partial
import http.server
import json
from pathlib import Path
import threading

from playwright.sync_api import expect, sync_playwright

PAGE = Path(__file__).resolve().parents[1] / "remote/approvals"
BODY = "TSKR: host terminal\n\nTool: host_run\ncommand: <img src=x onerror=alert(1)> " + "long-value-" * 40


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--chromium")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    handler = type("Quiet", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *_: None})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(handler, directory=str(PAGE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    rows = [{"id": "a" * 32, "digest": "b" * 64, "body": BODY, "choices": ["once", "window", "reject"], "expires_at": "2099-01-01T00:00:00Z"}]
    decided, seen, factors = [], [], [{"id": "f1", "status": "verified", "factor_type": "totp"}]

    def cloud(route):
        request, path = route.request, route.request.url.split(".supabase.co", 1)[1]
        headers = {"access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*"}
        if request.method == "OPTIONS":
            return route.fulfill(status=204, headers=headers)
        seen.append((path.split("?")[0], request.headers.get("authorization")))
        status, body = 200, {}
        if path.startswith("/auth/v1/token"):
            good = request.post_data_json["password"] == "correct horse"
            status, body = (200, {"access_token": "aal1", "user": {"factors": factors}}) if good else (400, {"msg": "Invalid login credentials"})
        elif path.endswith("/challenge"):
            body = {"id": "c1"}
        elif path.endswith("/verify"):
            good = request.post_data_json["code"] == "123456"
            status, body = (200, {"access_token": "aal2"}) if good else (422, {"msg": "Invalid TOTP code entered"})
        elif path.startswith("/rest/v1/adm_approvals"):
            body = rows
        elif path.endswith("adm_approval_decide"):
            assert request.headers["authorization"] == "Bearer aal2"
            decided.append(request.post_data_json)
            rows.clear()
            body = request.post_data_json["p_choice"]
        route.fulfill(status=status, headers=headers, content_type="application/json", body=json.dumps(body))

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**({"executable_path": args.chromium} if args.chromium else {}))
        for scheme in ("light", "dark"):
            page = browser.new_context(viewport={"width": 390, "height": 844}, color_scheme=scheme).new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("dialog", lambda dialog: errors.append("dialog"))
            page.route("https://*.supabase.co/**", cloud)
            page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
            page.get_by_label("Email").fill("owner@example.test")
            page.get_by_label("Password").fill("wrong")
            page.get_by_role("button", name="Sign in").click()
            expect(page.get_by_role("alert")).to_contain_text("Invalid login")
            page.get_by_label("Password").fill("correct horse")
            page.keyboard.press("Enter")
            code = page.get_by_label("Code from your authenticator app")
            expect(code).to_be_focused()
            code.fill("000000")
            page.get_by_role("button", name="Confirm").click()
            expect(page.get_by_role("alert")).to_contain_text("Invalid TOTP")
            assert not any(path.startswith("/rest") for path, _ in seen) or scheme == "dark", "requests loaded before the second factor"
            code.fill("123456")
            page.keyboard.press("Enter")
            card = page.locator("article")
            expect(card).to_contain_text("<img src=x onerror=alert(1)>")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert all(box["height"] >= 44 for box in (b.bounding_box() for b in card.get_by_role("button").all()))
            assert page.evaluate("localStorage.length + sessionStorage.length") == 0
            page.screenshot(path=args.output / f"approval-page-{scheme}.png")
            card.get_by_role("button", name="Allow once").dblclick()
            expect(card).to_have_count(0)
            expect(page.get_by_role("status")).to_contain_text("Allow once")
            assert [d["p_choice"] for d in decided] == ["once"] and decided[0]["p_digest"] == "b" * 64 and not errors, (decided, errors)
            decided.clear()
            rows.append({"id": "a" * 32, "digest": "b" * 64, "body": BODY, "choices": ["once", "window", "reject"], "expires_at": "2099-01-01T00:00:00Z"})
        browser.close()
    server.shutdown()
    print("passed: approval page")


if __name__ == "__main__":
    main()
