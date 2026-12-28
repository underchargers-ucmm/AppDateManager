"""Visible native macOS Terminal.app sessions driven through Apple Events.

Each ADM session is a Terminal tab running the owner's login zsh under script(1), so the owner sees everything and
ADM reads the same output from the recording. zsh hooks emit invisible OSC 697 markers with the command sequence
and exit status. A command the owner types (anything ADM did not send) switches the session to owner control and
pauses AI input until the owner releases it."""
import contextlib
import json
import os
import pathlib
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid

import adm_platform  # First: on Windows it makes what follows.
import fcntl
import adm_store as store
from adm_sandbox import SANDBOX, guard_profile, require, trusted
from adm_store import ROOT

TERMINAL_APP = pathlib.Path("/System/Applications/Utilities/Terminal.app")
SESSION_ID = re.compile(r"[a-f0-9]{16}")
MARKER = re.compile(rb"\x1b\]697;([a-f0-9]{16});(start|done);(\d+)(?:;(\d+))?\x07")
ANSI = re.compile(r"\x1b\][^\x07]*\x07|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][0-9A-B]|\x1b[=>]|[\r\x0e\x0f]")
MAX_OUTPUT = 256 * 1024
KEEP = 14 * 86400  # Seconds that the log of an ended session stays.

ZSHRC = r'''[[ -f "$HOME/.zshrc" ]] && ZDOTDIR="$HOME" source "$HOME/.zshrc"
_adm_n=0
unset HISTFILE  # it would be in the session folder, which this shell cannot write
unsetopt PROMPT_SP  # its partial-line marker would land inside captured command output
_adm_precmd() { local c=$?; _adm_n=$((_adm_n+1)); printf '\e]697;%s;done;%d;%d\a' "$ADM_SESSION" $_adm_n $c; }
_adm_preexec() {
  local e=""; [[ -f "$ADM_DIR/expect" ]] && e="$(<"$ADM_DIR/expect")"; rm -f "$ADM_DIR/expect"
  [[ "$1" == "$e" ]] || : >| "$ADM_DIR/takeover"
  printf '\e]697;%s;start;%d\a' "$ADM_SESSION" $_adm_n
}
# First in line so $? is still the command's status when the owner's own hooks run.
precmd_functions=(_adm_precmd $precmd_functions); preexec_functions=(_adm_preexec $preexec_functions)
adm-takeover() { : >| "$ADM_DIR/takeover"; print "ADM: owner control. AI input is paused."; }
adm-release() { rm -f "$ADM_DIR/takeover"; print "ADM: AI input allowed again."; }
print -r -- $$ $TTY >| "$ADM_DIR/pid"
print "ADM session $ADM_SESSION. AI input pauses as soon as you type a command; run adm-release to hand back."
export ZDOTDIR="$HOME"
'''


class AppleTerminal:
    """Terminal.app through osascript. Every call is a supported Apple Event, except new tabs (System Events)."""

    def osa(self, script, timeout=30):
        result = subprocess.run(["/usr/bin/osascript", "-e", script], capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            error = result.stderr.strip()
            # Accessibility first: "not allowed assistive access" and "not allowed to send keystrokes" are not about Automation.
            if any(sign in error.lower() for sign in ("-1719", "-25211", "(1002)", "assistive", "keystroke")):
                raise PermissionError("macOS Accessibility permission is not granted to the program that runs ADM's MCP server. Only a new tab needs it. "
                                      "The owner allows it in System Settings → Privacy & Security → Accessibility.")
            if "-1743" in error or "not allowed" in error.lower():
                raise PermissionError("macOS Automation permission for Terminal and System Events is not granted to ADM's MCP process. "
                                      "Allow it in System Settings → Privacy & Security → Automation.")
            raise ValueError("Terminal did not accept the request: " + error[-300:])
        return result.stdout.strip()

    @staticmethod
    def quote(text):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def launch_command(self, folder, session, cwd):
        # Apple's own session files would go to the session folder, which the shell cannot write, and their errors into the output.
        env = f"ZDOTDIR={shlex.quote(str(folder))} SHELL_SESSIONS_DISABLE=1 ADM_SESSION={session} ADM_DIR={shlex.quote(str(folder))}"
        return (f"cd -- {shlex.quote(str(cwd))} && exec /usr/bin/env {env} "
                # BSD script flushes its log only every 30 s by default; -t 0 writes each event so readiness and output are live.
                f"/usr/bin/script -q -t 0 {shlex.quote(str(folder / 'session.log'))} "
                f"{SANDBOX} -f {shlex.quote(str(folder / 'profile.sb'))} /bin/zsh -l -i")

    def tab(self, tty):
        """The live tab. A window whose program ended keeps its old tty, and macOS gives that number to a new tab."""
        return (f'set found to missing value\nrepeat with w in windows\nrepeat with t in tabs of w\n'
                f'if tty of t is {self.quote(tty)} and (count (get processes of t)) > 0 then\nset found to t\nset win to w\nend if\nend repeat\nend repeat\n'
                f'if found is missing value then error "ADM session tab is closed"\n')

    def new_window(self, command, title):
        out = self.osa(f'tell application "Terminal"\nactivate\nset t to do script {self.quote(command)}\n'
                       f'set custom title of t to {self.quote(title)}\nset title displays custom title of t to true\n'
                       f'delay 0.3\nreturn (tty of t) & "|" & (id of front window)\nend tell')
        tty, window = out.split("|")
        return tty, int(window)

    def new_tab(self, beside, command, title):
        """Open a tab next to a live tab, found by its tty: a window id can outlive its window. Nothing is typed unless the tab is really new."""
        out = self.osa(f'tell application "Terminal"\nactivate\n{self.tab(beside)}set index of win to 1\nset oldTabs to tty of every tab of win\nend tell\n'
                       f'tell application "System Events"\nset frontmost of process "Terminal" to true\nkeystroke "t" using command down\nend tell\n'
                       f'tell application "Terminal"\nrepeat 20 times\ndelay 0.2\nset fresh to selected tab of front window\n'
                       f'if (tty of fresh) is not in oldTabs then exit repeat\nend repeat\n'
                       f'if (tty of fresh) is in oldTabs then error "ADM could not open a new tab"\n'
                       f'set t to do script {self.quote(command)} in fresh\n'
                       f'set custom title of t to {self.quote(title)}\nset title displays custom title of t to true\n'
                       f'return (tty of t) & "|" & (id of front window)\nend tell')
        tty, window = out.split("|")
        return tty, int(window)

    def send(self, tty, text):
        self.osa(f'tell application "Terminal"\n{self.tab(tty)}do script {self.quote(text)} in found\nend tell')

    def rename(self, tty, title):
        self.osa(f'tell application "Terminal"\n{self.tab(tty)}set custom title of found to {self.quote(title)}\nend tell')

    def focus(self, tty):
        self.osa(f'tell application "Terminal"\nactivate\n{self.tab(tty)}set index of win to 1\nset selected of found to true\nend tell')

    def bounds(self, tty, bounds):
        values = ",".join(str(int(v)) for v in bounds)
        self.osa(f'tell application "Terminal"\n{self.tab(tty)}set bounds of win to {{{values}}}\nend tell')

    def close(self, window):
        """Close the window only when this ADM tab is its only tab; never touches other tabs or windows."""
        return self.osa(f'tell application "Terminal"\nset win to window id {int(window)}\nif (count tabs of win) is 1 then\n'
                        f'close win saving no\nreturn "closed"\nend if\nreturn "tab_left"\nend tell')

    def window_id(self, tty):
        return int(self.osa(f'tell application "Terminal"\n{self.tab(tty)}return id of win\nend tell'))

    def capture(self, window, path):
        shot = subprocess.run(["/usr/sbin/screencapture", "-x", "-o", "-l", str(int(window)), str(path)], capture_output=True, timeout=20)
        if shot.returncode:
            raise ValueError("macOS did not give a picture of the window. The owner allows it in System Settings → Privacy & Security → "
                             "Screen Recording. Reading the Terminal's text works without it.")

    def diagnostics(self):
        result = {"platform": sys.platform, "terminal_app": TERMINAL_APP.is_dir(), "automation": "unknown",
                  "accessibility": "unknown", "screen_recording": "verified on first screenshot"}
        if sys.platform != "darwin":
            result["automation"] = result["accessibility"] = "unavailable"
            return result
        try:
            self.osa('tell application "Terminal" to count windows')
            result["automation"] = "granted"
        except PermissionError:
            result["automation"] = "denied"
        except (ValueError, OSError, subprocess.TimeoutExpired):
            result["automation"] = "error"
        try:
            enabled = self.osa('tell application "System Events" to UI elements enabled')
            result["accessibility"] = "granted" if enabled == "true" else "not_granted (needed only for new tabs)"
        except (PermissionError, ValueError, OSError, subprocess.TimeoutExpired):
            result["accessibility"] = "not_granted (needed only for new tabs)"
        return result


BACKEND = AppleTerminal()


def folder(session=None):
    base = ROOT / "native-terminal"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    if session is None:
        return base
    if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
        raise ValueError("Unknown Terminal session")
    return base / session


def meta(session):
    path = folder(session) / "meta.json"
    if not path.is_file():
        raise ValueError("Unknown Terminal session")
    return json.loads(path.read_text())


def save(record):
    path = folder(record["id"]) / "meta.json"
    staged = path.with_suffix(".tmp")
    staged.write_text(json.dumps(record))
    os.replace(staged, path)
    return record


def available():
    """Reason the visible Terminal cannot be used, or None."""
    if BACKEND is None:
        return "No Terminal backend"
    if isinstance(BACKEND, AppleTerminal):
        if sys.platform != "darwin" or not TERMINAL_APP.is_dir():
            return "Native Terminal.app needs macOS"
        # Tests, fixtures and smoke checks run on a temporary state folder: they must never open owner windows.
        if os.environ.get("ADM_NATIVE_TERMINAL") == "off" or ROOT != store.DEFAULT_ROOT:
            return "Native Terminal.app is only driven by the installed ADM (this run uses isolated state)"
    return None


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (ProcessLookupError, TypeError, ValueError):
        return False
    except PermissionError:
        return True


def shell_info(session):
    path = folder(session) / "pid"
    parts = path.read_text().split() if path.exists() else []
    return (parts + [None, None])[:2]


def markers(record):
    log = folder(record["id"]) / "session.log"
    data = log.read_bytes() if log.exists() else b""
    return data, [(m.start(), m.end(), m.group(2).decode(), int(m.group(3)), int(m.group(4)) if m.group(4) else None)
                  for m in MARKER.finditer(data) if m.group(1).decode() == record["id"]]


def clean(raw):
    import adm_host
    text = raw.decode(errors="replace")
    return adm_host.redact(ANSI.sub("", text))


def state(record):
    data, found = markers(record)
    pid = shell_info(record["id"])[0]
    last = found[-1] if found else None
    return {**{k: v for k, v in record.items() if k not in ("dir",)},
            "alive": bool(pid) and alive(pid),
            "ready": bool(found),
            "busy": bool(last and last[2] == "start"),
            "prompts": max((m[3] for m in found if m[2] == "done"), default=0),
            "last_exit_code": next((m[4] for m in reversed(found) if m[2] == "done" and m[3] > 1), None),
            "owner_control": (folder(record["id"]) / "takeover").exists(),
            "log_size": len(data)}


def reap():
    """Close the record of every session whose shell has ended, and forget the logs of old ones. Never touches a window."""
    for record in records():
        place = folder(record["id"])
        if not record.get("closed"):
            pid, tty = shell_info(record["id"])
            if pid is None and time.time() - record["created"] < 60:
                continue  # Still starting.
            shown = subprocess.run(["ps", "-o", "tty=", "-p", str(pid or 0)], capture_output=True, text=True, timeout=5).stdout.strip()
            if shown and tty and shown.endswith(os.path.basename(tty).removeprefix("tty")):
                continue  # The number alone could be a newer program's.
            save({**record, "closed": time.time(), "ended": "The shell had ended."})
        elif time.time() - record["closed"] > KEEP:
            shutil.rmtree(place)


def open_session(project, name="ADM", cwd=None, tab=False, actor="mcp"):
    import adm_host
    reason = available()
    if reason:
        raise ValueError(reason)
    cwd = adm_host.directory(cwd)
    session = uuid.uuid4().hex[:16]
    path = folder(session)
    path.mkdir(mode=0o700)
    for rc, content in ((".zshenv", '[[ -f "$HOME/.zshenv" ]] && source "$HOME/.zshenv"\n'),
                        (".zprofile", '[[ -f "$HOME/.zprofile" ]] && source "$HOME/.zprofile"\n'),
                        (".zshrc", ZSHRC),
                        (".zlogin", '[[ -f "$HOME/.zlogin" ]] && source "$HOME/.zlogin"\n')):
        (path / rc).write_text(content)
    if isinstance(BACKEND, AppleTerminal):
        require("guarded")
    (path / "profile.sb").write_text(guard_profile(ROOT, pathlib.Path.home().resolve(), session=path, tools=trusted(), simulators=True))
    title = f"ADM · {str(name)[:40]}"
    command = BACKEND.launch_command(path, session, cwd)
    reap()
    beside, note = next((r["tty"] for r in records(project) if not r.get("closed")), None) if tab else None, None
    try:
        tty, window = BACKEND.new_tab(beside, command, title) if beside else BACKEND.new_window(command, title)
    except (ValueError, PermissionError) as error:
        if not beside:
            raise
        note = f"ADM opened a window instead of a tab: {error}"
        tty, window = BACKEND.new_window(command, title)
    record = save({"id": session, "project": project, "name": str(name)[:40], "title": title, "tty": tty,
                   "window": window, "cwd": str(cwd), "created": time.time(), "opened_by": actor, "revoked": False,
                   **({"note": note} if note else {})})
    deadline = time.monotonic() + 15
    while not state(record)["ready"]:
        if time.monotonic() > deadline:
            raise ValueError("The Terminal session started but its shell did not report ready")
        time.sleep(.1)
    adm_host.audit(project, "native_terminal_open", session=session, cwd=str(cwd), by=actor)
    return state(record)


def records(project=None):
    found = []
    for path in sorted(folder().glob("*/meta.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        with contextlib.suppress(ValueError, OSError):
            record = json.loads(path.read_text())
            if project is None or record["project"] == project:
                found.append(record)
    return found


def listing(project=None):
    reap()
    return [state(record) for record in records(project)]


def usable(project, session, remote=True):
    record = meta(session)
    if record["project"] != project and remote:
        raise ValueError("This Terminal session belongs to another project")
    if record.get("closed"):
        raise ValueError("The Terminal session is closed")
    if remote and record.get("revoked"):
        raise ValueError("The owner revoked remote control of this Terminal session")
    current = state(record)
    if not current["alive"]:
        raise ValueError("The Terminal session's shell has exited")
    if remote and current["owner_control"]:
        raise ValueError("The owner has taken control of this Terminal session. AI input is paused until they release it.")
    return record, current


def command(project, session, text, wait=0, remote=True):
    """Type a command visibly and, when wait > 0, return its real output and exit status."""
    import adm_host
    if not isinstance(text, str) or not 1 <= len(text) <= 8000 or any(c in text for c in "\r\n\0"):
        raise ValueError("Send one command line; use a script file for multi-line work")
    with (folder(session) / "typing").open("w") as turn:
        fcntl.flock(turn, fcntl.LOCK_EX)  # Two agents never type into one tab together.
        record, current = usable(project, session, remote)
        if current["busy"]:
            raise ValueError("A command is still running in this Terminal. Use input, interrupt or wait.")
        target = current["prompts"] + 1
        (folder(session) / "expect").write_text(text)
        BACKEND.send(record["tty"], text)
        until = time.monotonic() + 3
        while time.monotonic() < until and state(record)["prompts"] < target and not state(record)["busy"]:
            time.sleep(.05)
    adm_host.audit(project, "native_terminal_command", session=session, command=text)
    receipt = {"session": session, "sequence": target, "mode": "visible", "command": adm_host.redact(text)}
    return {**receipt, **result(record, target, wait)} if wait else {**receipt, "completed": False}


def result(record, sequence, wait=0):
    """Output and exit status of the command that ends with prompt `sequence`."""
    deadline = time.monotonic() + max(0, min(int(wait), 900))
    while True:
        data, found = markers(record)
        start = next((m for m in found if m[2] == "start" and m[3] == sequence - 1), None)
        done = next((m for m in found if m[2] == "done" and m[3] == sequence), None)
        if done or time.monotonic() >= deadline or not state(record)["alive"]:
            break
        time.sleep(.1)
    if start is None:
        return {"completed": False, "started": False, "output": ""}
    raw = data[start[1]:done[0] if done else len(data)]
    output = clean(raw)
    return {"completed": bool(done), "started": True, "exit_code": done[4] if done else None,
            "truncated": len(output) > MAX_OUTPUT, "output": output[-MAX_OUTPUT:]}


def run(project, text, cwd=None, timeout=120, env=None):
    """host_run in visible mode: reuse the project's managed session, open one when needed."""
    import adm_host
    line = text
    if env:
        line = " ".join(f"export {k}={shlex.quote(v)};" for k, v in adm_host.environment(env).items() if k in env) + " " + line
    if cwd:
        line = f"cd -- {shlex.quote(str(adm_host.directory(cwd)))} || exit; {line}"
    line = f"( {line} )"  # So that an exit in it ends the command, not the tab.
    receipt = None
    for row in records(project):
        now = state(row)
        if row.get("closed") or row.get("revoked") or not now["alive"] or now["busy"] or now["owner_control"]:
            continue
        with contextlib.suppress(ValueError):  # Someone else was faster.
            receipt = command(project, row["id"], line)
            break
    if receipt is None:
        receipt = command(project, open_session(project, "Commands")["id"], line)
    receipt.update(result(meta(receipt["session"]), receipt["sequence"], timeout))
    receipt["timed_out"] = not receipt["completed"]
    return receipt


def input_text(project, session, text, remote=True):
    """Answer a running program's prompt. Refused when nothing is running, so it never becomes a command."""
    import adm_host
    if not isinstance(text, str) or len(text) > 4000 or any(c in text for c in "\r\n\0"):
        raise ValueError("Send one line of input")
    record, current = usable(project, session, remote)
    if not current["busy"]:
        raise ValueError("No program is waiting for input; use command")
    BACKEND.send(record["tty"], text)
    adm_host.audit(project, "native_terminal_input", session=session)  # the text is never logged
    return state(meta(session))


def interrupt(project, session, remote=True):
    """Ctrl+C: SIGINT to the tab's foreground process group, never to the shell itself."""
    import adm_host
    record, current = usable(project, session, remote) if remote else (meta(session), None)
    # tcgetpgrp needs a controlling terminal, so ask ps for the shell's terminal foreground group instead.
    shell = int(shell_info(session)[0])
    probe = subprocess.run(["ps", "-o", "tpgid=", "-p", str(shell)], capture_output=True, text=True, timeout=5)
    group = int(probe.stdout.strip() or -1)
    interrupted = group not in (os.getpgid(shell), -1)
    if interrupted:
        os.killpg(group, signal.SIGINT)
    adm_host.audit(record["project"], "native_terminal_interrupt", session=session, interrupted=interrupted)
    return {**state(meta(session)), "interrupted": interrupted}


def read(project, session, offset=0, limit=MAX_OUTPUT):
    record = meta(session)
    if record["project"] != project:
        raise ValueError("This Terminal session belongs to another project")
    data, _ = markers(record)
    offset = max(0, int(offset))
    chunk = data[offset:offset + max(1, min(int(limit), MAX_OUTPUT))]
    return {**state(record), "output": clean(MARKER.sub(b"", chunk)), "offset": offset, "next_offset": offset + len(chunk)}


def manage(project, session, operation, value=None, remote=True):
    import adm_host
    record, current = usable(project, session, remote) if operation not in ("close", "focus", "screenshot") else (meta(session), None)
    if remote and operation in ("close", "focus", "screenshot") and (record["project"] != project or record.get("revoked")):
        raise ValueError("This Terminal session is unavailable to this connection")
    if operation == "clear":
        return command(project, session, "clear", wait=5, remote=remote)
    if operation == "rename":
        title = f"ADM · {str(value)[:40]}"
        BACKEND.rename(record["tty"], title)
        record.update(name=str(value)[:40], title=title)
        save(record)
    elif operation == "focus":
        BACKEND.focus(record["tty"])
    elif operation == "resize":
        if not isinstance(value, list) or len(value) != 4:
            raise ValueError("Give bounds as [left, top, right, bottom]")
        BACKEND.bounds(record["tty"], value)
    elif operation == "close":
        window = None
        with contextlib.suppress(ValueError, PermissionError):
            window = BACKEND.window_id(record["tty"])  # Before the shell ends: afterwards the tty no longer says whose it was.
        with contextlib.suppress(ProcessLookupError, ValueError, TypeError):
            os.kill(int(shell_info(session)[0]), signal.SIGHUP)
        time.sleep(.3)
        if window is not None:
            with contextlib.suppress(ValueError, PermissionError):
                record["window_closed"] = BACKEND.close(window) == "closed"
        record["closed"] = time.time()
        save(record)
    elif operation == "screenshot":
        target = folder(session) / "screenshot.png"
        BACKEND.capture(BACKEND.window_id(record["tty"]), target)
        adm_host.audit(record["project"], "native_terminal_screenshot", session=session)
        return target.read_bytes()
    else:
        raise ValueError("Unsupported Terminal operation")
    adm_host.audit(record["project"], "native_terminal_" + operation, session=session)
    return state(meta(session))


def owner_control(session, active):
    """Local owner takeover/release from ADM (the owner can also type adm-takeover / adm-release in the tab)."""
    flag = folder(session) / "takeover"
    meta(session)
    if active:
        flag.write_text("owner")
    else:
        flag.unlink(missing_ok=True)
    return state(meta(session))


def revoke_all():
    revoked = []
    for record in records():
        if not record.get("closed") and not record.get("revoked"):
            record["revoked"] = True
            save(record)
            revoked.append(record["id"])
    return revoked


def diagnostics():
    reason = available()
    result = BACKEND.diagnostics() if BACKEND and not reason else {}
    return {**result, "available": reason is None, "reason": reason, "sessions": len(records())}
