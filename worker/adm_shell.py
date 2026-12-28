"""Private local PTY broker. Session output and input stay in memory."""
import base64
import codecs
import contextlib
import errno
import json
import os
import pathlib
import re
import selectors
import shlex
import signal
import shutil
import socket
import struct
import subprocess
import sys
import time
import uuid
import urllib.parse
from collections import deque

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

import adm_platform  # First: on Windows it makes what follows.
import fcntl
import pty
import resource
import termios
import adm_cloud
import adm_files as files
import adm_keys as keys
import adm_permissions as permissions
import adm_regression
from adm_sandbox import PORTABLE_READ, SANDBOX, guarded, policy
from adm_store import ROOT, contained, database, integer, project_row, setting, put_setting

HERE = pathlib.Path(__file__).resolve()
MAX_REPLY = 2 * 1024 * 1024
MAX_SESSIONS = 12
LOG_LIMIT = 256 * 1024 * 1024
SOCKET = ROOT / "tty.sock"
SHELL = "/bin/zsh"
OWNER = ""  # The project of a tab that the owner opened. It is an ordinary shell of this Mac, and no AI sees it.
AIS = ("claude", "chatgpt")
CWD = re.compile(r"\x1b\]7;file://[^/\x07\x1b]*(/[^\x07\x1b]*)(?:\x07|\x1b\\)")  # The shell says where it is.
HISTORY_NAME = re.compile(r"[\w .()/-]{1,60}", re.ASCII)


def windows_shell():
    return adm_platform.adm_windows.system(r"WindowsPowerShell\v1.0\powershell.exe")


def enabled(host=False):
    if host:
        return True
    return sys.platform == "darwin" and all(os.access(path, os.X_OK) for path in (SANDBOX, SHELL))


def check(db, project, actor, host=False):
    if setting(db, "self_update_pending", None):
        raise ValueError("Finish the ADM update before using the terminal")
    if project == OWNER:
        if actor["source"] != "local" or not host:
            raise ValueError("Only the owner uses these tabs")
        return 0
    if host:
        import adm_host
        adm_host.require(db)
        if actor["source"] == "mcp" and "host_terminal" not in permissions.mcp_grants(db, project, actor) and actor.get("app") not in AIS:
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


APPLE_TOOLS = ("/Library/Developer/CommandLineTools/usr/bin", "/Applications/Xcode.app/Contents/Developer/usr/bin")


def isolated_environment(project, base, home):
    """Tools and public inputs only. No host network, Keychain IPC or ADB server socket comes with them."""
    tool_paths = set()
    for name, marker in (("ANDROID_HOME", "platform-tools/adb"), ("JAVA_HOME", "bin/javac")):
        if base.get(name):
            candidate = pathlib.Path(base[name]).resolve()
            if not candidate.is_relative_to(ROOT) and len(candidate.parts) >= 4 and os.access(candidate / marker, os.X_OK):
                tool_paths.add(candidate)
    tool_paths.add(ROOT / "toolchains" / "node")
    path = [part for part in base["PATH"].split(os.pathsep) if pathlib.Path(part).is_absolute()
            and any(pathlib.Path(part).resolve().is_relative_to(allowed) for allowed in map(pathlib.Path, (*PORTABLE_READ, *tool_paths)))]
    # Apple's git, make and clang in /usr/bin only look up the real ones, through Xcode files that stay closed here.
    path = [place for part in [*path, "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
            for place in ((*APPLE_TOOLS, part) if part == "/usr/bin" else (part,))]
    env = {name: value for name, value in base.items()
           if name in {"LANG", "LC_ALL", "USER", "LOGNAME"} or
           (name in {"ANDROID_HOME", "ANDROID_SDK_ROOT", "JAVA_HOME"} and pathlib.Path(value).resolve() in tool_paths)}
    env.update({name: value for name, value in project["env"].items() if name in project.get("public_inputs", {})})
    env.update(HOME=str(home), ZDOTDIR=str(home), TMPDIR=str(home), TERM="xterm-256color",
               PATH=os.pathsep.join(dict.fromkeys(path)),
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", PYTHONUNBUFFERED="1",
               GRADLE_USER_HOME=str(home / ".gradle"), HISTFILE=os.devnull)
    if env.get("ANDROID_HOME"):
        env["PATH"] += os.pathsep + str(pathlib.Path(env["ANDROID_HOME"]) / "platform-tools")
    return env, tool_paths


class Session:
    def __init__(self, project, actor, revision, data, base):
        # A tab of the full terminal keeps its number, folder and log when ADM or the Mac restarts.
        before = data.get("restore") or {}
        self.id, self.project, self.actor, self.revision = before.get("id") or uuid.uuid4().hex, project["id"], actor, revision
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
        self.full = self.host and data.get("full") is True
        self.owner = self.project == OWNER
        self.raw, self.place = self.owner, ""
        self.by = (data.get("restore") or {}).get("by") or (actor or {}).get("app") or ("" if (actor or {}).get("source") == "local" else "ai")
        if self.full and not self.owner:
            import adm_full
            self.raw = adm_full.opened()
        self.shell = data.get("shell")
        if self.host:
            if self.full:
                self.deadline, self.lifetime = float("inf"), 10 * 365 * 86400
                self.created = before.get("created", self.created)
                self.history.extend(before.get("history", []))
                self.receive_log(bool(before))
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
        env, tool_paths = isolated_environment(project, base, home)
        if self.protected and data.get("inject") is True:
            env.update(self.secrets)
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
            # Without control of its own terminal, and only that one, zsh takes a command and never runs it.
            sandbox += f'(allow file-ioctl (literal "{os.ttyname(slave)}"))\n'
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
        login = [windows_shell(), "-NoLogo"] if adm_platform.WINDOWS else [adm_host.shell(data.get("shell")), "-l", "-i"]
        if self.owner:
            argv = login
        elif self.full:
            import adm_chats
            import adm_full
            import adm_sandbox
            with database() as db:
                places = adm_full.folders(db, self.project)
            argv = adm_sandbox.full(login, places, adm_full.own(self.project), held=adm_chats.closed((self.actor or {}).get("by")), keys=self.raw)
            data = {**data, "cwd": data.get("cwd") or (str(places[0]) if places else None)}
        else:
            argv = guarded(login, simulators=True)
        self.protected, self.secrets, self.key_ids, self.redactions = False, {}, {}, []
        self.root, self.home = pathlib.Path("/"), None
        cwd = adm_host.directory(data.get("cwd"))
        self.cwd = str(cwd)
        # Apple's own zsh settings then report the folder after every command. They need no session files here.
        extra = {"TERM_PROGRAM": "Apple_Terminal", "SHELL_SESSIONS_DISABLE": "1"} if self.full else {}
        if adm_platform.WINDOWS:
            rows, columns = integer(data.get("rows", 24), 4, 160, "Terminal rows"), integer(data.get("columns", 100), 20, 400, "Terminal columns")
            self.process = adm_platform.adm_windows.Console(argv, cwd, adm_host.environment(data.get("env")), rows, columns)
            self.master, self.latch = self.process.master, os.open(os.devnull, os.O_RDONLY)
            return
        self.master, slave = pty.openpty()
        read, self.latch = os.pipe()
        try:
            resize(slave, data.get("rows", 24), data.get("columns", 100))
            self.process = subprocess.Popen(
                [sys.executable, str(HERE), "guard-host", str(read), str(self.lifetime),
                 *argv],
                cwd=cwd, env=adm_host.environment({**(data.get("env") or {}), **extra}), start_new_session=True, pass_fds=(read,),
                stdin=slave, stdout=slave, stderr=slave)
        except BaseException:
            os.close(self.latch)
            os.close(self.master)
            raise
        finally:
            os.close(slave)
            os.close(read)
        os.set_blocking(self.master, False)

    def log(self):
        return ROOT / "full-logs" / (self.id + ".log")

    def receive_log(self, restored):
        """Show the end of the earlier log, then keep adding to it."""
        self.log().parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.log().touch(mode=0o600)
        if restored:
            with self.log().open("rb") as stream:
                stream.seek(max(0, self.log().stat().st_size - self.output_limit // 2))
                text = stream.read().decode(errors="replace")
            self.show(text + f"\r\n[Reopened {time.strftime('%d %b %H:%M')}. Commands that were running have ended.]\r\n", False)

    def show(self, text, record=True):
        self.cursor += 1
        self.size += len(text.encode())
        self.output.append((self.cursor, text))
        while self.size > self.output_limit and self.output:
            self.size -= len(self.output.popleft()[1].encode())
        if self.full and record:
            with contextlib.suppress(OSError), self.log().open("a", errors="replace") as out:
                if out.tell() < LOG_LIMIT:  # A program that prints without end must not fill the disk.
                    out.write(files.PRIVATE_TEXT.sub("[REDACTED]", text) if self.raw else text)

    @staticmethod
    def validate_name(name):
        if not isinstance(name, str) or not HISTORY_NAME.fullmatch(name.strip()):
            raise ValueError("Use a session name of up to 60 letters, numbers or spaces")
        return name.strip()

    def summary(self):
        return {"id": self.id, "project": self.project, "name": self.name, "status": self.status,
                "cwd": self.cwd, "protected": self.protected, "created": self.created, "host": self.host, "full": self.full, "owner": self.owner,
                "by": self.by, "shell": self.shell,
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
        if not self.raw:
            text = files.PRIVATE_TEXT.sub("[REDACTED]", text)
        if self.full:
            self.place = (self.place + text)[-2000:]
            if (found := CWD.findall(self.place)) and (place := urllib.parse.unquote(found[-1])) != self.cwd:
                self.cwd = place
                self.save()
        if text:
            self.show(text)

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
                kept = {row["key"].rsplit(":", 1)[1] for row in db.execute("SELECT key FROM settings WHERE key LIKE 'shell_receipt:%'")}
                for old in (ROOT / "full-logs").glob("*.log"):
                    if old.stem not in kept:
                        old.unlink(missing_ok=True)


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


def may_see(actor, row):
    """No AI sees the owner's own tabs, and unknown programs none of the full terminal."""
    return actor["source"] == "local" or not (row.get("owner") or row.get("protected") or row.get("full") and actor.get("app") not in AIS)


def restore(sessions, watch, actor, current, revision, identifier):
    """Reopen a full terminal tab that ended with ADM or the Mac, not one that somebody closed."""
    with database() as db:
        row = setting(db, f"shell_receipt:{current['id']}:{identifier}", None)
        if not row or not row.get("full") or row["status"] not in ("running", "interrupted", "revoked") or not may_see(actor, row):
            return None
        if not row.get("owner"):
            import adm_full
            adm_full.require(db)
    place = row["cwd"] if os.path.isdir(row["cwd"]) else None
    session = Session(current, actor, revision, {"host": True, "full": True, "name": row["name"], "cwd": place, "shell": row.get("shell"), "restore": row}, None)
    sessions[session.id] = session
    watch.register(session.master, selectors.EVENT_READ, session)
    session.save()
    return session


def handle(sessions, watch, actor, action, data):
    project = data["project"]
    host = data.get("host") is True
    with database() as db:
        revision = check(db, project, actor, host)
        current = {"id": OWNER, "revision": 0} if project == OWNER else project_row(db, project)
        if data.get("full") is True and project != OWNER:
            import adm_full
            adm_full.require(db)
        if action == "list":
            receipts = {row["id"]: row for row in
                        (json.loads(r["value"]) for r in db.execute("SELECT value FROM settings WHERE key LIKE ?",
                                                                  ("shell_receipt:%" if project == OWNER else "shell_receipt:" + project + ":%",)))}
    if action == "list":
        for item in receipts.values():
            if item["status"] == "running":
                item["status"] = "interrupted"
        for session in sessions.values():
            if project == OWNER or session.project == project and session.host == host:
                receipts[session.id] = session.summary()
        if project == OWNER:  # Everything that is open on this Mac, for the owner's page. A tab that ended with ADM opens again when it is read.
            import adm_full
            on = adm_full.enabled()
            return sorted((item for item in receipts.values() if item["status"] == "running" or item["status"] == "interrupted"
                           and item.get("full") and (item.get("owner") or on)), key=lambda row: row["created"])
        return sorted((item for item in receipts.values() if item.get("host", False) == host and may_see(actor, item)),
                      key=lambda row: row["created"], reverse=True)
    if action == "open" and host:
        data = {name: value for name, value in data.items() if name != "restore"}
        if not may_see(actor, data):
            raise ValueError("Only Claude, ChatGPT and the owner can open a tab of the full terminal")
        running = [item for item in sessions.values() if item.status == "running" and item.owner == (project == OWNER)]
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
    if host and isinstance(data.get("id"), str) and (session is None or session.full and session.status in ("interrupted", "revoked")):
        session = restore(sessions, watch, actor, current, revision, data["id"])
    if not session or session.project != project or session.host != host or not may_see(actor, session.summary()):
        raise ValueError("The terminal session is unavailable to this connection")
    with database() as db:
        check(db, project, session.actor, host)
        if session.full and not session.owner:
            import adm_full
            adm_full.require(db)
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
        if not isinstance(command, str) or any(ord(c) < 32 for c in command) or not session.raw and files.PRIVATE_TEXT.search(command):
            raise ValueError("Use a single command and protected input for credentials")
        write(session.master, command + "\n")
        if not session.protected:
            session.history.append(files.PRIVATE_TEXT.sub("[REDACTED]", command))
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
    with (ROOT / "tty.lock").open("a") as lock, adm_platform.local_socket() as server, selectors.DefaultSelector() as watch:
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
                        if session.owner:
                            continue
                        status = None
                        try:
                            with database() as db:
                                revision = check(db, session.project, session.actor, session.host)
                                if session.full:
                                    import adm_full
                                    adm_full.require(db)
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
    if host and data.get("full") is True and action == "open" and data["project"] != OWNER and sys.platform == "darwin":
        import adm_full
        import adm_sandbox
        adm_sandbox.require("open" if adm_full.opened() else "full")  # The first proof after an update takes seconds. The broker must not wait for it.
    if len(os.fsencode(SOCKET)) > 103:
        raise ValueError("ADM data directory is too long for the local terminal socket")
    payload = json.dumps({"action": action, "data": data, "actor": actor}).encode() + b"\n"
    if len(payload) > 65536:
        raise ValueError("Terminal input exceeds the request limit")
    child = None
    for _ in range(30):
        with adm_platform.local_socket() as client:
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
