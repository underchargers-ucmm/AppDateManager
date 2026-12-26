#!/usr/bin/env python3
"""The extension in a real Chrome for Testing with a throwaway profile. chatgpt.com is a stand-in page on this Mac; nothing leaves it.

Usage: ~/.adm-mcp/bin/python scripts/qa-chrome-extension.py
"""
import http.server
import json
import os
import pathlib
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
folder = pathlib.Path(tempfile.mkdtemp(prefix="adm-x")).resolve()
os.environ["ADM_DATA_DIR"] = str(folder / "d")
(folder / "d").mkdir(mode=0o700)
sys.path.insert(0, str(ROOT / "worker"))
import adm_chrome as chrome  # noqa: E402

CHAT = "https://chatgpt.com/c/%s1111111-1111-4111-8111-111111111111"
sent, failed = [], []
PAGE = """<!doctype html><title>Stand-in</title><div id="prompt-textarea" contenteditable style="min-height:40px"></div>
<button data-testid="send-button" disabled>Send</button><script>
const box = document.querySelector('#prompt-textarea'), send = document.querySelector('button');
if (location.pathname.startsWith('/c/b')) document.body.insertAdjacentHTML('beforeend', '<button data-testid="stop-button">Stop</button>');
if (location.pathname.startsWith('/c/d')) box.textContent = 'My own draft';
if (location.pathname.startsWith('/c/e')) box.remove();
box.addEventListener('input', () => setTimeout(() => send.disabled = !box.innerText.trim(), 300));
send.addEventListener('click', () => {fetch('/sent', {method: 'POST', body: location.pathname + ' ' + box.innerText}); box.textContent = ''; send.disabled = true;});
</script>"""


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(PAGE.encode())

    def do_POST(self):
        sent.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
        self.send_response(204)
        self.end_headers()

    def log_message(self, *_):
        pass


def check(name, found, wanted):
    print("PASS" if found == wanted else "FAIL", name, "" if found == wanted else f"found {found!r}, wanted {wanted!r}", flush=True)
    if found != wanted:
        failed.append(name)


subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=chatgpt.com",
                "-keyout", str(folder / "k"), "-out", str(folder / "c")], check=True, capture_output=True)
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(folder / "c", folder / "k")
server.socket = context.wrap_socket(server.socket, server_side=True)
threading.Thread(target=server.serve_forever, daemon=True).start()

binary = max((pathlib.Path.home() / "Library/Caches/ms-playwright").glob("chromium-*/*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"))
profile = folder / "p"
chrome.install(profile)
browser = subprocess.Popen([str(binary), "--headless=new", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check", "--ignore-certificate-errors",
                            f"--host-resolver-rules=MAP chatgpt.com 127.0.0.1:{server.server_port}, MAP * ~NOTFOUND",
                            f"--load-extension={ROOT / 'chrome-extension'}", f"--disable-extensions-except={ROOT / 'chrome-extension'}",
                            "--remote-debugging-port=0"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    deadline = time.monotonic() + 30
    while not (port := profile / "DevToolsActivePort").exists() and time.monotonic() < deadline:
        time.sleep(.1)
    for kind in "abdeff":  # Headless Chrome takes only one page on its command line.
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port.read_text().split()[0]}/json/new?{CHAT % kind}", method="PUT")).close()
    while (state := chrome.send(CHAT % "a", "")) != "OPEN" and time.monotonic() < deadline:
        time.sleep(.5)
    check("the extension connects by itself and finds the conversation", state, "OPEN")
    check("looking sends nothing", sent, [])
    message = "Question 1 from Claude:\nuse A or B? \"quotes\" <b>tags</b> ñ ✓\n" + json.dumps({"id": 1})
    check("a message is sent", chrome.send(CHAT % "a", message), "CLICKED")
    time.sleep(1)
    check("exactly once, complete and in that conversation", sent, [("/c/" + CHAT.rsplit("/", 1)[1]) % "a" + " " + " ".join(message.split())])
    for kind, name, wanted in (("b", "while ChatGPT answers", "BUSY"), ("d", "over the owner's draft", "DRAFT_EXISTS"), ("e", "without a message box", "NO_COMPOSER"),
                               ("f", "with the conversation open twice", "DUPLICATE_TABS"), ("c", "when it is not open", "NO_TAB")):
        check("nothing is typed " + name, chrome.send(CHAT % kind, "x"), wanted)
    time.sleep(1)
    check("still one message", len(sent), 1)
finally:
    browser.terminate()
    browser.wait(10)
time.sleep(1)
check("the link ends with Chrome", [p.name for p in (folder / "d").glob("chrome-*.sock")], [])
check("a closed Chrome is reported", chrome.send(CHAT % "a", "x"), None)
shutil.rmtree(folder, ignore_errors=True)
print("RESULT", "failed: " + ", ".join(failed) if failed else "all passed")
sys.exit(bool(failed))
