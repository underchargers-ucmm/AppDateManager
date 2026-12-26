"""The link to ADM's own Chrome extension (chrome-extension/). Chrome starts this file as a native messaging host, one per Chrome profile.

Only that extension can start it, by its ID, and only programs of this macOS user can reach its socket. It passes a prepared message
on and returns a short code. It reads nothing from a page.
"""
import contextlib
import json
import os
import pathlib
import shlex
import socket
import struct
import sys
import threading

if __name__ == "__main__":
    sys.dont_write_bytecode = True

from adm_store import ROOT

NAME, EXTENSION = "com.underchargers.adm", "mkepplmomocdlamajfloidcagfmmaine"  # The ID follows from "key" in the extension's manifest.
CHROME = pathlib.Path.home() / "Library/Application Support/Google/Chrome"
# What the ChatGPT page calls its parts. Kept here, so that a small change of that site needs no new extension.
FIND = {"box": "#prompt-textarea", "send": 'button[data-testid="send-button"]', "stop": 'button[data-testid="stop-button"]',
        "attachment": 'button[data-testid="remove-attachment"]'}
CODES = {"CLICKED", "OPEN", "NO_TAB", "DUPLICATE_TABS", "WRONG_TAB", "NO_COMPOSER", "BUSY", "DRAFT_EXISTS"}
WAIT, LIMIT = 20, 512 * 1024


def install(chrome=CHROME):
    """Tell Chrome where this host is. Chrome starts it only for our extension."""
    script = ROOT / "chrome-host"
    script.write_text(f"#!/bin/sh\nexport ADM_DATA_DIR={shlex.quote(str(ROOT))} PYTHONDONTWRITEBYTECODE=1\n"
                      f"exec {shlex.quote(sys.executable)} {shlex.quote(str(pathlib.Path(__file__).resolve()))} host\n")
    script.chmod(0o700)
    folder = chrome / "NativeMessagingHosts"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (NAME + ".json")).write_text(json.dumps({"name": NAME, "description": "AppDateManager", "path": str(script), "type": "stdio",
                                                       "allowed_origins": [f"chrome-extension://{EXTENSION}/"]}, indent=1))


# ---- ADM's side ----

def ask(path, url, prompt):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(3)
        client.connect(str(path))
        client.settimeout(WAIT)
        client.sendall(json.dumps({"url": url, "prompt": prompt}).encode() + b"\n")
        with client.makefile("rb") as answer:
            code = answer.readline(200).decode().strip()
    return code if code in CODES else "UNCERTAIN"


def send(url, prompt):
    """A code of CODES or UNCERTAIN, or None when no Chrome with the extension is open."""
    result = None
    for path in sorted(ROOT.glob("chrome-*.sock")):
        try:
            code = ask(path, url, prompt)
        except (ConnectionRefusedError, FileNotFoundError):  # Left behind by a Chrome that is gone.
            path.unlink(missing_ok=True)
            continue
        except OSError:
            return "UNCERTAIN"  # The message may be typed already.
        if code != "NO_TAB":
            return code
        result = code  # Another profile may have the conversation open.
    return result


# ---- Chrome's side ----

def read(stream):
    head = stream.read(4)
    if len(head) < 4:
        return None
    size = struct.unpack("=I", head)[0]
    return json.loads(stream.read(size)) if size <= LIMIT else None


def host(source, target):
    answers, ready, lock, turn, last = {}, threading.Condition(), threading.Lock(), threading.Lock(), [0]

    def post(message):
        data = json.dumps(message).encode()
        with lock:
            target.write(struct.pack("=I", len(data)) + data)
            target.flush()

    def serve(client):
        with client, contextlib.suppress(OSError, ValueError):
            client.settimeout(WAIT)
            with client.makefile("rb") as lines:
                asked = json.loads(lines.readline(LIMIT))
            with turn:  # One message at a time.
                last[0] += 1
                ident = last[0]
                post({"id": ident, "url": asked["url"], "prompt": asked["prompt"], "find": FIND})
                with ready:
                    ready.wait_for(lambda: ident in answers, timeout=WAIT - 2)
                    code = answers.pop(ident, "UNCERTAIN")
            client.sendall(str(code).encode() + b"\n")

    path = ROOT / f"chrome-{os.getpid()}.sock"
    early = path.with_suffix(".new")
    early.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(early))
        early.chmod(0o600)
        server.listen()
        early.rename(path)  # Only now, because send() removes a socket that refuses.

        def accept():
            with contextlib.suppress(OSError):
                while True:
                    threading.Thread(target=serve, args=(server.accept()[0],), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        try:
            while (message := read(source)) is not None:  # Chrome closes this when the extension or the profile goes.
                with ready:
                    answers[message.get("id")] = message.get("result")
                    ready.notify_all()
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["install"]:
        install()
    elif sys.argv[1:] == ["host"]:
        host(sys.stdin.buffer, sys.stdout.buffer)
