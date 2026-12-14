"""Private local PTY broker. Session output and input stay in memory."""
import base64
import codecs
import contextlib
import errno
import fcntl
import json
import os
import pathlib
import pty
import re
import resource
import selectors
import shlex
import signal
import shutil
import socket
import struct
import subprocess
import sys
import termios
import time
import uuid
import urllib.parse
from collections import deque

import adm_cloud
import adm_files as files
import adm_keys as keys
import adm_permissions as permissions
import adm_regression
from adm_store import ROOT, contained, database, integer, project_row, setting, put_setting

HERE = pathlib.Path(__file__).resolve()
MAX_REPLY = 2 * 1024 * 1024
MAX_SESSIONS = 12
SOCKET = ROOT / "tty.sock"
SHELL = "/bin/zsh"
SANDBOX = "/usr/bin/sandbox-exec"
PORTABLE_READ = ("/System", "/usr/bin", "/bin", "/usr/lib", "/usr/libexec", "/usr/share",
                 "/opt/homebrew", "/usr/local/bin", "/usr/local/lib", "/usr/local/Cellar", "/usr/local/opt",
                 "/Library/Java/JavaVirtualMachines", "/Library/Developer/CommandLineTools",
                 "/Applications/Xcode.app/Contents/Developer", "/private/etc")
PRIVATE_NAME = r"/(\.env[^/]*|\.npmrc|\.netrc|\.git-credentials|id_(rsa|ed25519)|[^/]+\.(p12|pem|jks|keystore))$"
HISTORY_NAME = re.compile(r"[\w .()/-]{1,60}", re.ASCII)


def enabled(host=False):
    if host:
        return True
    return sys.platform == "darwin" and all(os.access(path, os.X_OK) for path in (SANDBOX, SHELL))


def path_rule(path):
    return "(subpath " + json.dumps(str(path)) + ")"


def policy(root, home, tool_paths, write_project=True):
    readable = " ".join(path_rule(p) for p in (*PORTABLE_READ, *tool_paths, root, home))
    writable = " ".join(map(path_rule, (root, home) if write_project else (home,)))
    devices = ' '.join(f'(literal "/dev/{name}")' for name in ("null", "tty", "random", "urandom", "zero"))
    return f"""(version 1)
(deny default)
(allow process-fork)
(allow process-exec {readable})
(allow sysctl-read)
(allow file-read-metadata)
; macOS executable startup reads the root directory itself; never its descendants.
(allow file-read-data (literal "/"))
(allow file-read-data {readable} {devices})
(allow file-map-executable {readable})
(allow file-write* {writable} (literal "/dev/null") (literal "/dev/tty"))
(deny file-read-data file-map-executable file-write* (regex #"{PRIVATE_NAME}"))
(allow mach-lookup (global-name "com.apple.system.logger") (global-name "com.apple.system.notification_center"))
(allow process-info* (target self))
(allow signal (target self))
"""


def check(db, project, actor, host=False):
    if setting(db, "self_update_pending", None):
        raise ValueError("Finish the ADM update before using the terminal")
    if host:
        import adm_host
        adm_host.require(db)
        if actor["source"] == "mcp" and "host_terminal" not in permissions.mcp_grants(db, project, actor):
            raise ValueError("Grant host_terminal to this project in local ADM permissions")
        return permissions.development(db, project)["revision"]
    return permissions.terminal_identity(db, project, actor["source"], actor.get("profile"), actor.get("legacy", ()))


def resize(fd, rows, columns):
    rows = integer(rows, 4, 160, "Terminal rows")
    columns = integer(columns, 20, 400, "Terminal columns")
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))


def write(fd, data):
    if not isinstance(data, str) or not data or len(data.encode()) > 8192 or "\0" in data:
        raise ValueError("Terminal input must be 1–8192 bytes")
    raw = data.encode()
    if not selectors_writable(fd):
        raise ValueError("The terminal input buffer is busy")
    if os.write(fd, raw) != len(raw):
        raise ValueError("Only part of the input was accepted")


def selectors_writable(fd):
    with selectors.DefaultSelector() as watch:
        watch.register(fd, selectors.EVENT_WRITE)
        return bool(watch.select(0.25))


class Session:
    def __init__(self, project, actor, revision, data, base):
        self.id, self.project, self.actor, self.revision = uuid.uuid4().hex, project["id"], actor, revision
        self.project_revision = project["revision"]
        self.protected = data.get("protected") is True
        self.name = self.validate_name(data.get("name", "Project shell"))
        self.created = self.touched = time.time()
        self.lifetime = integer(data.get("seconds", 7200), 60, 86400 if data.get("host") is True else 21600, "Session lifetime")
        self.output_limit = integer(data.get("output_kib", 384), 32, 512, "Terminal scrollback") * 1024
        self.deadline = time.monotonic() + self.lifetime
        self.status, self.exit_code, self.command_exit = "running", None, None
        self.cursor, self.size, self.output = 0, 0, deque()
        self.history = deque(maxlen=100)
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.pending = ""
        self.secret_tail = ""
        self.host = data.get("host") is True
        if self.host:
            self.open_host(data)
            return
        self.root = root = files.verified_workspace(self.project)[0]
        import adm_sources as sources
        if sources.managed(project):
            with database() as db:
                sources.pinned(db, project, files.source(db, self.project).get("sha"), execute=True)
        cwd = contained(root, data.get("cwd") or project["directory"])
        if not cwd.is_dir():
            raise ValueError("Select a directory inside the development checkout")
        self.cwd = str(cwd.relative_to(root))
        self.secrets = {}
        self.key_ids = {}
        if self.protected:
            if actor["source"] != "local":
                raise ValueError("Open a protected terminal in the local desktop")
            with database() as db:
                entries = [row for row in keys.assigned(db, self.project, "development")
                           if row["terminal"] and row["target_environment"] == "development"]
                for row in entries:
                    self.secrets[row["name"]] = keys.working_value(row)
                    self.key_ids[row["name"]] = (row["id"], row["slot"])
        self.redactions = sorted({variant for secret in self.secrets.values() for variant in
                                  (secret, urllib.parse.quote(secret, safe=""), base64.b64encode(secret.encode()).decode(),
                                   *secret.splitlines()) if variant}, key=len, reverse=True)
        home = ROOT / "terminal-home" / self.project / self.id
        if home.resolve() != home:
            raise ValueError("Invalid terminal home")
        home.mkdir(mode=0o700, parents=True)
        self.home = home
        zshenv = home / ".zshenv"
        # Suppress disk history and disable job-control process groups. The private
        # readiness/exit marker is for UI telemetry, never used as build evidence.
        zshenv.write_text(
            "unsetopt RCS GLOBAL_RCS MONITOR\n"
            "unset HISTFILE\nSAVEHIST=0\nHISTSIZE=100\n"
            "typeset -ga precmd_functions\n"
            f"function _adm_status() {{ printf '\\033]697;{self.id};%s\\007' \"$?\"; }}\n"
            "precmd_functions+=(_adm_status)\n"
            "PROMPT='%~ %# '\n"
        )
        tool_paths = set()
        for name, marker in (("ANDROID_HOME", "platform-tools/adb"), ("JAVA_HOME", "bin/javac")):
            if base.get(name):
                candidate = pathlib.Path(base[name]).resolve()
                if not candidate.is_relative_to(ROOT) and len(candidate.parts) >= 4 and os.access(candidate / marker, os.X_OK):
                    tool_paths.add(candidate)
        managed = ROOT / "toolchains" / "node"
        tool_paths.add(managed)
        path = [part for part in base["PATH"].split(os.pathsep) if pathlib.Path(part).is_absolute()
                and any(pathlib.Path(part).resolve().is_relative_to(allowed) for allowed in map(pathlib.Path, (*PORTABLE_READ, *tool_paths)))]
        env = {name: value for name, value in base.items()
               if name in {"LANG", "LC_ALL", "USER", "LOGNAME"} or
               (name in {"ANDROID_HOME", "ANDROID_SDK_ROOT", "JAVA_HOME"} and pathlib.Path(value).resolve() in tool_paths)}
        env.update({name: value for name, value in project["env"].items()
                    if name in {name for name in project.get("public_inputs", {})}})
        env.update(HOME=str(home), ZDOTDIR=str(home), TMPDIR=str(home), TERM="xterm-256color",
                   PATH=os.pathsep.join(dict.fromkeys(path + ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"])),
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", PYTHONUNBUFFERED="1",
                   GRADLE_USER_HOME=str(home / ".gradle"), HISTFILE=os.devnull)
        if self.protected and data.get("inject") is True:
            env.update(self.secrets)
        # Isolate private file use and local toolchains from other ADM projects.
        # Never grant host network, Keychain IPC, or the ADB server socket.
        sdk = env.get("ANDROID_HOME")
        if sdk:
            env["PATH"] += os.pathsep + str(pathlib.Path(sdk) / "platform-tools")
        sandbox = policy(root, home, tool_paths, write_project=not self.protected)
        try:
            check = subprocess.run([SANDBOX, "-p", sandbox, "/usr/bin/true"], cwd=cwd, env=env,
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
            if check.returncode:
                raise ValueError("The macOS project sandbox could not initialize")
        except (OSError, subprocess.TimeoutExpired):
            shutil.rmtree(home)
            raise ValueError("The macOS project sandbox runtime is unavailable") from None
        except BaseException:
            shutil.rmtree(home)
            raise
        self.master, slave = pty.openpty()
        read, self.latch = os.pipe()
        try:
            resize(slave, data.get("rows", 24), data.get("columns", 100))
            self.process = subprocess.Popen(
                [sys.executable, str(HERE), "guard", str(read), str(self.lifetime),
                 SANDBOX, "-p", sandbox, SHELL, "-d", "-i"],
                cwd=cwd, env=env, start_new_session=True, pass_fds=(read,), stdin=slave, stdout=slave, stderr=slave,
            )
        except BaseException:
            os.close(self.latch)
            os.close(self.master)
            shutil.rmtree(home)
            raise
        finally:
            os.close(slave)
            os.close(read)
        os.set_blocking(self.master, False)

    def open_host(self, data):
        """Owner login shell on the host: real HOME and toolchains, no project sandbox."""
        import adm_host
        self.protected, self.secrets, self.key_ids, self.redactions = False, {}, {}, []
        self.root, self.home = pathlib.Path("/"), None
        cwd = adm_host.directory(data.get("cwd"))
        self.cwd = str(cwd)
        self.master, slave = pty.openpty()
        read, self.latch = os.pipe()
        try:
            resize(slave, data.get("rows", 24), data.get("columns", 100))
            self.process = subprocess.Popen(
                [sys.executable, str(HERE), "guard-host", str(read), str(self.lifetime),
                 adm_host.shell(data.get("shell")), "-l", "-i"],
                cwd=cwd, env=adm_host.environment(data.get("env")), start_new_session=True, pass_fds=(read,),
                stdin=slave, stdout=slave, stderr=slave)
        except BaseException:
            os.close(self.latch)
            os.close(self.master)
            raise
        finally:
            os.close(slave)
            os.close(read)
        os.set_blocking(self.master, False)

    @staticmethod
    def validate_name(name):
        if not isinstance(name, str) or not HISTORY_NAME.fullmatch(name.strip()):
            raise ValueError("Use a session name of up to 60 letters, numbers or spaces")
        return name.strip()

    def summary(self):
        return {"id": self.id, "project": self.project, "name": self.name, "status": self.status,
                "cwd": self.cwd, "protected": self.protected, "created": self.created, "host": self.host,
                "exit_code": self.exit_code, "command_exit": self.command_exit,
                "command_count": len(self.history)}

    def receive(self, chunk):
        self.pending += self.decoder.decode(chunk)
        marker = f"\x1b]697;{self.id};"
        pieces = self.pending.split(marker)
        text = pieces[0]
        self.pending = ""
        for piece in pieces[1:]:
            if "\x07" not in piece:
                if len(piece) < 8:
                    self.pending = marker + piece
                continue
            code, remaining = piece.split("\x07", 1)
            if code.isdecimal() and len(code) <= 3:
                self.command_exit = int(code)
            text += remaining
        if not self.pending:
            for length in range(min(len(marker) - 1, len(text)), 0, -1):
                if text.endswith(marker[:length]):
                    self.pending, text = text[-length:], text[:-length]
                    break
        text = self.secret_tail + text
        self.secret_tail = ""
        for secret in self.redactions:
            text = text.replace(secret, "[REDACTED]")
        # Do not emit an incomplete suffix that might be a credential split
        # between adjacent PTY reads.
        boundary = len(text)
        for secret in self.redactions:
            position = text.find(secret[0], max(0, len(text) - len(secret) + 1))
            while 0 <= position < boundary:
                if secret.startswith(text[position:]):
                    boundary = position
                    break
                position = text.find(secret[0], position + 1)
        self.secret_tail, text = text[boundary:], text[:boundary]
        text = files.PRIVATE_TEXT.sub("[REDACTED]", text)
        if text:
            self.cursor += 1
            self.size += len(text.encode())
            self.output.append((self.cursor, text))
            while self.size > self.output_limit and self.output:
                self.size -= len(self.output.popleft()[1].encode())

    def close(self, status):
        if self.status != "running":
            return
        self.status = status
        from adm_process import signal_group
        try:
            # Notify the guard and release the controlling terminal before waiting.
            os.close(self.latch)
            os.close(self.master)
            try:
                self.exit_code = self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    signal_group(self.process, signal.SIGKILL)
                finally:
                    # Reap our direct child even if group termination stalls.
                    self.process.kill()
                    self.exit_code = self.process.wait(timeout=5)
            else:
                signal_group(self.process, signal.SIGKILL)
        finally:
            self.secrets.clear()
            self.key_ids.clear()
            self.redactions.clear()
            self.secret_tail = ""
            if self.home:
                shutil.rmtree(self.home, ignore_errors=True)
            self.save()

    def save(self):
        with database() as db:
            if not self.protected:
                receipt = {**self.summary(), **({"history": list(self.history)} if self.host else {})}
                put_setting(db, "shell_receipt:" + self.project + ":" + self.id, receipt)
                db.execute("""DELETE FROM settings WHERE key LIKE ? AND key NOT IN
                    (SELECT key FROM settings WHERE key LIKE ? ORDER BY json_extract(value,'$.created') DESC LIMIT 30)""",
                           ("shell_receipt:" + self.project + ":%",) * 2)


def guard(latch, lifetime, argv, host=False):
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    # Keep Ctrl-C/QUIT available to the shell and foreground children.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGQUIT, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if not host:
        resource.setrlimit(resource.RLIMIT_FSIZE, (2**30, 2**30))
    resource.setrlimit(resource.RLIMIT_CPU, (lifetime, lifetime))
    def reset():
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.signal(signal.SIGQUIT, signal.SIG_DFL)
    child = subprocess.Popen(argv, preexec_fn=reset)
    with selectors.DefaultSelector() as watch:
        watch.register(latch, selectors.EVENT_READ)
        while child.poll() is None:
            if watch.select(0.1):
                # Stop the direct child even if it created a foreground group.
                try:
                    child.kill()
                    child.wait(timeout=1)
                finally:
                    os.killpg(os.getpgrp(), signal.SIGKILL)
    return child.returncode if child.returncode >= 0 else 128 - child.returncode


def handle(sessions, watch, actor, action, data):
    project = data["project"]
    host = data.get("host") is True
    with database() as db:
        revision = check(db, project, actor, host)
        current = project_row(db, project)
        if action == "list":
            receipts = {row["id"]: row for row in
                        (json.loads(r["value"]) for r in db.execute("SELECT value FROM settings WHERE key LIKE ?",
                                                                  ("shell_receipt:" + project + ":%",)))}
    if action == "list":
        for item in receipts.values():
            if item["status"] == "running":
                item["status"] = "interrupted"
        for session in sessions.values():
            if session.project == project and session.host == host and (actor["source"] == "local" or not session.protected):
                receipts[session.id] = session.summary()
        return sorted((item for item in receipts.values() if item.get("host", False) == host),
                      key=lambda row: row["created"], reverse=True)
    if action == "open" and host:
        running = [item for item in sessions.values() if item.status == "running"]
        if len(running) >= MAX_SESSIONS:
            raise ValueError("Close an existing terminal session before opening another")
        session = Session(current, actor, revision, data, None)
        sessions[session.id] = session
        watch.register(session.master, selectors.EVENT_READ, session)
        session.save()
        return session.summary()
    if action == "open":
        adm_regression.require_terminal_unlocked(project)
        adm_cloud.require_terminal_coordination_disabled(project)
        running = [item for item in sessions.values() if item.status == "running"]
        if len(running) >= MAX_SESSIONS or sum(item.project == project for item in running) >= 5:
            raise ValueError("Close an existing terminal session before opening another")
        from adm_worker import project_environment
        session = Session(current, actor, revision, data, project_environment(current))
        sessions[session.id] = session
        watch.register(session.master, selectors.EVENT_READ, session)
        session.save()
        return session.summary()
    session = sessions.get(data.get("id"))
    if not session or session.project != project or session.host != host or (actor["source"] == "mcp" and session.protected):
        raise ValueError("The terminal session is unavailable to this connection")
    with database() as db:
        check(db, project, session.actor, host)
    if action == "read":
        after = integer(data.get("after", 0), 0, 2**53 - 1, "Output cursor")
        return {**session.summary(), "cursor": session.cursor,
                "truncated": bool(session.output and after < session.output[0][0] - 1),
                "output": "".join(text for cursor, text in session.output if cursor > after),
                "history": list(session.history)}
    if session.status != "running" or session.revision != revision:
        raise ValueError("Open a new session with the current authorization")
    if action in {"input", "command", "cwd", "protected_input"} and not host:
        adm_regression.require_terminal_unlocked(project)
        adm_cloud.require_terminal_coordination_disabled(project)
    if action == "input":
        # Interactive passwords go through the protected field when the program disables echo.
        value = data["text"]
        if not isinstance(value, str):
            raise ValueError("Send terminal input as text")
        if not termios.tcgetattr(session.master)[3] & termios.ECHO and any(c.isprintable() for c in value):
            # Full-screen applications also disable echo, so use normal input on unprotected shells.
            if session.protected:
                raise ValueError("Use protected input for this no-echo prompt")
        write(session.master, value)
    elif action in {"command", "cwd"}:
        if action == "cwd" and host:
            import adm_host
            target = adm_host.directory(data["cwd"])
            command = "cd -- " + shlex.quote(str(target))
            session.cwd = str(target)
        elif action == "cwd":
            target = contained(session.root, data["cwd"])
            if not target.is_dir():
                raise ValueError("Select a directory inside the development checkout")
            command = "cd -- " + shlex.quote(str(target))
            session.cwd = str(target.relative_to(session.root))
        else:
            command = data["text"]
        if not isinstance(command, str) or any(ord(c) < 32 for c in command) or files.PRIVATE_TEXT.search(command):
            raise ValueError("Use a single command and protected input for credentials")
        write(session.master, command + "\n")
        if not session.protected:
            session.history.append(command)
    elif action == "protected_input":
        if not session.protected or actor["source"] != "local" or termios.tcgetattr(session.master)[3] & termios.ECHO:
            raise ValueError("Wait for a non-echoing prompt in the protected local terminal")
        value = session.secrets.get(data.get("name"))
        if not value or "\n" in value or "\r" in value:
            raise ValueError("Select a single-line development credential approved for this terminal")
        write(session.master, value + "\n")
    elif action == "rename":
        session.name = session.validate_name(data["name"])
        session.save()
    elif action == "resize":
        resize(session.master, data["rows"], data["columns"])
    elif action == "interrupt":
        write(session.master, "\x03")
    elif action == "close":
        watch.unregister(session.master)
        session.close("cancelled")
    else:
        raise ValueError("Unsupported terminal operation")
    session.touched = time.time()
    return session.summary()


def serve():
    from adm_worker import START_WORKER_VERSION, bundle_version
    with database() as db:
        if setting(db, "self_update_pending", None) or bundle_version() != START_WORKER_VERSION:
            return
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.umask(0o077)
    with (ROOT / "tty.lock").open("a") as lock, socket.socket(socket.AF_UNIX) as server, selectors.DefaultSelector() as watch:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        SOCKET.unlink(missing_ok=True)
        server.bind(str(SOCKET))
        server.listen(16)
        watch.register(server, selectors.EVENT_READ)
        sessions = {}
        last_check = last_request = time.monotonic()
        try:
            while True:
                for event, _ in watch.select(0.15):
                    session = event.data
                    if session is None:
                        client, _ = server.accept()
                        with client:
                            client.settimeout(2)
                            try:
                                with client.makefile("rb") as stream:
                                    raw = stream.readline(65537)
                                if not raw or len(raw) > 65536:
                                    raise ValueError("Invalid terminal request length")
                                request = json.loads(raw)
                                result = {"ok": handle(sessions, watch, request["actor"], request["action"], request["data"])}
                            except (ValueError, OSError, KeyError, TypeError) as error:
                                result = {"error": str(error) if isinstance(error, ValueError) else "Terminal operation failed"}
                            with contextlib.suppress(OSError):
                                client.sendall(json.dumps(result).encode() + b"\n")
                        last_request = time.monotonic()
                        continue
                    try:
                        chunk = os.read(event.fd, 16384)
                    except BlockingIOError:
                        continue
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        chunk = b""
                    if chunk:
                        session.receive(chunk)
                    else:
                        watch.unregister(session.master)
                        session.close("exited")
                now = time.monotonic()
                if now - last_check >= 1:
                    last_check = now
                    with database() as db:
                        if setting(db, "self_update_pending", None) or bundle_version() != START_WORKER_VERSION:
                            return
                    for session in list(sessions.values()):
                        if session.status != "running":
                            if time.time() - session.touched > 900:
                                sessions.pop(session.id)
                            continue
                        status = None
                        try:
                            with database() as db:
                                revision = check(db, session.project, session.actor, session.host)
                                project = project_row(db, session.project)
                                current_keys = {r["name"]: (r["id"], r["slot"]) for r in
                                                keys.assigned(db, session.project, "development") if r["terminal"]
                                                and (not r["expires"] or r["expires"] > time.time())}
                            if not session.host:
                                adm_regression.require_terminal_unlocked(session.project)
                                adm_cloud.require_terminal_coordination_disabled(session.project)
                            if (revision != session.revision or not session.host and project["revision"] != session.project_revision or
                                    (session.protected and current_keys != session.key_ids)):
                                status = "revoked"
                        except ValueError:
                            status = "revoked"
                        if status is None and now >= session.deadline:
                            status = "timed_out"
                        if status:
                            watch.unregister(session.master)
                            session.close(status)
                    if not sessions and now - last_request > 60:
                        return
        finally:
            for session in sessions.values():
                session.close("interrupted")
            SOCKET.unlink(missing_ok=True)


def request(action, data, actor=None):
    actor = actor or {"source": "local"}
    host = data.get("host") is True
    with database() as db:
        check(db, data["project"], actor, host)
    if not enabled(host):
        if action == "list":
            return []
        raise ValueError("Interactive terminals require macOS with the ADM sandbox runtime available")
    if len(os.fsencode(SOCKET)) > 103:
        raise ValueError("ADM data directory is too long for the local terminal socket")
    payload = json.dumps({"action": action, "data": data, "actor": actor}).encode() + b"\n"
    if len(payload) > 65536:
        raise ValueError("Terminal input exceeds the request limit")
    child = None
    for _ in range(30):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(10)
            try:
                client.connect(str(SOCKET))
            except (FileNotFoundError, ConnectionRefusedError):
                if child is None:
                    child = subprocess.Popen([sys.executable, str(HERE), "serve"], stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             start_new_session=True, close_fds=True)
                time.sleep(0.05)
                continue
            client.sendall(payload)
            with client.makefile("rb") as stream:
                raw = stream.readline(MAX_REPLY + 1)
            if not raw or len(raw) > MAX_REPLY:
                raise ValueError("Terminal broker response exceeds its limit or is unavailable")
            response = json.loads(raw)
            if "error" in response:
                raise ValueError(response["error"])
            return response["ok"]
    raise ValueError("The local terminal broker could not start")


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        serve()
    else:
        sys.exit(guard(int(sys.argv[2]), int(sys.argv[3]), sys.argv[4:], host=sys.argv[1] == "guard-host"))
