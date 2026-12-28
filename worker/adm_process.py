"""Run one supervised process group with bounded capture and redacted live output."""
import base64
import contextlib
import json
import os
import pathlib
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

import adm_platform  # First: on Windows it makes what follows.
import fcntl
import termios
from adm_store import database

class Cancelled(Exception):
    pass

class Failed(RuntimeError):
    def __init__(self, message, diagnostics=""):
        super().__init__(message)
        self.diagnostics = diagnostics

def guard(fd, argv, tty=False):
    # This process inherits the worker lock. On parent death it kills its entire
    # process group, then the next worker can acquire the lock and recover SQLite.
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        try:
            if tty:
                fcntl.ioctl(0, termios.TIOCSCTTY, 0)
            child = subprocess.Popen(argv)
        except OSError:
            print(f"Cannot start {pathlib.Path(argv[0]).name}", file=sys.stderr, flush=True)
            return 127
        while child.poll() is None:
            if selector.select(0.1):
                os.killpg(os.getpgrp(), signal.SIGKILL)
        return child.returncode if child.returncode >= 0 else 128 - child.returncode

def group_has_live_members(pgid):
    # Darwin may return EPERM for a group containing only zombies. Do not
    # suppress genuine permission failures or treat a failed ps as evidence.
    listing = subprocess.check_output(
        ["/bin/ps", "-ax", "-o", "pgid=", "-o", "stat="],
        text=True, timeout=5,
    )
    for line in listing.splitlines():
        fields = line.split()
        if len(fields) < 2:
            raise RuntimeError("Cannot verify process group state")
        if int(fields[0]) == pgid and not fields[1].startswith("Z"):
            return True
    return False

def signal_group(value, sig):
    try:
        os.killpg(value.pid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        if sys.platform == "darwin" and not group_has_live_members(value.pid):
            return False
        raise

def terminate(value):
    if not signal_group(value, signal.SIGTERM):
        return
    time.sleep(0.16)
    signal_group(value, signal.SIGKILL)

class Runner:
    def __init__(self, job, lock_fd, env):
        self.id = job["id"]
        self.project = job.get("project")
        request = json.loads(job.get("request", "{}"))
        self.authorization = request.get("_authorization")
        self.release_approval = request if request.get("local_approval") else None
        self.lock_fd = lock_fd
        self.env = env
        self.deadline = time.monotonic() + json.loads(job["snapshot"])["timeout"]
        self.secrets = set()
        self.credential_ids = set()
        self.credential_files = []
        self.stop = lambda: False

    def add_secret(self, value):
        if value:
            self.secrets.update((value, urllib.parse.quote(value, safe=""), base64.b64encode(value.encode()).decode()))
            self.secrets.update(part for part in value.splitlines() if part)

    def redact(self, message):
        for secret in sorted(self.secrets, key=len, reverse=True):
            message = message.replace(secret, "[REDACTED]")
        message = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", message)
        message = re.sub(r"(?i)(?:https?://)[^/\s]+:[^/\s]+@", "https://[REDACTED]@", message)
        message = re.sub(r"(?i)\b(?:gh[pousr]_|github_pat_|sb_secret_|sb_publishable_)[\w-]+", "[REDACTED]", message)
        return re.sub(r"(?i)((?:password|token|secret|authorization)\s*[:=]\s*)[^\s,;]+", r"\1[REDACTED]", message)

    def log(self, detail):
        with database() as db:
            db.execute("INSERT INTO logs(job,message) VALUES(?,?)", (self.id, self.redact(detail)))

    def check(self):
        if self.stop():
            raise SystemExit(0)
        with database() as db:
            if db.execute("SELECT cancel FROM jobs WHERE id=?", (self.id,)).fetchone()["cancel"]:
                raise Cancelled("Cancelled")
            try:
                if self.authorization:
                    from adm_permissions import check_job
                    check_job(db, self.project, self.authorization)
                if self.release_approval:
                    from adm_release_approval import require_current
                    require_current(db, {"id": self.id, "project": self.project}, self.release_approval)
            except ValueError as error:
                raise Cancelled(str(error)) from None
        if time.monotonic() >= self.deadline:
            raise Failed("Job timed out")

    def run(self, cwd, argv, label, *, env=None, capture=False, capture_stderr=False, quiet=False, limit=8_388_608,
            input_data=None, on_output=None, on_tick=None, project_code=False):
        self.check()
        if project_code:  # Repository scripts can be written by an agent, whoever started the job.
            from adm_sandbox import NOT_ON_WINDOWS, guarded
            if adm_platform.WINDOWS and (self.authorization or {}).get("actor", {}).get("source", "local") != "local":
                raise Failed(NOT_ON_WINDOWS)
            argv = guarded(argv, () if project_code is True else (project_code,))
        self.log(label)
        read, write = os.pipe()
        process = None
        diagnostics = bytearray()
        output, lines = bytearray(), {"out": bytearray(), "err": bytearray()}
        suppress_line = {"out": False, "err": False}
        try:
            with contextlib.ExitStack() as stack:
                stdin = subprocess.DEVNULL
                if input_data is not None:
                    stdin = stack.enter_context(tempfile.TemporaryFile())
                    stdin.write(input_data)
                    stdin.seek(0)
                process = subprocess.Popen(
                    [sys.executable, str(pathlib.Path(__file__).resolve()), str(os.getpid() if adm_platform.WINDOWS else read), *map(str, argv)],
                    cwd=cwd, env={**self.env, **(env or {})}, start_new_session=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=stdin,
                    **({} if adm_platform.WINDOWS else {"pass_fds": (read, self.lock_fd)}),
                )
            os.close(read)
            read = None
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ, "out")
                selector.register(process.stderr, selectors.EVENT_READ, "err")
                last_check = 0.0
                while selector.get_map() or process.poll() is None:
                    if time.monotonic() - last_check >= 0.2:
                        self.check()
                        if on_tick:
                            on_tick()
                        last_check = time.monotonic()
                    events = selector.select(0.15) if selector.get_map() else []
                    if not selector.get_map():
                        time.sleep(0.03)
                    for key, _ in events:
                        chunk = os.read(key.fd, 65536)
                        stream = key.data
                        if not chunk:
                            if lines[stream] and not suppress_line[stream]:
                                self.log(lines[stream].decode(errors="replace"))
                            selector.unregister(key.fileobj)
                            continue
                        if on_output and stream == "out":
                            on_output(chunk)
                        if capture and (stream == "out" or capture_stderr):
                            output.extend(chunk)
                            if len(output) > limit:
                                raise Failed(f"{label} produced more output than expected")
                        if stream == "err" or not quiet:
                            diagnostics.extend(chunk)
                            del diagnostics[:-16384]
                        if quiet:
                            continue
                        parts = chunk.split(b"\n")
                        for index, part in enumerate(parts):
                            if not suppress_line[stream]:
                                lines[stream].extend(part)
                                if len(lines[stream]) > 32768:
                                    lines[stream].clear()
                                    suppress_line[stream] = True
                            if index < len(parts) - 1:
                                if suppress_line[stream]:
                                    self.log("[Long output line omitted]")
                                elif lines[stream]:
                                    self.log(lines[stream].decode(errors="replace").rstrip("\r"))
                                lines[stream].clear()
                                suppress_line[stream] = False
            if process.wait() != 0:
                raise Failed(f"{label} failed (exit {process.returncode})", diagnostics.decode(errors="replace"))
        finally:
            os.close(write)
            if read is not None:
                os.close(read)
            if process is not None:
                # Also clean up descendants of commands that exited early.
                try:
                    terminate(process)
                    process.wait()
                finally:
                    process.stdout.close()
                    process.stderr.close()
        return bytes(output)

    def text(self, cwd, argv, label, **options):
        found = self.run(cwd, argv, label, capture=True, **options).decode(errors="replace").strip()
        return found.replace("\r\n", "\n") if adm_platform.WINDOWS else found

if __name__ == "__main__":
    if adm_platform.WINDOWS:
        sys.exit(adm_platform.adm_windows.supervise(int(sys.argv[1]), sys.argv[2:]))
    tty = sys.argv[2] == "--adm-pty"
    sys.exit(guard(int(sys.argv[1]), sys.argv[3 if tty else 2:], tty=tty))
