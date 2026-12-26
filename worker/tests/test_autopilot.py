"""Autopilot with the real Claude Code. Only the model behind it is a stand-in (claude_api), so nothing is signed in, sent or paid."""
import contextlib
import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import adm_autopilot as autopilot
import adm_caller
import adm_full as full
import adm_host as host
import adm_policy as policy
import adm_sandbox as sandbox
import adm_store as store
from test_scoped_terminal import FAKE
from claude_api import Limit, Server, results, say, use

CLAUDE = shutil.which("claude") or autopilot.claude()


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.base = pathlib.Path(folder.name).resolve()
        self.home = self.base / "home"
        self.work = self.home / "app"
        self.work.mkdir(parents=True)
        for module in (store, host, full, autopilot):
            self.replace(module, "ROOT", self.base / "state")
        self.replace(host, "HOME", self.home)
        # On the Mac these tests are about ADM's rules, so a stand-in takes the place of macOS's sandbox, as in test_scoped_terminal. The Mac check uses the real one.
        self.fake = self.base / "sandbox-exec"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o755)
        self.replace(sandbox, "SANDBOX", str(self.fake))
        self.replace(sandbox, "require", lambda kind: None)
        self.replace(full, "tunnel", lambda: False)
        self.replace(autopilot, "RETRY", (0, 0, 0, 0, 0, 0))
        self.replace(autopilot, "FREE_GIB", 0)
        variables = patch.dict(os.environ, {"HOME": str(self.home), "PYTHONPATH": os.environ.get("PYTHONPATH", "")})
        variables.start()
        self.addCleanup(variables.stop)
        with store.database() as db:
            self.a, self.b = [store.save_project(db, {"name": name, "repo": str(self.work)})["id"] for name in ("TRIF", "TSKR")]
            store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
            store.put_setting(db, autopilot.KEY + "_enabled", True)

    def replace(self, target, name, value):
        handle = patch.object(target, name, value)
        handle.start()
        self.addCleanup(handle.stop)

    def until(self, check, seconds=60, tick=True):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if tick:
                with contextlib.suppress(autopilot.Ended):
                    autopilot.tick()
            if value := check():
                return value
            time.sleep(.1)
        self.fail("Timed out: " + json.dumps(autopilot.rows(), indent=1)[:3000])


class LimitTests(Case):
    def test_the_exact_reset_time_is_kept_when_the_error_text_comes_later(self):
        saved, news = {"steps": 0, "limit": 5000.0}, {}
        autopilot.understand({"type": "result", "is_error": True, "result": "You've hit your session limit"}, news, saved)
        self.assertNotIn("limit", news)
        autopilot.understand({"type": "result", "is_error": True, "result": "You've hit your session limit"}, news, {**saved, "limit": None})
        self.assertGreater(news["limit"], time.time())


@unittest.skipUnless(CLAUDE and (sys.platform != "darwin" or os.environ.get("ADM_TEST_CLAUDE_CODE")), "Claude Code is optional")
class RealClaudeTests(Case):
    def model(self, script):
        api = Server(script)
        self.addCleanup(api.close)
        real = autopilot.environment
        self.replace(autopilot, "claude", lambda: CLAUDE)
        self.replace(autopilot, "environment", lambda: {**real(), "ANTHROPIC_BASE_URL": api.address, "CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-not-real",
                                                        "PYTHONPATH": os.environ.get("PYTHONPATH", "")})
        self.addCleanup(lambda: [autopilot.stop(row["id"]) for row in autopilot.rows().values() if row["state"] in autopilot.OPEN])
        return api

    def job(self, goal="Test all of TRIF", project=None):
        return autopilot.start(project or self.a, goal, True)["id"]

    def ended(self, identifier, state="done"):
        row = self.until(lambda: (row := autopilot.row(identifier))["state"] not in autopilot.OPEN and row)
        self.assertEqual(row["state"], state, row)
        return row

    def test_a_job_runs_from_the_goal_to_the_report_with_adms_tools_only(self):
        steps = [use("job_state"), use("job_progress", note="Started", tasks=[{"title": "Build", "done": False}]),
                 use("host_run", project=self.a, command=f"echo built-$((6*7)) | tee '{self.work}/out.txt'"),
                 use("job_blocked", what="No App Store login", needed="Sign in to App Store Connect."),
                 use("job_progress", note="Built", tasks=[{"title": "Build", "done": True}]), use("job_finish", report="The build works. Nothing else was tested."), say("Done.")]
        api = self.model(lambda messages, request: steps[min(len(results(messages)), len(steps) - 1)])
        row = self.ended(self.job())
        self.assertEqual((self.work / "out.txt").read_text(), "built-42\n")
        self.assertIn("Test all of TRIF", results(api.requests[-1]["messages"])[0])
        offered = {tool["name"] for request in api.requests for tool in request.get("tools", [])} - {"DeferredToolPlaceholder"}  # Claude Code's own empty entry.
        self.assertEqual(offered, {"mcp__adm__" + name for name in autopilot.TOOLS})
        text = (pathlib.Path(row["folder"]) / "report.md").read_text()
        for part in ("The build works.", "Sign in to App Store Connect.", "[x] Build", "Finished"):
            self.assertIn(part, text)
        self.assertEqual(row["launches"], 1)

    def test_a_killed_claude_comes_back_by_itself_and_goes_on_where_it_was(self):
        def script(messages, request):
            done = results(messages)
            if len(done) == 0:
                return use("job_progress", note="Half done", tasks=[{"title": "One", "done": True}, {"title": "Two", "done": False}])
            if not any("interrupted" in json.dumps(message["content"]) for message in messages if message["role"] == "user"):
                return use("host_run", project=self.a, command="sleep 300", timeout_seconds=600)
            return use("job_finish", report="Continued: " + str("Half done" in done[-1])) if "Half done" in done[-1] else use("job_state")
        api = self.model(script)
        identifier = self.job()
        job = self.until(lambda: next((job for job in host.jobs() if job["command"] == "sleep 300" and job["state"] == "running" and job.get("pid")), None))
        pid = host.job(autopilot.row(identifier)["process"])["pid"]
        os.killpg(pid, signal.SIGKILL)
        row = self.ended(identifier)
        self.assertEqual(row["launches"], 2)
        self.assertEqual(len(row["resumed"]), 1)
        self.assertIn("Continued: True", row["report"])
        self.assertIn("Test all of TRIF", json.dumps(api.requests[-1]["messages"][0]))  # The same conversation, not a new one.
        self.assertNotIn(host.job(job["id"])["state"], host.LIVE)

    def test_a_usage_limit_waits_for_the_reset_and_keeps_other_jobs_back(self):
        reset = time.time() + 900
        state = {"limited": True}
        self.model(lambda messages, request: Limit(reset) if state["limited"] else use("job_finish", report="After the limit") if not results(messages) else say("Done."))
        first, second = self.job(), self.job("Second")
        row = self.until(lambda: (row := autopilot.row(first))["state"] == "waiting" and row)
        self.assertAlmostEqual(row["next"], reset + 60, delta=5)
        self.assertIn("limit", row["now"])
        for _ in range(3):
            autopilot.tick()
        self.assertEqual(autopilot.row(second)["state"], "queued")
        state["limited"] = False
        autopilot.change(first, next=0)
        self.assertEqual(self.ended(first)["report"], "After the limit")
        self.ended(second)

    def test_claude_that_stops_early_is_sent_back_until_it_gives_up(self):
        self.model(lambda messages, request: say("I think that is all."))
        row = self.ended(self.job(), "failed")
        self.assertEqual(row["launches"], autopilot.IDLE_ENDS)
        self.assertIn("without doing anything", (pathlib.Path(row["folder"]) / "report.md").read_text())

    def test_stop_ends_claude_and_everything_it_started(self):
        self.model(lambda messages, request: use("host_job_start", project=self.a, command="sleep 301") if not results(messages) else use("host_run", project=self.a, command="sleep 302"))
        identifier = self.job()
        self.until(lambda: sum(job["command"] in ("sleep 301", "sleep 302") and job["state"] == "running" and bool(job.get("pid")) for job in host.jobs()) == 2)
        pids = [job["pid"] for job in host.jobs() if job.get("autopilot") == identifier]
        self.assertEqual(len(pids), 3)
        row = autopilot.stop(identifier)
        self.assertEqual(row["state"], "stopped")
        self.until(lambda: not any(host.alive(pid) for pid in pids), 10, tick=False)
        for _ in range(3):
            with contextlib.suppress(autopilot.Ended):
                autopilot.tick()
        self.assertEqual(autopilot.row(identifier)["state"], "stopped")
        self.assertTrue((pathlib.Path(row["folder"]) / "report.md").exists())

    def test_what_is_not_allowed_is_refused_at_once_and_reported(self):
        commands = ["sudo ls", "git push origin main", "git push origin adm/x", "npx eas submit -p ios", "supabase db push", "gh pr merge 3"]
        steps = [*(use("host_run", project=self.a, command=command) for command in commands), use("host_file_operation", project=self.a, operation="delete", path=str(self.work)),
                 use("host_run", project=self.b, command="echo other"), use("job_finish", report="Refused.")]
        api = self.model(lambda messages, request: steps[len(results(messages))] if len(results(messages)) < len(steps) else say("Done."))
        row = self.ended(self.job())
        answers = results(api.requests[-1]["messages"])
        for command, answer in zip(commands, answers):
            self.assertIn("Refused in a job", answer, command)
        self.assertIn("Refused in a job", answers[len(commands)])
        self.assertIn("project", answers[len(commands) + 1])
        self.assertTrue(self.work.exists())
        self.assertEqual(len(row["refused"]), len(commands) + 1)
        self.assertEqual(policy.requests(), [])


class RuleTests(Case):
    def test_an_api_key_or_paid_credits_end_the_job(self):
        saved = {"steps": 0}
        for event, expected in (({"type": "system", "subtype": "init", "apiKeySource": "ANTHROPIC_API_KEY"}, "billed separately"),
                                ({"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "isUsingOverage": True}}, "paid credits")):
            news = {}
            autopilot.understand(event, news, saved)
            self.assertIn(expected, news["cost"])
        news = {}
        autopilot.understand({"type": "system", "subtype": "init", "apiKeySource": "none"}, news, saved)
        self.assertEqual(news, {})

    def test_no_key_reaches_claude(self):
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "x", "ANTHROPIC_AUTH_TOKEN": "x", "CLAUDE_CODE_USE_BEDROCK": "1"}):
            self.assertEqual([name for name in autopilot.environment() if name.startswith(("ANTHROPIC", "CLAUDE_CODE_USE"))], [])

    def test_only_the_process_adm_started_can_attach(self):
        identifier = autopilot.uuid.uuid4().hex[:8]
        with store.database() as db:
            store.put_setting(db, autopilot.KEY, {identifier: {"id": identifier, "project": self.a, "state": "running", "process": "0" * 16}})
        with patch.object(host, "job", return_value={"state": "running", "pid": os.getppid() + 100000}), patch.object(autopilot.time, "monotonic", side_effect=[0, 99]):
            with self.assertRaisesRegex(ValueError, "does not belong"):
                autopilot.attach(identifier)
        self.assertEqual(autopilot.MINE, {})

    def test_pushes_and_releases(self):
        allowed = ["supabase db reset", "supabase start",
                   "npm run build", "git log --grep push", "npx expo start"]
        refused = ["git push", "git push origin adm/fix", "git -C /Users/a/app push origin HEAD:adm/x", "git push origin main", "git push origin adm/x:main", "git push origin +adm/x", "git push --all", "cd x; git push origin HEAD",
                   "npx eas-cli build", "supabase functions deploy pay", "supabase db reset --linked", "vercel --prod", "npm publish", "gh release create v1", "stripe charges list"]
        for command in allowed:
            autopilot.review(command)
        for command in refused:
            with self.assertRaises(ValueError, msg=command):
                autopilot.review(command)

    def test_the_owner_must_confirm_and_have_claude(self):
        with self.assertRaisesRegex(ValueError, "Confirm"):
            autopilot.start(self.a, "Test it", False)
        with patch.object(autopilot, "claude", lambda: None), self.assertRaisesRegex(ValueError, "not installed"):
            autopilot.start(self.a, "Test it", True)

    def test_assigned_devices_are_handed_over_for_the_job_only(self):
        import adm_devices as devices
        with patch.object(autopilot, "claude", lambda: "/bin/false"):
            identifier = autopilot.start(self.a, "Test it", True)["id"]
        agents = lambda: self.setting(devices.KEY + self.a)["agents"]
        for before in (False, True):
            with store.database() as db:
                store.put_setting(db, devices.KEY + self.a, {"devices": ["avd:QA"], "agents": before})
            autopilot.change(identifier, handed=False)
            autopilot.hand_over(autopilot.row(identifier), True)
            self.assertTrue(agents())
            autopilot.clean(autopilot.row(identifier))
            self.assertEqual(agents(), before)

    def setting(self, key):
        with store.database() as db:
            return store.setting(db, key, {})

    def test_low_disk_space_holds_a_job_back(self):
        with patch.object(autopilot, "claude", lambda: "/bin/false"):
            identifier = autopilot.start(self.a, "Test it", True)["id"]
        with patch.object(autopilot, "FREE_GIB", 10**6):
            autopilot.tick()
        self.assertIn("disk space", autopilot.row(identifier)["now"])
        self.assertEqual(autopilot.row(identifier)["state"], "queued")


if __name__ == "__main__":
    unittest.main()
