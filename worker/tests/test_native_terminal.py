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
        if sys.platform == "darwin":  # the exact production chain: BSD script + /bin/zsh
            return native.AppleTerminal.launch_command(self, folder, session, cwd)
        env = f"ZDOTDIR={shlex.quote(str(folder))} ADM_SESSION={session} ADM_DIR={shlex.quote(str(folder))}"
        # util-linux script: -f flushes each write, -c runs the command (BSD takes the command after the file).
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

    def new_tab(self, beside, command, title):
        if beside not in self.tabs:
            raise ValueError("ADM session tab is closed")
        self.beside = beside
        return self.new_window(command, title)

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

    def close(self, window):
        tty = next(tty for tty, tab in self.tabs.items() if tab[2] == window)
        master, process, _ = self.tabs.pop(tty)
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        process.wait(5)
        with contextlib.suppress(OSError):
            os.close(master)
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
        self.addCleanup(lambda: [self.fake.close(tab[2]) for tab in list(self.fake.tabs.values())])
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

    def test_a_tab_never_opens_beside_a_session_that_ended(self):
        first = native.open_session(self.project, "First")
        self.fake.close(first["window"])  # The owner closed the window, so ADM was not told.
        self.wait(lambda: not native.state(native.meta(first["id"]))["alive"])
        second = native.open_session(self.project, "Second", tab=True)
        self.assertTrue(second["alive"])
        self.assertTrue(native.meta(first["id"])["closed"])
        third = native.open_session(self.project, "Third", tab=True)
        self.assertEqual((self.fake.beside, "note" in third), (second["tty"], False))
        with mock.patch.object(self.fake, "new_tab", side_effect=PermissionError("no Accessibility")):
            self.assertIn("instead of a tab", native.open_session(self.project, "Fourth", tab=True)["note"])

    def test_ended_sessions_are_closed_and_old_logs_go(self):
        session = native.open_session(self.project, "Old")
        native.manage(self.project, session["id"], "close")
        self.assertIn(session["id"], [row["id"] for row in native.listing(self.project)])
        native.save({**native.meta(session["id"]), "closed": time.time() - native.KEEP - 1})
        self.assertEqual(native.listing(self.project), [])
        self.assertFalse(native.folder(session["id"]).exists())

    def test_visible_run_reuses_session_and_respects_preference(self):
        first = native.run(self.project, "pwd", cwd=str(self.home), timeout=10)
        second = native.run(self.project, "echo $ADM_X", env={"ADM_X": "scoped"}, timeout=10)
        self.assertEqual(first["session"], second["session"])
        self.assertIn(str(self.home), first["output"])
        self.assertEqual(second["output"].strip(), "scoped")
        self.assertEqual(host.terminal_mode(), "visible")
        left = native.run(self.project, "echo bye; exit 3", timeout=10)
        self.assertEqual((left["exit_code"], left["output"].strip(), left["session"]), (3, "bye", first["session"]))
        host.set_terminal_mode("background")
        self.assertEqual(host.status()["terminal_mode"], "background")


    def test_commands_right_after_each_other_all_run(self):
        sid = native.open_session(self.project, "Slow")["id"]
        for number in range(8):
            done = native.command(self.project, sid, f"echo n-{number}", wait=10)
            self.assertEqual((done["exit_code"], done["output"].strip()), (0, f"n-{number}"))

    def test_two_agents_never_type_into_one_tab(self):
        native.open_session(self.project, "Shared")
        found = {}
        agents = [threading.Thread(target=lambda n=n: found.update({n: native.run(self.project, f"sleep 1; echo agent-{n}", timeout=15)})) for n in range(3)]
        for step in (threading.Thread.start, threading.Thread.join):
            for agent in agents:
                step(agent)
        self.assertEqual([found[n]["output"].strip() for n in range(3)], [f"agent-{n}" for n in range(3)])

    def test_a_command_that_ends_the_shell_does_not_wait_for_the_timeout(self):
        sid = native.open_session(self.project, "Ends")["id"]
        started = time.monotonic()
        self.assertFalse(native.command(self.project, sid, "exit", wait=30)["completed"])
        self.assertLess(time.monotonic() - started, 12)


class NativeTerminalIsolationTests(unittest.TestCase):
    """Tests and fixtures must never reach the owner's real Terminal.app."""

    def test_real_backend_refuses_isolated_state_and_explicit_off(self):
        real = native.AppleTerminal()
        with mock.patch.object(native, "BACKEND", real), mock.patch.object(native.sys, "platform", "darwin"), \
                mock.patch.object(native, "TERMINAL_APP", pathlib.Path(tempfile.gettempdir())), \
                mock.patch.object(real, "osa", side_effect=AssertionError("osascript must not run")):
            with mock.patch.object(native, "ROOT", pathlib.Path(tempfile.gettempdir()) / "adm-test-state"):
                self.assertIn("isolated state", native.available())
                with self.assertRaisesRegex(ValueError, "isolated state"):
                    native.open_session("p", "Test", tempfile.gettempdir())
                self.assertFalse(native.diagnostics()["available"])
            with mock.patch.object(native, "ROOT", store.DEFAULT_ROOT), mock.patch.dict(os.environ):
                os.environ.pop("ADM_NATIVE_TERMINAL", None)  # the supervisor's test run sets it
                self.assertIsNone(native.available())  # the installed ADM keeps visible Terminal
                with mock.patch.dict(os.environ, {"ADM_NATIVE_TERMINAL": "off"}):
                    self.assertIn("isolated state", native.available())

    @unittest.skipUnless(sys.platform == "darwin", "needs AppleScript")
    def test_every_script_is_valid_applescript(self):
        real, scripts = native.AppleTerminal(), []

        def note(script, timeout=30):
            scripts.append(script)
            return "/dev/ttys001|1"
        with mock.patch.object(real, "osa", note):
            real.new_window("true", "A")
            real.new_tab("/dev/ttys001", "true", "A")
            for name, more in (("send", ["x"]), ("rename", ["x"]), ("focus", []), ("bounds", [[1, 2, 3, 4]])):
                getattr(real, name)("/dev/ttys001", *more)
                self.assertIn("processes of t", scripts[-1])  # Never a window that only kept the number.
            real.close(1)
        with tempfile.TemporaryDirectory() as place:
            for script in scripts:
                made = subprocess.run(["/usr/bin/osacompile", "-o", place + "/a.scpt", "-e", script], capture_output=True, text=True)
                self.assertEqual((made.returncode, made.stderr), (0, ""), script)

    def test_a_refusal_names_the_permission_that_is_missing(self):
        for answer, name in (("execution error: Not authorized to send Apple events to Terminal. (-1743)", "Automation"),
                             ("execution error: System Events got an error: osascript is not allowed assistive access. (-1719)", "Accessibility"),
                             ("execution error: System Events got an error: osascript is not allowed to send keystrokes. (1002)", "Accessibility")):
            with self.subTest(answer=answer), mock.patch.object(native.subprocess, "run", return_value=mock.Mock(returncode=1, stderr=answer)):
                with self.assertRaisesRegex(PermissionError, name + " permission"):
                    native.AppleTerminal().osa("x")

    def test_production_launch_uses_bsd_script_with_live_flush(self):
        command = native.AppleTerminal().launch_command(pathlib.Path("/tmp/s"), "abc", pathlib.Path("/tmp/w"))
        self.assertIn("/usr/bin/script -q -t 0 /tmp/s/session.log /usr/bin/sandbox-exec -f /tmp/s/profile.sb /bin/zsh -l -i", command)
        self.assertNotIn(" -c ", command)

    def test_host_run_subprocess_falls_back_to_background_under_test_state(self):
        with tempfile.TemporaryDirectory() as folder:
            code = ("import adm_native_terminal as n, sys; "
                    "n.BACKEND = n.AppleTerminal(); n.sys.platform = 'darwin'; n.TERMINAL_APP = __import__('pathlib').Path('/'); "
                    "print(n.available())")
            out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                                 env={**os.environ, "ADM_DATA_DIR": folder,
                                      "PYTHONPATH": str(pathlib.Path(__file__).resolve().parents[1])}).stdout
            self.assertIn("isolated state", out)


if __name__ == "__main__":
    unittest.main()
