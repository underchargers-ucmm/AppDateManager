#!/usr/bin/env python3
"""The extension in a real Chrome for Testing with a throwaway profile. chatgpt.com and github.com are stand-in pages on this Mac; nothing leaves it.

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
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
folder = pathlib.Path(tempfile.mkdtemp(prefix="adm-x")).resolve()
os.environ["ADM_DATA_DIR"] = str(folder / "d")
(folder / "d").mkdir(mode=0o700)
sys.path.insert(0, str(ROOT / "worker"))
import adm_chrome as chrome  # noqa: E402

CHAT = "https://chatgpt.com/c/%s1111111-1111-4111-8111-111111111111"
sent, failed = [], []
NEW = """<!doctype html><title>Stand-in</title><form><textarea aria-label="Ask ChatGPT"></textarea></form><script>
const form = document.querySelector('form');
setTimeout(() => {
  form.innerHTML = '<div role="textbox" contenteditable="true" aria-label="Work with ChatGPT" style="min-height:40px"></div>';
  let box = form.firstChild;
  box.addEventListener('input', () => setTimeout(() => {  // It draws a new box for the text, and its button comes later.
    const old = box;
    box = old.cloneNode(true);
    old.replaceWith(box);
    setTimeout(ready, 300);
  }, 100), {once: true});
  const ready = () => {
    if (form.querySelector('button')) return;
    form.insertAdjacentHTML('beforeend', '<button type="button" data-composer-submit aria-label="Send">x</button>');
    form.lastChild.addEventListener('click', event => {
      if (location.pathname.startsWith('/c/h') && !event.isTrusted) return;
      fetch('/sent', {method: 'POST', body: location.pathname + ' ' + box.innerText}); box.textContent = '';
      form.lastChild.toggleAttribute('data-stop-generating', true);
    });
  };
}, 2500);
</script>"""
PAGE = """<!doctype html><title>Stand-in</title><div id="prompt-textarea" contenteditable style="min-height:40px"></div>
<button data-testid="send-button" disabled>Send</button><script>
const box = document.querySelector('#prompt-textarea'), send = document.querySelector('button');
if (location.pathname.startsWith('/c/b')) document.body.insertAdjacentHTML('beforeend', '<button data-testid="stop-button">Stop</button>');
if (location.pathname.startsWith('/c/d')) box.textContent = 'My own draft';
if (/^\/c\/[1-4]/.test(location.pathname)) box.textContent = 'ADM question 7 from  Claude' + (location.pathname[3] === '1' ? '' : '2');
if (location.pathname.startsWith('/c/4')) document.body.insertAdjacentHTML('beforeend', '<button data-testid="remove-attachment">x</button>');
if (location.pathname.startsWith('/c/e')) box.remove();
box.addEventListener('input', () => setTimeout(() => send.disabled = !box.innerText.trim(), 300));
send.addEventListener('click', () => {fetch('/sent', {method: 'POST', body: location.pathname + ' ' + box.innerText}); box.textContent = ''; send.disabled = true;});
</script>"""


HUB = """<!doctype html><title>Repo</title><meta name="user-login" content="rodolfo"><h1>Issues</h1><a href="/x/y/issues">All issues</a>
<a href="https://evil.test/">Out</a><button aria-expanded="false" onclick="document.querySelector('p').textContent='Menu is open'">Menu</button><p></p>
<label>Title<input id="t"></label><label>Kind<select><option>Bug<option>Idea</select></label><div contenteditable aria-label="Text" style="min-height:20px">old</div>
<button onclick="fetch('/sent', {method: 'POST', body: t.value + '|' + document.querySelector('select').value + '|' + document.querySelector('div').innerText})">Create</button>"""
LOGIN = '<!doctype html><title>Sign in</title><p>private</p><input type="password">'


class Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((NEW if self.path.startswith(("/c/g", "/c/h")) else PAGE if self.headers["Host"].startswith("chatgpt") else LOGIN if self.path == "/x/secret" else HUB).encode())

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
                            f"--host-resolver-rules=MAP chatgpt.com 127.0.0.1:{server.server_port}, MAP github.com 127.0.0.1:{server.server_port}, MAP * ~NOTFOUND",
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
    for kind in "gh":
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port.read_text().split()[0]}/json/new?{CHAT % kind}", method="PUT")).close()
        time.sleep(.5)
        check("ChatGPT's new page: " + {"g": "sent once its box is there", "h": "a click it does not take is never called sent"}[kind], chrome.send(CHAT % kind, "Hello  there"), {"g": "CLICKED", "h": "UNCERTAIN"}[kind])
    time.sleep(1)
    check("the new page got it once", [text.split(" ", 1)[1] for text in sent[1:]], ["Hello there"])
    check("the new page while ChatGPT answers", chrome.send(CHAT % "g", "x"), "BUSY")
    del sent[1:]
    mine = ["Another question", "ADM question 7\nfrom Claude"]
    for kind, name, clear, wanted in (("1", "ADM's own unsent question makes place", False, "CLICKED"), ("2", "with one more character it is not ADM's own", False, "DRAFT_EXISTS"),
                                      ("3", "the owner's button clears any text", True, "CLICKED"), ("4", "but never a file", True, "DRAFT_EXISTS")):
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port.read_text().split()[0]}/json/new?{CHAT % kind}", method="PUT")).close()
        time.sleep(1)
        check("unsent text: " + name, chrome.send(CHAT % kind, "Next question", mine, clear), wanted)
    time.sleep(1)
    check("only the new question was sent", sent[1:], [("/c/" + CHAT.rsplit("/", 1)[1]) % kind + " Next question" for kind in "13"])
    del sent[1:]

    def do(**message):
        try:
            return chrome.exchange("Profile 7", {"sites": ["github.com"], **message})
        except ValueError as problem:
            return str(problem)
    check("a profile that is not linked is not used", do(do="tabs"), "This Chrome profile is not connected to ADM. The owner connects it in ADM, Browser.")
    page = f"chrome-extension://{chrome.EXTENSION}/link.html#profile=Profile%207"
    urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port.read_text().split()[0]}/json/new?{urllib.parse.quote(page, safe="")}", method="PUT")).close()
    while "Profile 7" not in chrome.connected() and time.monotonic() < deadline + 40:
        time.sleep(.3)
    check("ADM's page links the profile", list(chrome.connected()), ["Profile 7"])
    check("the signed-in account", do(do="state")["sites"], {"github.com": {"allowed": True, "account": "rodolfo"}})
    found = do(do="open", url="https://github.com/x/y")
    names = {item["name"]: item["ref"] for item in found["elements"]}
    check("a page is read", (found["account"], "Issues" in found["text"], sorted(names)), ("rodolfo", True, ["All issues", "Create", "Kind", "Menu", "Out", "Text", "Title"]))
    step = lambda name, **more: {"do": "click", "ref": names[name], "name": name, **more}
    act = lambda *steps, harmless=False, tab=found["tab"], page=found["page"]: do(do="act", tab=tab, page=page, steps=list(steps), harmless=harmless)
    check("a link gives its address", act(step("All issues"), harmless=True), {"link": "https://github.com/x/y/issues"})
    check("a menu opens", "Menu is open" in act(step("Menu"), harmless=True)["text"], True)
    names = {item["name"]: item["ref"] for item in do(do="read", tab=found["tab"])["elements"]}
    check("a button needs change", act(step("Create"), harmless=True), chrome.PROBLEMS["NEEDS_CHANGE"])
    for name, given in (("another name", {"steps": [{**step("Create"), "name": "Close"}]}), ("another page", {"page": "https://github.com/z"})):
        check(name + " does nothing", do(**{"do": "act", "tab": found["tab"], "page": found["page"], "steps": [step("Create")], "harmless": False, **given}), chrome.PROBLEMS["PAGE_CHANGED"])
    check("a tab of the owner is closed to it", act(step("Create"), tab=found["tab"] - 1), chrome.PROBLEMS["NO_TAB"])
    check("an unchecked website stops at once", do(do="read", tab=found["tab"], sites=["claude.ai"]), chrome.PROBLEMS["OTHER_SITE"])
    check("nothing was sent by all that", len(sent), 1)
    act(step("Title", do="fill", text="It's ñ"), step("Kind", do="fill", text="Idea"), step("Text", do="fill", text="new"), step("Create"))
    check("the steps of a change run once", sent[1:], ["It's ñ|Idea|new"])
    check("a sign-in page gives nothing", do(do="go", tab=found["tab"], url="https://github.com/x/secret"), chrome.PROBLEMS["SIGN_IN"])
    check("a website Chrome did not allow", do(do="open", url="https://vercel.com/", sites=["vercel.com"]), chrome.PROBLEMS["NOT_ALLOWED_IN_CHROME"])
    check("a tab closes", (do(do="close", tab=found["tab"]), do(do="tabs")), ({"closed": True}, {"tabs": []}))
finally:
    browser.terminate()
    browser.wait(10)
time.sleep(1)
check("the link ends with Chrome", [p.name for p in (folder / "d").glob("chrome-*.sock")], [])
check("a closed Chrome is reported", chrome.send(CHAT % "a", "x"), None)
shutil.rmtree(folder, ignore_errors=True)
print("RESULT", "failed: " + ", ".join(failed) if failed else "all passed")
sys.exit(bool(failed))
