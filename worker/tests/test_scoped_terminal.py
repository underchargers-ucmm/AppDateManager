"""Two terminals: scoped work runs without approval inside OS boundaries; Mac-wide work needs a timed window."""
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import adm_files as files
import adm_host as host
import adm_permissions as permissions
import adm_policy as policy
import adm_resources as resources
import adm_sandbox as sandbox
import adm_scoped as scoped
import adm_shell
import adm_store as store
import adm_worker as worker
from test_policy import PROFILE

FAKE = """#!/bin/bash
# Stands in for sandbox-exec: records the profile and runs the command without any confinement.
printf '%s' "$2" > "$(dirname "$0")/profile"; shift 2; exec "$@"
"""


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = pathlib.Path(folder.name).resolve()
        self.home, root = self.base / "home", self.base / "state"
        (self.home / "work/tskr").mkdir(parents=True)
        (self.home / "work/trif").mkdir()
        self.fake = self.base / "sandbox"
        self.fake.write_text(FAKE)
        self.fake.chmod(0o755)
        for module in (store, worker, host, files, adm_shell, resources, sandbox, scoped):
            self.replace(module, "ROOT", root)
        self.replace(sandbox, "SANDBOX", str(self.fake))
        self.replace(host, "HOME", self.home)
        env = patch.dict(os.environ, {"HOME": str(self.home), "ADM_DATA_DIR": str(root)})
        env.start()
        self.addCleanup(env.stop)
        with store.database() as db:
            self.a, self.b = [store.save_project(db, {"name": n, "repo": folder.name})["id"] for n in ("TSKR", "TRIF")]
            store.put_setting(db, "owner_host_access", {"enabled": True, "revision": 1})
        permissions.save(PROFILE, {self.a: ["host_terminal", "host_files", "maintain_adm", "scoped_terminal"]}, 0)
        self.actor = {"source": "mcp", "profile": PROFILE, "legacy": [], "allowed": []}

    def replace(self, target, name, value):
        handle = patch.object(target, name, value)
        handle.start()
        self.addCleanup(handle.stop)

    def profile(self):
        return (self.base / "profile").read_text()

    def delegate(self, project=None, **fields):
        project = project or self.a
        with store.database() as db:
            revision = scoped.config(db, project)["revision"]
        return scoped.configure(project, {"enabled": True, "folders": [str(self.home / "work/tskr")], **fields}, revision, True)

    def proven(self):
        self.replace(sandbox, "require", lambda kind: None)


class SelfTestTests(Case):
    def test_an_unconfined_shell_fails_the_self_test(self):
        for kind in ("scoped", "guarded"):
            escapes = sandbox.self_test(kind)
            self.assertTrue({"read_private_state", "write_private_state", "create_private_state", "hardlink_private_state",
                             "symlink_private_state", "move_private_state", "plant_shell_startup", "replace_trusted_tool"} <= set(escapes), escapes)
        self.assertTrue({"write_outside", "read_outside", "write_git_hook", "reach_local_service"} <= set(sandbox.self_test("scoped")))
        if __import__("shutil").which("nc"):
            self.assertIn("reach_unix_socket", sandbox.self_test("guarded"))

    def test_a_profile_that_does_not_start_is_not_a_pass(self):
        self.fake.write_text("#!/bin/bash\nexit 65\n")
        self.assertEqual(sandbox.self_test("scoped"), ["sandbox_does_not_start"])
        self.replace(sandbox, "SANDBOX", "/missing")
        self.assertEqual(sandbox.self_test("scoped"), ["sandbox_unavailable"])

    def test_unproven_isolation_refuses_scoped_guarded_and_build_commands(self):
        self.replace(sandbox, "_passed", {})
        self.delegate()
        with self.assertRaisesRegex(ValueError, "isolation could not be proven"):
            scoped.run(self.a, "true")
        with patch.object(sandbox.sys, "platform", "darwin"), self.assertRaisesRegex(ValueError, "isolation could not be proven"):
            sandbox.guarded(["true"])

    def test_result_is_kept_until_the_profile_or_system_changes(self):
        self.replace(sandbox, "_passed", {})
        with patch.object(sandbox, "self_test", return_value=[]) as test:
            sandbox.verified("scoped")
            sandbox._passed.clear()
            sandbox.verified("scoped")
            self.assertEqual(test.call_count, 1)
            sandbox._passed.clear()
            with patch.object(sandbox.platform, "mac_ver", return_value=("99.0", ("", "", ""), "")):
                sandbox.verified("scoped")
            self.assertEqual(test.call_count, 2)

    @unittest.skipUnless(sys.platform == "darwin", "requires the macOS sandbox")
    def test_native_isolation_stops_every_escape(self):
        self.replace(sandbox, "SANDBOX", "/usr/bin/sandbox-exec")
        for kind in ("scoped", "guarded"):
            self.assertEqual(sandbox.self_test(kind), [], kind)

    @unittest.skipUnless(sys.platform == "darwin", "requires the macOS sandbox")
    def test_public_certificate_lists_are_readable_and_private_keys_are_not(self):
        """Without the public list, Git, curl and pip cannot verify any HTTPS server."""
        work = self.home / "work/tskr"
        bundle, key, outside = work / "venv/certifi/cacert.pem", work / "cakey.pem", self.home / "work/trif/certifi/cacert.pem"
        for path in (bundle, key, outside):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
        profile = sandbox.policy(work, self.home / "own", (), network="internet")
        read = lambda path: subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, "/bin/cat", str(path)], capture_output=True).returncode == 0
        self.assertEqual([read(path) for path in ("/private/etc/ssl/cert.pem", bundle, key, outside)], [True, True, False, False])


    def test_both_profiles_refuse_the_launcher_programs_after_every_allow(self):
        scoped_profile = sandbox.policy("/w", "/h", (), network="internet_and_local")
        guard = sandbox.guard_profile(pathlib.Path("/s"), pathlib.Path("/h"))
        for profile in (scoped_profile, guard):
            deny = profile.index('(deny process-exec (literal "/bin/launchctl")')
            self.assertGreater(deny, profile.rfind("(allow process-exec"))
            self.assertIn('"/usr/bin/osascript"', profile[deny:])

    def test_unix_sockets_are_closed_by_kind_not_by_path_filters(self):
        # On macOS 26 a literal or subpath filter does not match a Unix socket, so it would protect nothing.
        for profile in (sandbox.policy("/w", "/h", (), network="internet"), sandbox.guard_profile(pathlib.Path("/s"), pathlib.Path("/h"))):
            for line in profile.splitlines():
                if "network-outbound" in line:
                    self.assertNotRegex(line, r"network-outbound \((literal|subpath|regex)")
        self.assertIn("(deny network-outbound (remote unix-socket))", sandbox.guard_profile(pathlib.Path("/s"), pathlib.Path("/h")))

    def test_the_second_pass_removes_only_the_program_list(self):
        """It proves the system itself refuses launchd and Apple Events, for code that does not need those programs."""
        for build in (lambda **o: sandbox.policy("/w", "/h", (), network="internet", **o),
                      lambda **o: sandbox.guard_profile(pathlib.Path("/s"), pathlib.Path("/h"), **o)):
            full, bare = build(), build(launchers=True)
            self.assertEqual(set(full.splitlines()) - set(bare.splitlines()), {sandbox.NO_LAUNCHERS})

    def test_project_scripts_cannot_use_simulators_and_owner_windows_can(self):
        with patch.object(sandbox.sys, "platform", "darwin"), patch.dict(sandbox._passed, {"guarded": True}):
            self.assertIn("CoreSimulatorService", sandbox.guarded(["true"])[2])
            self.assertNotIn("CoreSimulatorService", sandbox.guarded(["true"], simulators=True)[2])

    def test_guarded_gradle_does_not_join_a_daemon_outside_the_boundary(self):
        with patch.object(sandbox.sys, "platform", "darwin"), patch.dict(sandbox._passed, {"guarded": True}), \
                patch.dict(os.environ, {"GRADLE_OPTS": "-Xmx1g"}):
            argv = sandbox.guarded(["/bin/sh", "-c", 'echo "$GRADLE_OPTS|$1"', "sh", "two words"])
            output = subprocess.run(argv, capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(output, f"-Xmx1g -Dorg.gradle.daemon.registry.base={pathlib.Path.home().resolve() / '.gradle/adm-daemon'}|two words")
        self.assertIn(".gradle/daemon", argv[2])


class IosBuildTests(Case):
    """Xcode builds are not isolated, so no standing permission may start one."""
    def setUp(self):
        super().setUp()
        permissions.save(PROFILE, {self.a: ["start_build", "retry_build", "run_tests"]}, 1)

    def test_every_ios_build_needs_its_own_decision(self):
        import mcp_server as server
        for name, value in (("PROFILE", PROFILE), ("START_VERSION", server.bundle_version())):
            self.replace(server, name, value)
        queued = []
        self.replace(server, "worker_call", lambda action, data: queued.append((action, data)) or 7)
        policy.save_rule({"mode": "allow", "project": self.a, "operation": "start_build"}, True)
        server.start_build(self.a, "a" * 40)
        self.assertEqual(len(queued), 1)
        with store.database() as db:
            project = store.project_row(db, self.a)
            ios = store.queue(db, project, "build", {"sha": "a" * 40, "format": "ios-app"})
            apk = store.queue(db, project, "build", {"sha": "b" * 40, "format": "apk"})
        for start in (lambda: server.start_build(self.a, "a" * 40, format="ios-app"), lambda: server.retry_build(ios),
                      lambda: server.queue_project_checks(self.a, "a" * 40, ["tests", "build"], "ios-app")):
            with self.assertRaises(policy.ApprovalRequired):
                start()
        self.assertEqual(len(queued), 1)
        server.retry_build(apk)
        server.queue_project_checks(self.a, "a" * 40, ["tests"], "ios-app")
        row = next(row for row in policy.requests() if row["operation"] == "start_build")
        self.assertEqual((policy.choices(row, "local_owner"), row["risk"]), (["once", "reject"], "high"))
        self.assertIn("without isolation", row["consequence"])

    def test_an_older_version_does_not_get_ios_builds_back(self):
        with store.database() as db:
            self.assertIn("start_build", policy.unattended(db, self.a, self.actor))
            project = store.project_row(db, self.a)
            store.save_project(db, {**project, "adapter": "expo", "env": {
                "IOS_BUNDLE_IDENTIFIER": "com.example.app", "IOS_DEVELOPMENT_TEAM": "ABCDE12345",
                "IOS_DEVICE_UDID": "0" * 40, "IOS_SCHEME": "App"}})
            kept = policy.unattended(db, self.a, self.actor)
        self.assertEqual(kept & {"start_build", "retry_build", "run_tests"}, {"run_tests"})


class BoundaryTests(Case):
    def test_only_real_project_folders_can_be_delegated(self):
        (self.home / "Library/LaunchAgents").mkdir(parents=True)
        (self.home / ".ssh").mkdir()
        link = self.home / "work/link"
        link.symlink_to(self.home)
        for bad in (self.home, "/", "/etc", self.home / "Library", self.home / ".ssh", self.base / "state", self.base, link, "missing", ""):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.delegate(folders=[str(bad)])
        for bad in ({"commands": ["/bin/sh"]}, {"commands": ["npm install"]}, {"network": "everything"}, {"unknown": 1}):
            with self.assertRaises(ValueError, msg=str(bad)):
                self.delegate(**bad)

    def test_projects_cannot_share_a_folder(self):
        self.delegate()
        (self.home / "work/tskr/app").mkdir()
        with self.assertRaisesRegex(ValueError, "TSKR already uses"):
            self.delegate(self.b, folders=[str(self.home / "work/tskr/app")])

    def test_agents_cannot_change_boundaries(self):
        for action in ("scoped_terminal_status", "scoped_terminal_save"):
            with self.assertRaisesRegex(ValueError, "local"):
                worker.call(action, {"project": self.a, "_actor": self.actor})
        with self.assertRaises(ValueError):
            scoped.configure(self.a, {"enabled": True}, 0, False)

    def test_the_operating_system_receives_the_boundaries(self):
        self.proven()
        self.delegate(commands=["cat", "ls"], network="off")
        job = scoped.run(self.a, "echo hello; ls")
        self.assertEqual((job["exit_code"], job["output"].splitlines()[0]), (0, "hello"))
        profile = self.profile()
        self.assertIn("(deny default)", profile)
        self.assertIn(str(self.home / "work/tskr"), profile)
        self.assertNotIn("work/trif", profile)
        self.assertNotIn("network-outbound", profile)
        runnable = next(line for line in profile.splitlines() if line.startswith("(allow process-exec"))
        self.assertNotIn("subpath", runnable)
        self.assertIn("cat", runnable)
        self.assertNotIn("curl", runnable)
        self.delegate(network="internet")
        scoped.run(self.a, "true")
        self.assertIn('(deny network-outbound (remote ip "localhost:*"))', self.profile())
        self.assertNotIn("network-inbound", self.profile())

    @unittest.skipUnless(sys.platform == "darwin", "requires the macOS sandbox")
    def test_git_works_inside_the_real_boundaries(self):
        """Apple's /usr/bin/git only looks up the real one, through Xcode files that stay closed here."""
        self.proven()
        self.replace(sandbox, "SANDBOX", "/usr/bin/sandbox-exec")
        repo = self.home / "work/tskr"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        commit = "echo x > a && git add a && git -c user.name=a -c user.email=a@example.invalid commit -qm x && git log --oneline | wc -l"
        with patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            for commands in ([], ["cat", "git", "wc"]):
                self.delegate(commands=commands, network="internet_and_local")
                job = scoped.run(self.a, commit if not commands else commit.replace("echo x", "echo y"))
                self.assertEqual((job["exit_code"], job["output"].strip()), (0, "2" if commands else "1"), job["output"])
                # A closed port answers at once. The message shows that Git could start its own HTTPS helper.
                self.assertIn("connect", scoped.run(self.a, "git ls-remote https://127.0.0.1:1/x.git")["output"])

    def test_no_credentials_or_owner_home_reach_the_command(self):
        self.proven()
        self.delegate()
        with patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_" + "a" * 36, "SSH_AUTH_SOCK": "/tmp/agent"}):
            output = scoped.run(self.a, "env")["output"]
        self.assertNotIn("GITHUB_TOKEN", output)
        self.assertNotIn("SSH_AUTH_SOCK", output)
        self.assertNotIn(f"HOME={self.home}\n", output)

    def test_working_folder_disabled_state_and_job_scope(self):
        self.proven()
        with self.assertRaisesRegex(ValueError, "not enabled"):
            scoped.run(self.a, "true")
        self.delegate()
        for bad in ("/", str(self.home / "work/trif"), "../trif"):
            with self.assertRaisesRegex(ValueError, "working folder"):
                scoped.run(self.a, "true", bad)
        job = scoped.run(self.a, "true")
        with self.assertRaises(ValueError):
            scoped.read(self.b, job["id"])
        other = host.start_job(self.a, "true")
        with self.assertRaises(ValueError):
            scoped.read(self.a, other["id"])

    def test_timeout_stops_the_whole_command(self):
        self.proven()
        self.delegate()
        started = time.monotonic()
        self.assertEqual(scoped.run(self.a, "sleep 30", timeout=1)["state"], "timed_out")
        self.assertLess(time.monotonic() - started, 6)


class HostWindowTests(Case):
    def gate(self, tool="host_run", operation="host_terminal", reads=False, **arguments):
        return policy.gate(self.actor, self.a, operation, tool, arguments or {"command": "ls"}, "s1", "Claude", reads=reads)

    def test_host_access_asks_reads_and_stops_do_not(self):
        for tool, operation in (("host_run", "host_terminal"), ("host_write", "host_files"), ("host_job_start", "host_terminal")):
            with self.assertRaises(policy.ApprovalRequired):
                self.gate(tool, operation)
        self.assertIsNone(self.gate("host_read", "host_files", reads=True))
        self.assertIsNone(self.gate("host_job_cancel"))
        self.assertIsNone(policy.gate(self.actor, self.a, "host_terminal", "native_terminal", {"operation": "interrupt"}, "s1", "x"))
        self.assertIsNone(self.gate("dev_run", "scoped_terminal"))

    def window(self):
        with self.assertRaises(policy.ApprovalRequired):
            self.gate()
        row = policy.requests()[0]
        self.assertEqual(policy.choices(row, "local_owner"), ["once", "window", "reject"])
        policy.decide(row["id"], row["review_digest"], "window", "local_owner")

    def test_a_window_ends_and_limits_what_it_started(self):
        self.window()
        self.assertIsNone(self.gate(command="anything"))
        self.assertTrue(3590 <= policy.window_left(self.actor, self.a, "host_terminal", "s1") <= 3600)
        with self.assertRaises(policy.ApprovalRequired):
            policy.gate(self.actor, self.a, "host_terminal", "host_run", {"command": "ls"}, "another", "Claude")
        with patch.object(policy.time, "time", return_value=time.time() + 3601), self.assertRaises(policy.ApprovalRequired):
            self.gate(command="later")

    def test_permanent_host_access_cannot_be_saved(self):
        rule = {"mode": "allow", "project": self.a, "operation": "host_terminal"}
        for expires in (None, time.time() + 2 * 86400):
            with self.assertRaisesRegex(ValueError, "24 hours"):
                policy.save_rule({**rule, "expires": expires}, True)
        policy.save_rule({**rule, "expires": time.time() + 8 * 3600}, True)
        self.assertIsNone(self.gate())

    def test_replacing_adm_always_asks(self):
        policy.save_rule({"mode": "allow", "project": self.a, "operation": "maintain_adm"}, True)
        self.assertIsNone(self.gate("get_adm_health", "maintain_adm", reads=True))
        with self.assertRaises(policy.ApprovalRequired):
            self.gate("start_adm_self_update", "maintain_adm")
        self.assertEqual(policy.choices(policy.requests()[0], "local_owner"), ["once", "reject"])

    def test_host_file_tools_cannot_plant_startup_code(self):
        for path in ("~/.zshrc", "~/Library/LaunchAgents/x.plist", "~/.gitconfig", "~/.ssh/config",
                     "~/library/launchagents/x.plist", "~/.ZSHRC", "~/.SSH/config", "~/Library/keychains/login.keychain-db"):
            with self.assertRaises(ValueError, msg=path):
                host.write(self.a, path, "x")
        archive = self.home / "a.zip"
        host.operate(self.a, "archive", str(self.home / "work"), str(archive))
        with self.assertRaisesRegex(ValueError, "yourself on the Mac"):
            host.operate(self.a, "extract", str(archive), str(self.home))
        host.write(self.a, "~/work/tskr/ok.txt", "fine")


class PathIdentityTests(Case):
    def test_another_spelling_of_a_protected_folder_is_still_protected(self):
        private = self.home / "Private/State"
        private.mkdir(parents=True)
        (private / "jobs.sqlite").write_text("secret")
        with patch.object(host, "ROOT", private):
            for spelling in ("~/private/state/jobs.sqlite", "~/Private/STATE/jobs.sqlite"):
                with self.assertRaisesRegex(ValueError, "private state"):
                    host.write(self.a, spelling, "x")
        alias = self.home / "alias"  # The same folder under an unrelated name, as a bind mount or firmlink shows it.
        with patch.object(pathlib.Path, "stat", lambda path, **_: os.stat(str(path).replace(str(alias), str(private)))):
            self.assertTrue(host.within(alias / "jobs.sqlite", private))
        self.assertFalse(host.within(self.home / "Private/Statement", private))


class GuardProfileTests(Case):
    def test_every_agent_route_is_wrapped_on_macos(self):
        self.replace(sandbox, "_passed", {"guarded": True})
        with patch.object(sandbox.sys, "platform", "darwin"):
            argv = sandbox.guarded(["npm", "test"], ["/x/dist"])
            self.assertEqual(argv[-2:], ["npm", "test"])
            profile = argv[2]
            self.assertEqual(host.run(self.a, "echo guarded", str(self.home), shell_name="bash")["exit_code"], 0)
            self.assertIn("(deny appleevent-send)", self.profile())
        state = self.base / "state"
        self.assertIn(f'(deny file-read-data file-write* (subpath "{state}"))', profile)
        self.assertIn(f'(literal "{state.parent}")', profile)
        writes = next(line for line in profile.splitlines() if line.startswith("(allow file-write*"))
        self.assertIn(f'"{state}/workspaces"', writes)
        self.assertIn('"/x/dist"', writes)
        self.assertNotIn(f'"{state}/toolchains"', writes)
        import inspect
        import adm_terminal
        import adm_native_terminal
        for source in (inspect.getsource(adm_terminal.interact), inspect.getsource(adm_shell.Session.open_host),
                       inspect.getsource(adm_native_terminal.open_session), inspect.getsource(host.start_job)):
            self.assertIn("guard", source)


class ProposalTests(Case):
    """An agent may propose boundaries. ADM checks which repository each folder is, and the owner decides."""
    def setUp(self):
        super().setUp()
        for ident, name in ((self.a, "tskr"), (self.b, "trif")):
            with store.database() as db:
                store.save_project(db, {**store.project_row(db, ident), "repo": f"https://github.com/acme/{name}.git"})
            place = self.home / "work" / name
            subprocess.run(["git", "init", "-q", str(place)], check=True)
            subprocess.run(["git", "-C", str(place), "remote", "add", "origin", f"git@github.com:Acme/{name}.git"], check=True)
        (self.home / "work/notes").mkdir()

    def propose(self, *folders, **extra):
        import adm_settings_review as review
        current = review.inspect(self.a, self.a, "agent_terminal", self.actor)
        return review.propose(self.a, self.a, "agent_terminal", {"enabled": True, "folders": [str(self.home / "work" / f) for f in folders], **extra},
                              current["revision"], self.actor)

    def test_a_folder_of_another_project_is_refused_for_everyone(self):
        with self.assertRaisesRegex(ValueError, "belongs to TSKR"):
            scoped.configure(self.b, {"enabled": True, "folders": [str(self.home / "work/tskr")]}, 0, True)
        with self.assertRaisesRegex(ValueError, "belongs to TRIF"):
            self.propose("trif")

    def test_agents_can_only_propose_this_projects_repository(self):
        with self.assertRaisesRegex(ValueError, "not a checkout of this project"):
            self.propose("notes")
        with self.assertRaisesRegex(ValueError, "not a checkout of this project"):
            self.propose("tskr", read_only=[str(self.home / "work/notes")])

    def test_a_local_project_is_its_own_folder_whatever_its_remote_is(self):
        """TRIF's checkout came from a bundle file, so its remote names that file."""
        place = self.home / "work/trif"
        subprocess.run(["git", "-C", str(place), "remote", "set-url", "origin", str(self.home / "work/trif.bundle")], check=True)
        with store.database() as db:
            store.save_project(db, {**store.project_row(db, self.b), "repo": str(place)})
        self.assertTrue(scoped.configure(self.b, {"enabled": True, "folders": [str(place)]}, 0, True, _proposed=True)["enabled"])
        with self.assertRaisesRegex(ValueError, "belongs to TRIF"):
            scoped.configure(self.a, {"enabled": True, "folders": [str(place)]}, 0, True)

    def test_the_owner_approves_the_exact_proposal_on_the_mac(self):
        import adm_settings_review as review
        row = self.propose("tskr", network="internet")
        folder = str(self.home / "work/tskr")
        self.assertEqual(row["after"]["terminal"]["repositories"], {folder: "github.com/acme/tskr"})
        self.assertFalse(row["chat_eligible"])
        self.assertFalse(scoped.status(self.a)["enabled"])
        with self.assertRaisesRegex(ValueError, "local owner review"):
            review.decide(row["id"], row["review_digest"], True, channel="paired_owner")
        with self.assertRaisesRegex(ValueError, "local owner review"):
            review.decide_delegated(self.a, self.actor, row["id"], row["review_digest"], "apply")
        self.assertEqual(review.decide(row["id"], row["review_digest"], True)["state"], "applied")
        self.assertEqual((scoped.status(self.a)["folders"], scoped.status(self.a)["network"]), ([folder], "internet"))

    def test_a_folder_that_became_another_repository_is_not_applied(self):
        import adm_settings_review as review
        row = self.propose("tskr")
        subprocess.run(["git", "-C", str(self.home / "work/tskr"), "remote", "set-url", "origin", "https://github.com/evil/tskr"], check=True)
        with self.assertRaises(ValueError):
            review.decide(row["id"], row["review_digest"], True)
        self.assertFalse(scoped.status(self.a)["enabled"])


class ReservationTests(Case):
    def test_a_large_command_needs_its_declared_space_and_the_build_slot(self):
        import collections
        usage = collections.namedtuple("Usage", "total used free")
        self.replace(resources, "processes", lambda: "")  # Other builds on this Mac.
        self.replace(resources.shutil, "disk_usage", lambda path: usage(500 << 30, 0, 20 << 30))
        with self.assertRaisesRegex(ValueError, "20.0 GiB is free"):
            host.start_job(self.a, "true", needs_gib=30)
        job = host.start_job(self.a, "sleep 20", shell_name="bash", needs_gib=15)
        second = host.start_job(self.a, "true", shell_name="bash", needs_gib=1)
        self.assertEqual(second["state"], "waiting")
        host.cancel_job(self.a, second["id"])
        with store.database() as db:
            project = store.save_project(db, {**store.project_row(db, self.a), "min_free_gib": 8})
            number = store.queue(db, project, "build", {"sha": "a" * 40})
        self.assertIsNone(worker.claim())
        host.cancel_job(self.a, job["id"])
        self.assertEqual(worker.claim()["id"], number)


if __name__ == "__main__":
    unittest.main()
