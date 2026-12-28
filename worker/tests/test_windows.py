"""What ADM needs from Windows, tried on Windows itself. Skipped on a Mac."""
import contextlib
import json
import os
import pathlib
import selectors
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import adm_platform
import adm_store as store

WORKER = pathlib.Path(__file__).resolve().parents[1]


def until(check, seconds=20):
    end = time.monotonic() + seconds
    while not (found := check()) and time.monotonic() < end:
        time.sleep(.05)
    return found


@unittest.skipUnless(sys.platform == "win32", "needs Windows")
class WindowsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = pathlib.Path(folder.name).resolve()
        self.env = {**os.environ, "ADM_DATA_DIR": str(self.root / "state"), "PYTHONUTF8": "1"}

    def python(self, code, **more):
        return subprocess.Popen([sys.executable, "-c", code], cwd=WORKER, env=self.env, stdout=subprocess.PIPE, text=True, **more)

    def test_a_lock_holds_across_programs_and_ends_with_its_program(self):
        import fcntl
        path = self.root / "a.lock"
        other = self.python(f"import adm_platform, fcntl, time\nf=open({str(path)!r},'a'); fcntl.flock(f, fcntl.LOCK_EX); print('held', flush=True); time.sleep(60)")
        self.assertEqual(other.stdout.readline().strip(), "held")
        with path.open("r") as mine:
            for how in (fcntl.LOCK_EX, fcntl.LOCK_SH):
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(mine, how | fcntl.LOCK_NB)
            other.kill()
            other.wait()
            fcntl.flock(mine, fcntl.LOCK_SH)
            with path.open("r") as second:
                fcntl.flock(second, fcntl.LOCK_SH | fcntl.LOCK_NB)

    def test_a_running_program_is_not_disturbed_by_the_question_whether_it_runs(self):
        child = self.python("import time; print(1, flush=True); time.sleep(60)")
        child.stdout.readline()
        os.kill(child.pid, 0)
        time.sleep(.3)
        self.assertIsNone(child.poll())
        child.kill()
        child.wait()
        with self.assertRaises(ProcessLookupError):
            os.kill(child.pid, 0)

    def supervised(self, code, parent=None):
        return subprocess.Popen([sys.executable, str(WORKER / "adm_process.py"), str(parent or os.getpid()), sys.executable, "-c", code],
                                env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_output_arrives_while_it_runs_and_the_exit_code_is_kept(self):
        child = self.supervised("import sys,time; print('one', flush=True); time.sleep(1); print('two', file=sys.stderr); sys.exit(7)")
        with selectors.DefaultSelector() as watch:
            watch.register(child.stdout, selectors.EVENT_READ, "out")
            watch.register(child.stderr, selectors.EVENT_READ, "err")
            first = watch.select(20)
            self.assertEqual((first[0][0].data, os.read(first[0][0].fd, 100).strip()), ("out", b"one"))
            self.assertEqual(watch.select(.05), [])
        out, err = child.communicate(timeout=20)
        self.assertEqual((err.strip(), child.returncode), (b"two", 7))

    def test_nothing_is_left_when_a_command_or_its_parent_ends(self):
        import signal
        code = ("import subprocess,sys,time; c=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); print(c.pid, flush=True); time.sleep(60)")
        child = self.supervised(code)
        grandchild = int(child.stdout.readline())
        os.killpg(child.pid, signal.SIGKILL)
        self.assertTrue(until(lambda: not adm_platform.adm_windows.alive(grandchild)))
        parent = self.python("import time; time.sleep(60)")
        child = self.supervised(code, parent.pid)
        grandchild = int(child.stdout.readline())
        parent.kill()
        self.assertTrue(until(lambda: not adm_platform.adm_windows.alive(grandchild)))

    def test_a_folder_cannot_be_exchanged_while_adm_works_in_it(self):
        import adm_files as files
        inner = self.root / "work/inner"
        inner.mkdir(parents=True)
        (inner / "a.txt").write_text("one")
        with files.open_directory(self.root / "work", ("inner",)) as fd:
            self.assertEqual(files.file_bytes(fd, "a.txt")[0], b"one")
            with self.assertRaises(PermissionError):
                os.rename(inner, self.root / "work/other")
            os.replace("a.txt", "b.txt", src_dir_fd=fd, dst_dir_fd=fd)
            with os.scandir(fd) as found:
                self.assertEqual([entry.name for entry in found], ["b.txt"])
        os.rename(inner, self.root / "work/other")
        outside = self.root / "outside"
        outside.mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(inner), str(outside)], check=True, capture_output=True)
        with self.assertRaises(OSError), files.open_directory(self.root / "work", ("inner",)):
            pass

    def test_only_a_program_with_the_key_reaches_a_helper(self):
        import socket
        path = self.root / "a.sock"
        with adm_platform.local_socket() as server:
            server.bind(str(path))
            server.listen(4)
            with socket.create_connection(("127.0.0.1", server.getsockname()[1])) as stranger:
                stranger.sendall(b"x" * 32 + b"hello\n")
                visitor, _ = server.accept()
                with visitor, visitor.makefile("rb") as stream:
                    self.assertEqual(stream.readline(), b"")
            with adm_platform.local_socket() as client:
                client.connect(str(path))
                client.sendall(b"hello\n")
                visitor, _ = server.accept()
                with visitor, visitor.makefile("rb") as stream:
                    self.assertEqual(stream.readline(), b"hello\n")
        with adm_platform.local_socket() as client, self.assertRaises(FileNotFoundError):
            client.connect(str(self.root / "none.sock"))

    def test_keys_are_saved_encrypted(self):
        import adm_keychain as keychain
        with patch.object(keychain, "ROOT", self.root):
            keychain.change("shop", "TOKEN", "hunter2-Añá")
            self.assertEqual(keychain.get("shop", "TOKEN"), "hunter2-Añá")
            self.assertFalse(any(b"hunter2" in p.read_bytes() for p in (self.root / "keys").iterdir()))
            keychain.change("shop", "TOKEN")
            with self.assertRaisesRegex(ValueError, "not saved"):
                keychain.get("shop", "TOKEN")

    def test_a_terminal_answers_changes_its_size_and_ends(self):
        shell = adm_platform.adm_windows.Console([adm_platform.adm_windows.system(r"WindowsPowerShell\v1.0\powershell.exe"), "-NoLogo", "-NoProfile"], self.root, self.env, 24, 100)
        seen = ""

        def shows(text):
            nonlocal seen
            with selectors.DefaultSelector() as watch:
                watch.register(shell.master, selectors.EVENT_READ)
                end = time.monotonic() + 40
                while text not in seen and time.monotonic() < end:
                    if watch.select(.2):
                        chunk = os.read(shell.master, 16384)
                        if not chunk:
                            break
                        seen += chunk.decode(errors="replace")
            self.assertIn(text, seen)
        shows(">")
        os.write(shell.master, b"echo \"answer $(6*7)\"\r")
        shows("answer 42")
        shell.resize(30, 90)
        os.write(shell.master, b"echo \"width $($Host.UI.RawUI.WindowSize.Width)\"\r")
        shows("width 90")
        os.write(shell.master, b"exit 3\r")
        self.assertEqual(shell.wait(20), 3)
        os.close(shell.master)

    def test_scripts_are_found_and_unsafe_words_are_refused(self):
        windows = adm_platform.adm_windows
        (self.root / "gradlew.bat").write_text("@echo off\r\necho built %*\r\n")
        (self.root / "gradlew").write_text("#!/bin/sh\n")
        found = windows.program(["./gradlew", "assembleDebug"], self.root)
        self.assertEqual(subprocess.run(found, capture_output=True, text=True).stdout.strip(), "built assembleDebug")
        with self.assertRaisesRegex(ValueError, "safely"):
            windows.program(["./gradlew", "a&calc"], self.root)

    def test_an_ai_gets_no_command_and_no_build(self):
        import adm_caller
        import adm_process
        import adm_sandbox
        self.assertEqual(adm_caller.identify(), "unknown")
        for call in (lambda: adm_sandbox.guarded(["x"], simulators=True), lambda: adm_sandbox.full(["x"], [])):
            with self.assertRaisesRegex(ValueError, "only you"):
                call()
        runner = adm_process.Runner({"id": 1, "snapshot": '{"timeout": 60}', "request": '{"_authorization": {"actor": {"source": "mcp"}}}'}, None, self.env)
        with patch.object(runner, "check"), self.assertRaisesRegex(adm_process.Failed, "only you"):
            runner.run(self.root, ["x"], "Build", project_code=True)

    def call(self, action, data=None):
        done = subprocess.run([sys.executable, str(WORKER / "adm_worker.py"), "call"], input=json.dumps({"action": action, "data": data or {}}), env=self.env,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        answer = json.loads(done.stdout)
        self.assertNotIn("error", answer, done.stderr[-2000:])
        return answer["ok"]

    def test_the_worker_starts_builds_and_stops(self):
        repo = self.root / "shop"
        repo.mkdir()
        git = lambda *words: subprocess.run(["git", "-c", "user.name=QA", "-c", "user.email=qa@example.invalid", *words], cwd=repo, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        (repo / "build.py").write_text("print('hello from the build'); open('out.txt', 'w').write('made')\n")
        git("add", ".")
        git("commit", "-qm", "Start")
        self.env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="protocol.file.allow", GIT_CONFIG_VALUE_0="always")
        setup = ("import json,sys,adm_store as s\nwith s.database() as db:\n print(s.save_project(db, {'name':'Shop','repo':sys.argv[1],'adapter':'custom','branch':'main',"
                 "'commands':{'prepare':[],'unit':[],'integration':[],'ui':[],'build':['python','build.py']},'artifacts':['out.txt']}))")
        project = subprocess.run([sys.executable, "-c", setup, str(repo)], cwd=WORKER, env=self.env, capture_output=True, text=True)
        self.assertEqual(project.returncode, 0, project.stderr[-2000:])
        project = project.stdout.strip()
        try:
            job = self.call("queue", {"project": project, "kind": "build"})
            job = job["id"] if isinstance(job, dict) else job
            self.call("wake")

            def ended():
                with contextlib.closing(store.sqlite3.connect(self.root / "state/jobs.sqlite")) as db:
                    row = db.execute("SELECT state, detail FROM jobs WHERE id=?", (job,)).fetchone()
                    log = "\n".join(r[0] for r in db.execute("SELECT message FROM logs WHERE job=? ORDER BY id", (job,)))
                return row[0] not in ("queued", "running") and (*row, log)
            state, detail, log = until(ended, 90) or ("still running", "", "")
            self.assertEqual(state, "success", detail + "\n" + log + "\n" + "".join(p.read_text(errors="replace")[-3000:] for p in (self.root / "state").glob("*.log")))
            self.assertIn("hello from the build", log)
        finally:
            self.call("worker_stop")


if __name__ == "__main__":
    unittest.main()
