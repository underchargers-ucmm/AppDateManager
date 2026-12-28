"""What ADM needs from Windows, tried on Windows itself. Skipped on a Mac."""
import contextlib
import json
import os
import pathlib
import re
import selectors
import shutil
import subprocess
import sys
import tempfile
import threading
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
            self.assertEqual([(raw, files) for raw, _, files, _ in os.fwalk(".", dir_fd=fd)], [(".", ["b.txt"])])
        os.rename(inner, self.root / "work/other")
        outside = self.root / "outside"
        outside.mkdir()
        subprocess.run(["cmd", "/c", "mklink", "/J", str(inner), str(outside)], check=True, capture_output=True)
        with self.assertRaises(OSError), files.open_directory(self.root / "work", ("inner",)):
            pass

    def test_no_other_name_of_a_key_file_opens_it(self):
        import adm_files as files
        import adm_host as host
        from unittest.mock import patch
        home = self.root / "home"
        home.mkdir()
        (home / "id_rsa").write_text("KEY")
        (home / "release.keystore").write_text("KEY")
        with patch.object(host, "HOME", home), patch.object(host, "roots", lambda: [home]):
            for name in ("id_rsa", "ID_RSA", "id_rsa.", "id_rsa ", "id_rsa::$DATA", "release.keystore::$DATA", "RELEAS~1.KEY", "x/../id_rsa"):
                with self.assertRaises(ValueError, msg=name):
                    host.read(str(home) + "\\" + name)
        for name in ("..\\outside.txt", "C:\\Windows\\win.ini", "a.txt::$DATA", "a.txt.", "A~1.TXT"):
            with self.assertRaises(ValueError, msg=name):
                store.workspace_path(name)
            with files.open_directory(home, ()) as fd, self.assertRaises(ValueError, msg=name):
                os.open(name, os.O_RDONLY, dir_fd=fd)

    def test_protected_features_hold_on_the_files_page(self):
        import adm_finder as finder
        from unittest.mock import patch
        place = self.root / "app"
        (place / "src").mkdir(parents=True)
        asked = []
        with patch.object(finder, "places", lambda project: [place.as_posix()]), patch.object(finder.adm_regression, "snapshot", lambda db, project: {}), \
                patch.object(finder.adm_regression, "protected_rules", lambda data: ["src/pay/"]), patch.object(finder.adm_regression, "allow_write", lambda project, path: asked.append(path)), \
                patch.object(finder, "database", contextlib.nullcontext):
            finder.unprotected("p", place / "src" / "pay" / "card.ts")
            finder.unprotected("p", place / "src")
        self.assertEqual(asked, ["src/pay/card.ts", "src/pay/"])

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

    def build(self, files, command, artifact, seconds=90, before=lambda repo: None, extra=None):
        """One build from a commit to its kept output, by a worker that starts for it. Returns (state, detail, log)."""
        repo = self.root / "shop"
        repo.mkdir()
        for name, text in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
        before(repo)
        git = lambda *words: subprocess.run(["git", "-c", "user.name=QA", "-c", "user.email=qa@example.invalid", *words], cwd=repo, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        git("add", ".")
        git("commit", "-qm", "Start")
        self.env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="protocol.file.allow", GIT_CONFIG_VALUE_0="always")
        setup = ("import json,sys,adm_store as s\nwith s.database() as db:\n print(s.save_project(db, {'name':'Shop','repo':sys.argv[1],'adapter':'custom','branch':'main',"
                 "'commands':{'prepare':[],'unit':['python','-c','pass'],'integration':[],'ui':[],'build':json.loads(sys.argv[2])},'artifacts':[sys.argv[3]],**json.loads(sys.argv[4])})['id'])")
        project = subprocess.run([sys.executable, "-c", setup, str(repo), json.dumps(command), artifact, json.dumps(extra or {})], cwd=WORKER, env=self.env, capture_output=True, text=True)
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
            state, detail, log = until(ended, seconds) or ("still running", "", "")
            return state, detail, log + "\n" + "".join(p.read_text(errors="replace")[-3000:] for p in (self.root / "state").glob("*.log"))
        finally:
            self.call("worker_stop")

    def kept(self, end):
        return [path for path in (self.root / "state/artifacts").rglob("*") if path.is_file() and path.name.endswith(end)]

    def test_the_owner_has_a_terminal_and_an_ai_does_not(self):
        tab = self.call("terminal_tab", {"operation": "open", "name": "Mine"})
        self.call("terminal_tab", {"operation": "input", "id": tab["id"], "text": 'echo "answer $(6*7)"\r'})
        page = until(lambda: "answer 42" in (now := self.call("terminal_tab", {"operation": "read", "id": tab["id"], "after": 0}))["output"] and now, 40)
        self.assertTrue(page)
        self.assertEqual(self.call("terminal_tab", {"operation": "close", "id": tab["id"]})["status"], "cancelled")
        code = ("import json,sys,adm_shell\ntry: print(adm_shell.request('list', {'project': '', 'host': True, 'full': True}, {'source': 'mcp', 'app': 'claude'}))\n"
                "except ValueError as error: print('REFUSED', error)")
        self.assertIn("REFUSED", subprocess.run([sys.executable, "-c", code], cwd=WORKER, env=self.env, capture_output=True, text=True).stdout)

    def test_the_running_programs_are_listed_with_their_commands(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)", "a mark that is só long"])
        try:
            parent, command = adm_platform.adm_windows.processes()[other.pid]
            self.assertEqual((parent, "a mark that is só long" in command), (os.getpid(), True), command)
        finally:
            other.kill()
            other.wait()

    @unittest.skipUnless(os.environ.get("GITHUB_ACTIONS"), "opens a window of the real Chrome")
    def test_the_owners_chrome_opens(self):
        import adm_ai_bridge as bridge
        running = lambda: any("--profile-directory=Default" in command for _, command in adm_platform.adm_windows.processes().values())
        bridge.launch_chrome("Default", "about:blank")
        self.assertTrue(until(running, 20))

    def test_an_ai_connection_answers(self):
        code = "import faulthandler,runpy,sys; faulthandler.dump_traceback_later(25); sys.argv=['mcp_server.py']; sys.path.insert(0, '.'); runpy.run_path('mcp_server.py', run_name='__main__')"
        said = self.root / "said.txt"
        with open(said, "w") as errors:
            server = subprocess.Popen([sys.executable, "-c", code], cwd=WORKER, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True)
        answers = []
        threading.Thread(target=lambda: answers.extend(map(json.loads, server.stdout)), daemon=True).start()
        def ask(method, params, number=None):
            server.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params, **({"id": number} if number else {})}) + "\n")
            server.stdin.flush()
        try:
            ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "check", "version": "1"}}, 1)
            self.assertTrue(until(lambda: answers, 30), said.read_text())
            ask("notifications/initialized", {})
            for number, name in ((2, "get_adm_capabilities"), (3, "list_projects")):
                ask("tools/call", {"name": name, "arguments": {}}, number)
                self.assertTrue(until(lambda: any(answer.get("id") == number for answer in answers), 30), name + "\n" + said.read_text())
        finally:
            server.kill()
            server.wait()

    def test_the_worker_starts_builds_and_stops(self):
        state, detail, log = self.build({"build.py": "print('hello from the build'); open('out.txt', 'w').write('made')\n"}, ["python", "build.py"], "out.txt")
        self.assertEqual(state, "success", detail + "\n" + log)
        self.assertIn("hello from the build", log)
        self.assertEqual([path.read_text() for path in self.kept("out.txt")], ["made"])

    def test_a_failing_build_is_not_a_success(self):
        state, detail, _ = self.build({"build.py": "open('out.txt', 'w').write('made'); raise SystemExit(4)\n"}, ["python", "build.py"], "out.txt")
        self.assertEqual((state, "exit 4" in detail), ("failed", True), detail)

    @unittest.skipUnless(os.environ.get("ANDROID_HOME") and shutil.which("gradle"), "needs the Android SDK and Gradle")
    def test_an_android_app_is_built_and_its_apk_read(self):
        import adm_android as android
        platform = max(int(path.name.split("-")[1]) for path in pathlib.Path(os.environ["ANDROID_HOME"], "platforms").glob("android-*") if path.name.split("-")[1].isdecimal())
        files = {"settings.gradle": "pluginManagement { repositories { google(); mavenCentral(); gradlePluginPortal() } }\ndependencyResolutionManagement { repositories { google(); mavenCentral() } }\ninclude ':app'\n",
                 "build.gradle": "plugins { id 'com.android.application' version '8.13.0' apply false }\n", ".gitignore": ".gradle/\nbuild/\n", ".gitattributes": "gradlew.bat -text\n",
                 "app/build.gradle": "plugins { id 'com.android.application' }\nandroid { namespace 'com.example.shop'; compileSdk %d; defaultConfig { applicationId 'com.example.shop'; minSdk 26; versionCode 7; versionName '1.7' } }\n" % platform,
                 "app/src/main/AndroidManifest.xml": '<manifest xmlns:android="http://schemas.android.com/apk/res/android"><application android:label="Shop"/></manifest>\n'}
        store_file, words = self.root / "test.jks", "made-for-this-check"
        subprocess.run(["keytool", "-genkeypair", "-keystore", str(store_file), "-storepass", words, "-keypass", words, "-alias", "check", "-keyalg", "RSA", "-dname", "CN=Check"],
                       check=True, capture_output=True)
        shown = subprocess.run(["keytool", "-list", "-v", "-keystore", str(store_file), "-storepass", words], capture_output=True, text=True).stdout
        pins = {"package": "com.example.shop", **{key: re.search(name + r": ([0-9A-F:]+)", shown)[1] for key, name in (("sha1", "SHA1"), ("sha256", "SHA256"))}}
        files["app/build.gradle"] += ("android { signingConfigs { debug { storeFile file('%s'); storePassword '%s'; keyAlias 'check'; keyPassword '%s' } }; buildTypes { release { signingConfig signingConfigs.debug } } }\n" % (store_file.as_posix(), words, words))
        wrapper = lambda repo: subprocess.run([shutil.which("gradle"), "wrapper", "--gradle-version", "8.13", "-p", str(self.wrapper_folder(repo)), "--no-daemon", "-q"], check=True, timeout=240)
        state, detail, log = self.build(files, ["./gradlew", "assembleRelease", "--no-daemon", "--console=plain"], "app/build/outputs/apk/release/app-release.apk", 700, lambda repo: (wrapper(repo), self.take_wrapper(repo)), {"android": pins})
        self.assertEqual(state, "success", detail + "\n" + log[-6000:])
        apk = self.kept(".apk")[0]
        for name in ("adb", "aapt2", "apksigner", "emulator"):
            self.assertTrue(android.tool(os.environ, name, required=False) or name == "emulator", name)
        shown = subprocess.run([android.tool(os.environ, "aapt2"), "dump", "badging", str(apk)], capture_output=True, text=True).stdout
        self.assertIn("name='com.example.shop' versionCode='7'", shown)

    def wrapper_folder(self, repo):
        """Made in an empty project, so that making it does not already build the app."""
        folder = self.root / "wrapper"
        folder.mkdir()
        (folder / "settings.gradle").write_text("")
        return folder

    def take_wrapper(self, repo):
        shutil.copytree(self.root / "wrapper/gradle", repo / "gradle")
        for name in ("gradlew", "gradlew.bat"):
            shutil.copy(self.root / "wrapper" / name, repo / name)


if __name__ == "__main__":
    unittest.main()
