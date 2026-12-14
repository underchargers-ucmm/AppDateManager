"""Native Terminal contract tests: a fake Terminal runs ADM's real launch chain (script + zsh hooks) on a pty.
These prove the session protocol, not Terminal.app itself; that needs the Mac acceptance suite."""
import contextlib
import fcntl
import os
import pathlib
import pty
import shlex
import shutil
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from unittest import mock

import adm_files as files
import adm_host as host
import adm_native_terminal as native
import adm_store as store
import adm_worker as worker


class FakeTerminal:
    def __init__(self):
        self.tabs, self.titles, self.closed = {}, {}, []

    def launch_command(self, folder, session, cwd):
        env = f"ZDOTDIR={shlex.quote(str(folder))} ADM_SESSION={session} ADM_DIR={shlex.quote(str(folder))}"
        return (f"cd -- {shlex.quote(str(cwd))} && exec env {env} "
                f"script -q -f -c 'zsh -l -i' {shlex.quote(str(folder / 'session.log'))}")

    def new_window(self, command, title):
        master, slave = pty.openpty()
        tty = os.ttyname(slave)

        def controlling():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        process = subprocess.Popen(["bash", "-c", command], stdin=slave, stdout=slave, stderr=slave,
                                   preexec_fn=controlling, close_fds=True)
        os.close(slave)
        threading.Thread(target=self.drain, args=(master,), daemon=True).start()
        self.tabs[tty] = (master, process, len(self.tabs) + 1)
        self.titles[tty] = title
        return tty, self.tabs[tty][2]

    new_tab = lambda self, window, command, title: self.new_window(command, title)

    @staticmethod
    def drain(fd):
        with contextlib.suppress(OSError):
            while os.read(fd, 65536):
                pass

    def send(self, tty, text):
        os.write(self.tabs[tty][0], text.encode() + b"\r")

    def rename(self, tty, title):
        self.titles[tty] = title

    focus = bounds = lambda self, *args: None

    def close(self, tty):
        master, process, _ = self.tabs.pop(tty)
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        process.wait(5)
        self.closed.append(tty)
        return "closed"

    def window_id(self, tty):
        return self.tabs[tty][2]

    def capture(self, window, path):
        pathlib.Path(path).write_bytes(b"\x89PNG fake")

    def diagnostics(self):
        return {"automation": "fake", "accessibility": "fake"}


@unittest.skipUnless(shutil.which("zsh") and shutil.which("script"), "needs zsh and script")
class NativeTerminalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="adm-native-")
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name).resolve()
        self.home, root = base / "home", base / "state"
        self.home.mkdir()
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for module in (store, files, worker, host, native):
            stack.enter_context(mock.patch.object(module, "ROOT", root))
        stack.enter_context(mock.patch.object(host, "HOME", self.home))
        stack.enter_context(mock.patch.dict(os.environ, {"HOME": str(self.home), "ADM_DATA_DIR": str(root)}))
        self.fake = FakeTerminal()
        stack.enter_context(mock.patch.object(native, "BACKEND", self.fake))
        self.addCleanup(lambda: [self.fake.close(t) for t in list(self.fake.tabs)])
        with store.database() as db:
            self.project = store.save_project(db, {"name": "Native", "repo": str(base)})["id"]
        host.configure(True, True, 0)

    def wait(self, check, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = check()
            if value:
                return value
            time.sleep(.05)
        self.fail("condition not reached")

    def test_visible_commands_exit_status_input_interrupt_takeover_and_close(self):
        session = native.open_session(self.project, "Build", str(self.home))
        self.assertTrue(session["alive"] and session["ready"])
        self.assertEqual(self.fake.titles[session["tty"]], "ADM · Build")
        sid = session["id"]
        ok = native.command(self.project, sid, "echo visible-$((6*7)) | tr a-z A-Z", wait=10)
        self.assertEqual((ok["completed"], ok["exit_code"], ok["mode"]), (True, 0, "visible"))
        self.assertIn("VISIBLE-42", ok["output"])
        failed = native.command(self.project, sid, "sh -c 'echo nope; exit 7'", wait=10)
        self.assertEqual((failed["exit_code"], failed["output"].strip()), (7, "nope"))
        self.assertIn("[REDACTED]", native.command(self.project, sid, "echo API_TOKEN=abc123", wait=10)["output"])
        # Interactive input to a running program, refused when nothing is waiting.
        with self.assertRaisesRegex(ValueError, "No program is waiting"):
            native.input_text(self.project, sid, "hello")
        asked = native.command(self.project, sid, "read -r answer; echo got-$answer")
        self.wait(lambda: native.state(native.meta(sid))["busy"])
        native.input_text(self.project, sid, "yes")
        done = native.result(native.meta(sid), asked["sequence"], wait=10)
        self.assertEqual((done["exit_code"], "got-yes" in done["output"]), (0, True))
        # Ctrl+C reaches only the foreground program.
        long = native.command(self.project, sid, "sleep 30")
        self.wait(lambda: native.state(native.meta(sid))["busy"])
        with self.assertRaisesRegex(ValueError, "still running"):
            native.command(self.project, sid, "echo second")
        self.assertTrue(native.interrupt(self.project, sid)["interrupted"])
        stopped = native.result(native.meta(sid), long["sequence"], wait=10)
        self.assertTrue(stopped["completed"])
        self.assertNotEqual(stopped["exit_code"], 0)
        self.assertTrue(native.state(native.meta(sid))["alive"])
        # The owner types a command: AI input pauses until the owner releases it.
        self.fake.send(session["tty"], "echo owner-typed")
        self.wait(lambda: native.state(native.meta(sid))["owner_control"])
        with self.assertRaisesRegex(ValueError, "owner has taken control"):
            native.command(self.project, sid, "echo ai")
        native.owner_control(sid, False)
        self.assertEqual(native.command(self.project, sid, "true", wait=10)["exit_code"], 0)
        # Reconnect: a new caller lists the session and reads its recorded output.
        self.assertEqual([s["id"] for s in native.listing(self.project)], [sid])
        self.assertIn("VISIBLE-42", native.read(self.project, sid)["output"])
        # Revocation stops remote use immediately; the owner keeps the session.
        other = native.open_session(self.project, "Second", tab=True)
        native.revoke_all()
        with self.assertRaisesRegex(ValueError, "revoked"):
            native.command(self.project, sid, "true")
        self.assertTrue(native.state(native.meta(sid))["alive"])
        native.manage(self.project, other["id"], "close", remote=False)
        self.assertEqual(self.fake.closed, [other["tty"]])
        self.assertIn(session["tty"], self.fake.tabs)

    def test_visible_run_reuses_session_and_respects_preference(self):
        first = native.run(self.project, "pwd", cwd=str(self.home), timeout=10)
        second = native.run(self.project, "echo $ADM_X", env={"ADM_X": "scoped"}, timeout=10)
        self.assertEqual(first["session"], second["session"])
        self.assertIn(str(self.home), first["output"])
        self.assertEqual(second["output"].strip(), "scoped")
        self.assertEqual(host.terminal_mode(), "visible")
        host.set_terminal_mode("background")
        self.assertEqual(host.status()["terminal_mode"], "background")


if __name__ == "__main__":
    unittest.main()
