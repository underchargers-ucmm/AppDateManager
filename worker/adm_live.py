"""One helper process that keeps live browser and device sessions open between ADM's short calls.

Other programs reach it only through a socket in ADM's private folder. The picture is served on the loopback
interface behind a random address that changes with each helper. Nothing shown is written to disk.
"""
import base64
import contextlib
import json
import os
import pathlib
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

import adm_platform  # First: on Windows it makes what follows.
import fcntl
from adm_store import ROOT, database, setting

HERE = pathlib.Path(__file__).resolve()
SOCKET = ROOT / "live.sock"
LIMIT = 24 * 1024 * 1024  # One full screenshot.
IDLE = 60
UNUSED = 30 * 60  # A session nobody uses or watches closes. Its data stays.


NAMED_SECRET = re.compile(r"""(?i)([\w-]*(?:secret|token|passw|api[_-]?key|authorization|cookie|session[_-]?id|bearer)[\w-]*["']?\s*[:=]\s*["']?)(?:bearer\s+)?[^\s"',;&]{6,}""")


def clean(text):
    """Best effort for page text and app logs: addresses lose their query, and known or named secrets are hidden."""
    import adm_host
    return NAMED_SECRET.sub(r"\1[REDACTED]", adm_host.redact(re.sub(r"(https?://[^\s?#]+)[?#]\S*", r"\1", text)))


class Frames:
    """The newest picture only. Has the shape adm_video's viewer expects of a channel."""
    def __init__(self):
        self.ready, self.number, self.data, self.stop_event = threading.Condition(), 0, None, threading.Event()
        self.used = self.viewed = time.monotonic()

    def put(self, data):
        with self.ready:
            self.number, self.data = self.number + 1, data
            self.ready.notify_all()

    def get_frame(self, after, timeout=1):
        """A still picture is sent again after the timeout. Writing it is how the server notices a closed viewer."""
        self.used = self.viewed = time.monotonic()
        with self.ready:
            self.ready.wait_for(lambda: self.number > after, timeout)
            return (self.number, self.data) if self.number else None

    def unused(self):
        return time.monotonic() - self.used > UNUSED

    def snapshot(self):
        return {"state": "stopped" if self.stop_event.is_set() else "streaming"}


class Views(dict):
    """Looked up by name, so a viewer address stays valid when a session reopens."""
    def __init__(self, managers):
        self.managers = managers

    def __contains__(self, name):
        kind, _, key = urllib.parse.unquote(name).partition("-")
        return kind in self.managers and self.managers[kind].frames(key) is not None

    def __getitem__(self, name):
        kind, _, key = urllib.parse.unquote(name).partition("-")
        return self.managers[kind].frames(key)


def answer(client, managers, port, token):
    with client, contextlib.suppress(OSError):
        client.settimeout(5)
        try:
            with client.makefile("rb") as stream:
                raw = stream.readline(65537)
            if not raw or len(raw) > 65536:
                raise ValueError("Invalid request length")
            data = json.loads(raw)
            result = managers[data["kind"]].operate(data["project"], data["operation"], data["fields"], agent=data["agent"] if data["agent"] in (False, "always") else True)
            if data["agent"] is False and result.get("state") == "open":
                key = managers[data["kind"]].key(data["project"], data["fields"])
                result["view"] = f"http://127.0.0.1:{port}/video/{token}/" + urllib.parse.quote(f"{data['kind']}-{key}", safe="")
            reply = {"ok": result}
        except (ValueError, OSError, KeyError, TypeError) as error:
            reply = {"error": str(error) if type(error) is ValueError else "The live session did not complete this action"}
        client.settimeout(30)
        client.sendall(json.dumps(reply).encode() + b"\n")


def serve():
    import adm_scenarios
    import adm_touch
    import adm_video
    import adm_web
    from adm_worker import START_WORKER_VERSION, bundle_version
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (ROOT / "live.lock").open("a") as lock, adm_platform.local_socket() as server:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        SOCKET.unlink(missing_ok=True)
        server.bind(str(SOCKET))
        server.listen(16)
        server.settimeout(1)
        managers = {"browser": adm_web.Sessions(), "device": adm_touch.Screens()}
        managers["scenario"] = adm_scenarios.Runner(managers.copy())
        stopping, token = threading.Event(), secrets.token_urlsafe(32)
        viewer = adm_video.VideoHTTPServer(Views(managers), token, stopping)
        viewer.authorized_until = float("inf")  # The address is the capability. It ends with this process.
        threading.Thread(target=viewer.serve_forever, daemon=True).start()
        last = time.monotonic()
        try:
            while True:
                with contextlib.suppress(TimeoutError):
                    client, _ = server.accept()
                    last = time.monotonic()
                    threading.Thread(target=answer, args=(client, managers, viewer.server_port, token), daemon=True).start()
                    continue
                with database() as db:
                    if setting(db, "self_update_pending", None) or bundle_version() != START_WORKER_VERSION:
                        return
                if any(manager.busy() for manager in managers.values()):
                    last = time.monotonic()
                elif time.monotonic() - last > IDLE:
                    return
        finally:
            stopping.set()
            for manager in reversed(managers.values()):  # Running scenarios first: they use the others.
                manager.close()
            SOCKET.unlink(missing_ok=True)


def request(kind, project, operation, fields, agent=False):
    if len(os.fsencode(SOCKET)) > 103:
        raise ValueError("The ADM data folder path is too long for live sessions")
    payload = json.dumps({"kind": kind, "project": project, "operation": operation, "fields": fields, "agent": agent}).encode() + b"\n"
    if len(payload) > 65536:
        raise ValueError("This input is too long")
    started = False
    for _ in range(200):
        with adm_platform.local_socket() as client:
            client.settimeout(90)
            try:
                client.connect(str(SOCKET))
            except (FileNotFoundError, ConnectionRefusedError):
                if not started:
                    started = bool(subprocess.Popen([sys.executable, str(HERE)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                    stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True))
                time.sleep(.05)
                continue
            client.sendall(payload)
            with client.makefile("rb") as stream:
                raw = stream.readline(LIMIT + 1)
            if not raw.endswith(b"\n"):
                raise ValueError("The live session ended before it answered. Try again.")
            reply = json.loads(raw)
            if "error" in reply:
                raise ValueError(reply["error"])
            return reply["ok"]
    raise ValueError("The live session helper could not start")


if __name__ == "__main__":
    serve()
