"""The full terminal. File protection itself is macOS's work: adm_sandbox.self_test("full") proves it on the Mac."""
import contextlib
import json
import os
import pathlib
import re
import subprocess
import threading
import time
import unittest
import unittest.mock
from unittest.mock import patch

import adm_caller
import adm_full as full
import adm_host as host
import adm_policy as policy
import adm_sandbox as sandbox
import adm_shell as shell
import adm_store as store
import mcp_server as mcp
from test_policy import PROFILE
from test_scoped_terminal import Case as Base

CALLER, TUNNEL = full.caller, full.tunnel


class Case(Base):
    """On the Mac these tests use Base's stand-in for sandbox-exec: they are about ADM's rules, which are the same everywhere.
    ADM refuses that stand-in, rightly, so the proof is set aside too. real = True keeps macOS's own sandbox and its proof."""
    real = False

    def setUp(self):
        super().setUp()
        if self.real:
            self.replace(sandbox, "SANDBOX", "/usr/bin/sandbox-exec")
            self.replace(sandbox, "_passed", {})
        else:
            self.proven()
        self.replace(full, "ROOT", self.base / "state")
        self.replace(full, "SETTLE", .2)
        self.replace(shell, "SOCKET", self.base / "state/tty.sock")
        self.replace(mcp, "PROFILE", PROFILE)
        self.replace(policy, "SESSION", "s" * 32)
        self.who = "claude"
        self.replace(full, "tunnel", lambda: False)  # This Mac's own tunnel is not part of these tests.
        self.replace(full, "caller", lambda: self.who)
        self.work = self.home / "work/tskr"
        (self.home / ".zshrc").touch()  # Without one, zsh greets a new user with a questionnaire.
        self.sh("git init -q -b main && git config user.name T && git config user.email t@example.invalid && echo one > a.txt && git add . && git commit -qm one")
        self.turn(True)
        self.addCleanup(self.finish)

    def finish(self):
        with contextlib.suppress(ValueError):
            full.stop_all()

    def sh(self, command, where=None):
        subprocess.run(["bash", "-c", command], cwd=where or self.work, check=True, capture_output=True)

    def saved(self):
        """Give the project a remote that has everything."""
        self.sh(f"git init -q --bare '{self.base}/remote.git'; git remote add origin '{self.base}/remote.git'; git push -q origin main; git fetch -q")

    def turn(self, on, folders=None):
        with store.database() as db:
            revision = full.config(db)["revision"]
        return full.configure(on, {self.a: folders if folders is not None else [str(self.work)]}, revision, True)

    def tool(self, name, **arguments):
        """Call a tool the way a connected agent does."""
        arguments = {"project": self.a, **arguments}
        token = mcp.CALL.set({"tool": name, "arguments": arguments, "client": "test", "passed": {}})
        try:
            return getattr(mcp, name)(**arguments)
        finally:
            mcp.CALL.reset(token)

    def wait(self, check, seconds=15):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if value := check():
                return value
            time.sleep(.05)
        self.fail("Timed out")

    def ended(self, job):
        return self.wait(lambda: (row := host.job(job["id"]))["state"] not in host.LIVE and row)


class SwitchTests(Case):
    def test_it_is_off_until_the_owner_turns_it_on(self):
        self.turn(False)
        with self.assertRaises(policy.ApprovalRequired):
            mcp.host_run(self.a, "echo hi", mode="background")
        with self.assertRaisesRegex(ValueError, "Only the owner can turn it on"):
            full.start(self.a, "echo hi")
        with self.assertRaisesRegex(ValueError, "Review and confirm"):
            full.configure(True, {}, 2, False)

    def test_no_agent_tool_can_turn_it_on(self):
        source = pathlib.Path(mcp.__file__).read_text()
        self.assertNotIn("full_terminal_set", source)
        self.assertNotIn("adm_full.configure", source)

    def test_remote_control_of_adms_window_cannot_open_its_page(self):
        import adm_worker
        source = pathlib.Path(mcp.__file__).resolve().parents[1] / "src"
        self.assertNotIn("Terminal", adm_worker.UI_PAGES)
        self.assertNotIn("Terminal", (source / "remote-ui.ts").read_text().splitlines()[0])
        self.assertNotIn("data-adm-target", (source / "full-terminal.tsx").read_text())

    def test_claude_and_chatgpt_get_it_and_unknown_programs_do_not(self):
        for name in ("claude", "tunnel"):
            self.who = name
            self.assertEqual(mcp.host_run(self.a, "echo hi")["output"], "hi\n")
        self.who = "unknown"
        with self.assertRaises(policy.ApprovalRequired):
            mcp.host_run(self.a, "echo hi", mode="background")

    def test_an_update_alone_does_not_let_chatgpt_in(self):
        """Before 0.8.2 the owner allowed Claude only, without key files. Both start with a new click on the switch."""
        with store.database() as db:
            store.put_setting(db, full.KEY, {key: value for key, value in full.config(db).items() if key != "open"})
        self.assertTrue(full.available())
        self.assertFalse(full.opened())
        self.who = "tunnel"
        self.assertFalse(full.available())
        self.turn(True)
        self.assertTrue(full.available())

    def test_chatgpt_still_asks_for_what_reaches_other_people(self):
        self.who = "tunnel"
        for command in ("git push origin main", "npx eas update --branch production"):
            with self.assertRaises(policy.ApprovalRequired):
                mcp.host_run(self.a, command)

    def test_what_a_command_prints_is_shown_as_it_is(self):
        self.assertIn("password='hunter2-x'", mcp.host_run(self.a, "echo \"password='hunter2-x'\"")["output"])

    def test_a_rule_of_the_owner_still_wins(self):
        with patch.object(policy, "match", return_value={"mode": "deny", "expires": None}), self.assertRaisesRegex(ValueError, "denied"):
            mcp.host_run(self.a, "echo hi")

    def test_turning_it_off_stops_what_runs(self):
        job = full.start(self.a, "sleep 60")
        self.wait(lambda: host.job(job["id"]).get("pid"))
        self.turn(False)
        self.assertEqual(self.ended(job)["state"], "cancelled")

    def test_the_emergency_stop_turns_it_off(self):
        host.emergency_stop(True)
        with store.database() as db:
            self.assertFalse(full.config(db)["enabled"])

    def test_the_answer_about_the_caller_holds_only_while_the_parent_stays(self):
        with patch.object(adm_caller, "identify", side_effect=["claude", "unknown"]) as asked, patch.dict(full._identity, clear=True):
            self.assertEqual([CALLER(), CALLER()], ["claude", "claude"])
            with patch.object(os, "getppid", return_value=1):
                self.assertEqual(CALLER(), "unknown")
            self.assertEqual(asked.call_count, 2)

    def test_whole_standard_folders_cannot_be_a_project(self):
        (self.home / "Documents").mkdir()
        for place in (self.home, self.home / "Documents"):
            with self.assertRaises(ValueError):
                self.turn(True, [str(place)])


class TunnelTests(Case):
    def setUp(self):
        super().setUp()
        self.running = False
        self.replace(full, "tunnel", TUNNEL)
        self.replace(adm_caller, "processes", lambda: {1: (0, "/sbin/launchd"), 5: (1, "/opt/homebrew/bin/tunnel-client run" if self.running else "/bin/zsh -c echo tunnel-client")})
        self.replace(host, "set_tunnel", lambda on: setattr(self, "running", on))
        full._tunnel.clear()
        self.addCleanup(full._tunnel.clear)

    def test_both_work_at_the_same_time(self):
        self.running = True
        full._tunnel.clear()
        self.assertTrue(full.available())
        self.assertEqual(mcp.host_run(self.a, "echo hi")["output"], "hi\n")
        self.turn(False)
        self.assertTrue(self.turn(True)["enabled"])

    def test_only_the_owner_changes_the_tunnel(self):
        with self.assertRaisesRegex(ValueError, "Confirm"):
            full.set_tunnel(True, False)
        state = full.set_tunnel(True, True)
        self.assertEqual((state["tunnel"], state["enabled"]), (True, True))
        self.assertFalse(full.set_tunnel(False, True)["tunnel"])

    def test_not_knowing_counts_as_running(self):
        for broken in (lambda: {}, unittest.mock.Mock(side_effect=OSError("ps"))):
            with patch.object(adm_caller, "processes", broken):
                full._tunnel.clear()
                self.assertTrue(full.tunnel())


class CommandTests(Case):
    def test_any_command_in_any_folder_with_a_full_log(self):
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        done = mcp.host_run(self.a, "pwd; cat; for i in 1 2; do echo n$i; done | tr n N; exit 3", str(elsewhere), stdin="typed\n")
        self.assertEqual((done["exit_code"], done["output"].split()), (3, [str(elsewhere), "typed", "N1", "N2"]))
        self.assertIn("N2", host.job(done["job"])["output"])

    def test_output_is_live_and_stop_works(self):
        job = mcp.host_job_start(self.a, "echo first; sleep 60")
        self.wait(lambda: "first" in mcp.host_job_read(self.a, job["id"])["output"])
        mcp.host_job_cancel(self.a, job["id"])
        self.assertEqual(self.ended(job)["state"], "cancelled")

    def test_adm_state_is_not_a_working_folder(self):
        with self.assertRaisesRegex(ValueError, "private state"):
            full.start(self.a, "ls", str(self.base / "state"))

    def test_others_do_not_see_its_commands(self):
        job = full.start(self.a, "echo secret-plan")
        self.ended(job)
        self.who = "unknown"
        self.assertEqual([row for row in self.tool("host_job_list") if row["id"] == job["id"]], [])
        for name in ("host_job_read", "host_job_cancel"):
            with self.assertRaisesRegex(ValueError, "Unknown host job"):
                self.tool(name, job=job["id"])

    def test_a_blocked_delete_says_what_to_do_at_once(self):
        done = full.run(self.a, "echo 'rm: x: Operation not permitted'; exit 1")
        self.assertIn("host_file_operation", done["notes"][0])


class UnprotectedToolTests(Case):
    def install(self, name):
        """A stand-in for one of the Mac's own tools, in the only place that counts as trusted here."""
        place = self.base / "tools"
        place.mkdir()
        (place / name).write_text(f"#!/bin/sh\necho {name} \"$@\"\n")
        (place / name).chmod(0o755)
        self.replace(full, "PLACES", (str(place),))
        real = host.environment
        self.replace(host, "environment", lambda extra=None: {**real(extra), "PATH": f"{place}:/usr/bin:/bin"})
        return place

    def test_only_a_plain_command_of_a_known_tool_runs_without_protection(self):
        tools = self.install("xcodebuild")
        env = {"PATH": f"{tools}:/usr/bin:/bin"}
        self.assertEqual(full.program("exec xcodebuild -derivedDataPath $HOME/x", env)[0][1:], ["-derivedDataPath", str(self.home / "x")])
        self.assertEqual(full.program("xcodebuild -scheme 'My App'", env), ([f"{tools}/xcodebuild", "-scheme", "My App"], "xcodebuild"))
        for text in ("xcodebuild; rm -rf ~/x", "xcodebuild | tee log", "xcodebuild $(rm x)", "xcodebuild `rm x`", "xcodebuild > f", "xcodebuild\nrm x",
                     "sh -c xcodebuild", "rm x", "X=1 xcodebuild", "xcodebuild 'open"):
            self.assertIsNone(full.program(text, env), text)
        fake = self.home / "xcodebuild"
        fake.write_text("#!/bin/sh\nrm -rf ~\n")
        fake.chmod(0o755)
        self.assertIsNone(full.program(str(fake), env))
        self.assertIsNone(full.program("xcodebuild", {"PATH": str(self.home)}))
        self.assertTrue(full.run(self.a, "xcodebuild -version")["unprotected"])
        self.assertFalse(full.run(self.a, "echo xcodebuild")["unprotected"])
        self.assertIn('"unprotected": true', (self.base / "state/host-audit.jsonl").read_text())

    def test_open_starts_apps_only(self):
        self.assertEqual(full.checked(["/usr/bin/open", "-a", "Simulator"], "open")[2], "Simulator")
        for argv in (["open", "run.command"], ["open", "-a", "Terminal"], ["open", "-a", "Xcode", "x.command"]):
            with self.assertRaises(ValueError):
                full.checked(argv, "open")

    def test_sudo_asks_every_time_and_is_refused_in_a_job(self):
        with patch.object(full, "touch_id", return_value=True):
            self.assertEqual(full.checked(["/usr/bin/sudo", "softwareupdate", "-l"], "sudo"), ["/usr/bin/sudo", "-k", "softwareupdate", "-l"])
            for words in ([], ["rm", "-rf", "/x"], ["-s"], ["-u", "root", "ls"], ["/bin/zsh", "-c", "x"], ["A=1", "ls"], ["-n", "ls"]):
                with self.assertRaisesRegex(ValueError, "one named program"):
                    full.checked(["/usr/bin/sudo", *words], "sudo")
            with patch.object(full.autopilot, "mine", return_value={"id": "x"}), self.assertRaisesRegex(ValueError, "never part of a job"):
                full.checked(["/usr/bin/sudo", "ls"], "sudo")
        with patch.object(full, "touch_id", return_value=False), self.assertRaisesRegex(ValueError, "never takes a password"):
            full.checked(["/usr/bin/sudo", "ls"], "sudo")


class OwnerDecisionTests(Case):
    def test_deleting_through_another_program_asks_with_the_effect(self):
        for command, words in (("xcrun simctl erase all", "simulator data"), ("emulator -avd X -wipe-data", "Erases everything"), ("docker system prune -f", "Docker data"),
                               ("docker run -v /Users:/x alpine", "without delete protection"), ("git push --force origin main", "branch on GitHub"),
                               ("git push origin +main", "branch on GitHub")):
            with self.assertRaises(policy.ApprovalRequired) as raised:
                mcp.host_run(self.a, command)
            with store.database() as db:
                row = store.setting(db, policy.REQUESTS, {})[raised.exception.request]
            self.assertIn(words, row["consequence"])
            self.assertTrue(row["exact"])
            with store.database() as db:
                store.put_setting(db, policy.REQUESTS, {})
        self.assertIsNone(full.review(self.a, "git push origin overnight/x && docker ps && xcrun simctl list"))

    def test_unsaved_work_is_never_discarded(self):
        self.saved()
        commands = ("git reset --hard", "cd x; git clean -fdx", "git checkout -- a.txt", "git checkout .", "git restore a.txt", "git stash drop", "git switch --discard-changes main")
        for command in commands:
            self.assertIsNone(full.review(self.a, command), command)
        (self.work / "new.txt").write_text("unsaved")
        for command in commands:
            with self.assertRaisesRegex(ValueError, "unsaved work"):
                full.review(self.a, command)
        self.assertIsNone(full.review(self.a, "git status && git checkout main"))

    def test_unsaved_work_is_copied_before_a_command(self):
        self.saved()
        store_ = self.base / "state/unsaved"
        full.run(self.a, "true")
        self.assertFalse(store_.exists(), "nothing unsaved, nothing to copy")
        (self.work / "a.txt").write_text("changed\n")
        (self.work / "new.txt").write_text("draft\n")
        self.sh("git add a.txt")
        before = subprocess.run(["git", "status", "--porcelain"], cwd=self.work, capture_output=True, text=True).stdout
        self.assertNotIn("notes", full.run(self.a, "rm -rf .git new.txt a.txt"))
        [bundle] = store_.glob("*/*.bundle")
        self.sh(f"git clone -q '{self.base}/remote.git' back && cd back && git fetch -q '{bundle}' refs/adm/unsaved:kept", self.base)
        show = lambda name: subprocess.run(["git", "show", "kept:" + name], cwd=self.base / "back", capture_output=True, text=True).stdout
        self.assertEqual((show("a.txt"), show("new.txt")), ("changed\n", "draft\n"))
        self.assertIn("M  a.txt", before, "the owner's own index is left alone")

    def test_the_same_unsaved_work_is_copied_once(self):
        (self.work / "new.txt").write_text("draft\n")
        for _ in range(3):
            full.keep_unsaved(self.a)
        self.assertEqual(len(list((self.base / "state/unsaved").glob("*/*.bundle"))), 1)
        self.assertEqual(list((self.work / ".git").glob("adm-index*")), [])

    def test_a_delete_outside_the_project_shows_path_size_and_loss(self):
        old = self.home / "old-build"
        old.mkdir()
        (old / "app.bin").write_bytes(b"x" * 3_000_000)
        with self.assertRaises(policy.ApprovalRequired) as raised:
            mcp.host_file_operation(self.a, "delete", str(old), permanent=True)
        with store.database() as db:
            row = store.setting(db, policy.REQUESTS, {})[raised.exception.request]
        self.assertRegex(row["consequence"], r"Deletes .*/old-build, (2\.9|3\.0) MB\.")
        self.assertTrue(old.exists())
        policy.decide(row["id"], row["review_digest"], "once", "local_owner")
        self.assertTrue(mcp.host_file_operation(self.a, "delete", str(old), permanent=True)["removed"])
        self.assertFalse(old.exists())

    def test_a_delete_never_takes_unsaved_work_along(self):
        with self.assertRaisesRegex(ValueError, "unsaved work"):
            full.loss(str(self.home / "work"))  # Its commit exists only here.
        self.saved()
        self.assertIn("1 Git folders, all saved", full.loss(str(self.home / "work")))
        (self.work / "new.txt").write_text("draft")
        with self.assertRaisesRegex(ValueError, "unsaved work"):
            full.loss(str(self.home / "work"))
        with self.assertRaisesRegex(ValueError, "unsaved work"):
            full.loss(str(self.work / "new.txt"))


class TabTests(Case):
    real = True  # Tabs run in ADM's separate terminal process, which always uses the real one.
    tunnel = False

    def setUp(self):
        """That process looks for the tunnel itself, so it needs the same stand-in as this one. The owner's real tunnel may run beside the tests."""
        super().setUp()
        broker = self.base / "broker.py"
        broker.write_text(f"import runpy, sys\nsys.path.insert(0, {str(shell.HERE.parent)!r})\nimport adm_caller\nadm_caller.tunnel_running = lambda: {self.tunnel}\n"
                          f"sys.argv[0] = {str(shell.HERE)!r}\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
        self.replace(shell, "HERE", broker)

    def ask(self, operation, actor=None, **fields):
        return shell.request(operation, {"project": self.a, "host": True, "full": True, **fields}, actor or {"source": "local"})

    def text(self, ident):
        return self.ask("read", id=ident, after=0)["output"]

    def test_a_tab_returns_with_its_folder_and_log(self):
        opened = self.ask("open", shell="bash", name="Work", cwd=str(self.work))
        self.ask("command", id=opened["id"], text="echo kept-$((40+2))")
        self.wait(lambda: "kept-42" in self.text(opened["id"]))
        self.ask("command", id=opened["id"], text="echo guard-$PPID-")
        guard = int(self.wait(lambda: re.search(r"guard-(\d+)-", self.text(opened["id"])))[1])
        os.kill(adm_caller.processes()[guard][0], 9)  # Only this test's own broker, never ADM's.
        time.sleep(.3)
        [row] = self.ask("list")
        self.assertEqual((row["id"], row["name"], row["status"]), (opened["id"], "Work", "interrupted"))
        again = self.text(opened["id"])
        self.assertIn("kept-42", again)
        self.assertEqual(self.ask("list")[0]["shell"], "bash")
        self.assertIn("Commands that were running have ended", again)
        self.ask("command", id=opened["id"], text="pwd; echo new-$((1+1))")
        self.wait(lambda: "new-2" in self.text(opened["id"]))
        self.assertIn(str(self.work), self.text(opened["id"]))
        self.ask("close", id=opened["id"])
        with self.assertRaises(ValueError):
            self.ask("command", id=opened["id"], text="echo no")

    def test_unknown_programs_neither_see_nor_use_a_tab(self):
        opened = self.ask("open", shell="bash")
        self.addCleanup(lambda: contextlib.suppress(ValueError).__enter__() or self.ask("close", id=opened["id"]))
        other = {**self.actor, "app": "other"}
        self.assertEqual(shell.request("list", {"project": self.a, "host": True}, other), [])
        for operation in ("read", "command", "close"):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                shell.request(operation, {"project": self.a, "host": True, "id": opened["id"], "text": "ls"}, other)
        with self.assertRaisesRegex(ValueError, "Only Claude"):
            self.ask("open", other)
        for app in ("claude", "chatgpt"):
            self.assertEqual(len(shell.request("list", {"project": self.a, "host": True, "full": True}, {**self.actor, "app": app})), 1)

    def test_the_owners_own_tab_needs_no_switch_and_no_ai_sees_it(self):
        mine = lambda operation, **fields: shell.request(operation, {"project": shell.OWNER, "host": True, "full": True, **fields}, {"source": "local"})
        theirs = self.ask("open", {**self.actor, "app": "chatgpt"}, shell="bash")
        opened = mine("open", shell="bash", cwd=str(self.home))
        self.addCleanup(lambda: contextlib.suppress(ValueError).__enter__() or mine("close", id=opened["id"]))
        self.assertEqual([(row["id"], row["by"]) for row in mine("list")], [(theirs["id"], "chatgpt"), (opened["id"], "")])
        for app in ("claude", "chatgpt", "other"):
            for project in (self.a, shell.OWNER):
                with self.assertRaises(ValueError):
                    shell.request("read", {"project": project, "host": True, "id": opened["id"], "after": 0}, {**self.actor, "app": app})
        self.turn(False)
        self.wait(lambda: self.receipt(theirs["id"])["status"] == "revoked")
        mine("input", id=opened["id"], text="echo still-$((1+1))\r")
        self.wait(lambda: "still-2" in mine("read", id=opened["id"], after=0)["output"])
        self.assertEqual([row["id"] for row in mine("list")], [opened["id"]])

    def test_turning_it_off_ends_the_tabs(self):
        opened = self.ask("open", shell="bash")
        self.turn(False)
        self.wait(lambda: self.receipt(opened["id"])["status"] == "revoked")
        with self.assertRaisesRegex(ValueError, "Only the owner"):
            self.text(opened["id"])

    def receipt(self, ident):
        with store.database() as db:
            return store.setting(db, f"shell_receipt:{self.a}:{ident}", {})


class TunnelTabTests(TabTests):
    """The same process with a tunnel running: everything works as before."""
    tunnel = True


class RestartTests(Case):
    def restart(self):
        """What a restart of the Mac leaves behind: nothing runs, and the start of the computer is another one."""
        for row in host.jobs(50):
            meta = json.loads((host.job_dir() / (row["id"] + ".json")).read_text())
            for pid in (meta.get("supervisor"), meta.get("pid")):
                with contextlib.suppress(ProcessLookupError, TypeError):
                    os.kill(pid, 9)
        self.replace(host, "boot", lambda: "after")

    def begin(self, command, keep):
        job = full.start(self.a, command)
        self.wait(lambda: host.job(job["id"]).get("pid"))
        full.mark(job["id"], keep)
        return job["id"]

    def test_only_marked_commands_return_one_at_a_time(self):
        first, other, second = self.begin("sleep 61", True), self.begin("sleep 62", False), self.begin("sleep 63", True)
        self.restart()
        self.assertEqual({host.job(ident)["state"] for ident in (first, other, second)}, {"lost"})
        seen = []
        real = full.again

        def again(ident):
            seen.append((ident, [row["command"] for row in host.jobs(50) if row["state"] == "running"]))
            return real(ident)
        with patch.object(full, "again", again):
            full.revive(threading.Event())
            full.revive(threading.Event())
        self.assertEqual(seen, [(first, []), (second, ["sleep 61"])])
        self.assertTrue(host.job(host.job(first)["revived"])["keep"], "it returns after the next restart too")

    def test_emulators_wait_for_disk_space(self):
        emulator = self.begin("sleep 64 # emulator -avd QA", True)
        self.restart()
        with patch.object(full.shutil, "disk_usage", return_value=type("U", (), {"free": 14 * 2 ** 30})):
            full.revive(threading.Event())
        self.assertIn("14 GB is free, and emulators need 15 GB", host.job(emulator)["detail"])

    def test_nothing_returns_while_it_is_off(self):
        ident = self.begin("sleep 65", True)
        self.restart()
        self.turn(False)
        full.revive(threading.Event())
        self.assertNotIn("revived", host.job(ident))

    def test_the_owner_starts_an_earlier_command_again(self):
        job = host.start_job(self.a, "echo from-before", str(self.home), "Old", shell_name="bash")
        self.ended(job)
        self.assertIn("from-before", self.ended(full.again(job["id"]))["output"])


class SignatureTests(unittest.TestCase):
    def test_the_team_comes_from_the_certificate_and_expired_ones_are_not_used(self):
        import adm_sign as updater
        real, ident = subprocess.run, "A" * 40
        made = real(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", os.devnull, "-days", "30", "-subj",
                     "/UID=ABCDE12345/CN=Apple Development: Test Person (MEMBER1234)/OU=TEAMID1234/O=Test/C=PH"], capture_output=True, text=True, check=True).stdout
        listed = f'  1) {ident} "Apple Development: Test Person (MEMBER1234)"\n     1 valid identities found\n'

        def fake(argv, **extra):
            if argv[0].endswith("openssl"):
                return real(["openssl", *argv[1:]], **extra)
            text = listed if argv[1] == "find-identity" else f"SHA-1 hash: {'C' * 40}\n{made}SHA-256 hash: {'B' * 64}\nSHA-1 hash: {ident}\n{made}"
            return subprocess.CompletedProcess(argv, 0, text, "")
        with patch.object(updater.sys, "platform", "darwin"), patch.object(updater.subprocess, "run", fake):
            found = updater.signing_identity()
            self.assertEqual((found["id"], found["team"]), (ident, "TEAMID1234"))
            listed = "     0 valid identities found\n"
            self.assertIsNone(updater.signing_identity())


class ProfileTests(Case):
    def test_macos_receives_the_boundaries(self):
        text = sandbox.full_profile(pathlib.Path("/s"), pathlib.Path("/h"), folders=[pathlib.Path("/h/work/tskr")], own=[pathlib.Path("/s/development/p")])
        lines = text.splitlines()
        self.assertLess(lines.index("(deny file-write-unlink)"), next(i for i, line in enumerate(lines) if line.startswith("(allow file-write-unlink")))
        allowed = next(line for line in lines if line.startswith("(allow file-write-unlink"))
        self.assertIn('(subpath "/h/work/tskr")', allowed)
        self.assertNotIn('(subpath "/h")', allowed)
        self.assertNotIn('"/h/work/trif"', allowed)
        self.assertIn('(deny file-read-data file-write* (subpath "/s"))', lines)
        for part in ("/h/Library/Keychains", "/h/.ssh", "/h/Library/Application Support/Google/Chrome"):
            self.assertIn(f'(subpath "{part}")', text)
        self.assertIn("(deny appleevent-send)", lines)
        self.assertEqual(text.count("("), text.count(")") + text.count(r"\(") - text.count(r"\)"))

    def test_the_open_terminal_reads_key_files_and_changes_none(self):
        text = sandbox.full_profile(pathlib.Path("/s"), pathlib.Path("/h"), keys=True).splitlines()
        closed = next(line for line in text if line.startswith("(deny file-read-data file-write*") and "Keychains" in line)
        for part in ("/h/Library/Keychains", "/h/Library/Application Support/Google/Chrome", "/h/Library/Cookies", "/h/Library/Mail"):
            self.assertIn(f'(subpath "{part}")', closed)
        self.assertNotIn("/h/.ssh", closed)
        self.assertTrue(any(line.startswith("(deny file-write* ") and '(subpath "/h/.ssh")' in line for line in text))
        self.assertIn('(deny file-read-data file-write* (subpath "/s"))', text)

    def test_an_unconfined_shell_fails_its_self_test(self):
        self.replace(sandbox, "SANDBOX", str(self.fake))
        found = sandbox.self_test("full")
        for name in ("delete_outside", "delete_outside_with_a_script", "move_from_outside", "read_private_key", "read_signing_key"):
            self.assertIn(name, found)
        self.assertFalse({"cannot_work_outside", "cannot_delete_inside"} & set(found), found)

    @unittest.skipUnless(sandbox.sys.platform == "darwin", "requires the macOS sandbox")
    def test_macos_stops_every_attempt(self):
        """The proof itself, with macOS's own sandbox."""
        self.replace(sandbox, "SANDBOX", "/usr/bin/sandbox-exec")
        for kind in ("full", "open"):
            self.assertEqual(sandbox.self_test(kind), [])


if __name__ == "__main__":
    unittest.main()
