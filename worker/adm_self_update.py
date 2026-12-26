"""Supervised ADM self-maintenance from source: fetch, test, build, verify, install, restart, check, roll back.

Runs detached from the MCP server so replacing the app and restarting the tunnel cannot kill it. It reuses the
signed-update reservation, worker shutdown, database backup and finish_update health checks of adm_worker."""
import contextlib
import fcntl
import hashlib
import json
import os
import pathlib
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

# Installed Python sources live inside a signed application bundle.
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

import adm_permissions as permissions
import adm_recover
import adm_store as store
import adm_worker as worker
from adm_store import ROOT, database, put_setting, setting

HERE = pathlib.Path(__file__).resolve()
REPO = "https://github.com/underchargers-ucmm/AppDateManager.git"
APP = pathlib.Path("/Applications/AppDateManager.app")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
MODES = ("update", "repair", "rollback", "recover")
SIMULATIONS = ("tests", "copy", "worker_start", "tunnel", "health", "crash_after_swap")


def folder():
    path = ROOT / "self-maintain"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def state():
    with contextlib.suppress(FileNotFoundError, ValueError):
        current = json.loads((folder() / "status.json").read_text())
        if current.get("state") == "running" and not alive(current.get("pid")):
            current["state"] = "interrupted"
        return current
    return {"state": "idle"}


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, TypeError):
        return False
    except PermissionError:
        return True


def save(current):
    staged = folder() / "status.json.tmp"
    staged.write_text(json.dumps(current, indent=1))
    os.replace(staged, folder() / "status.json")


def log_tail(offset=0, limit=64 * 1024):
    path = folder() / "log.txt"
    if not path.exists():
        return {"output": "", "next_offset": 0, "size": 0}
    with path.open("rb") as stream:
        stream.seek(offset)
        raw = stream.read(limit)
    import adm_files
    return {"output": adm_files.PRIVATE_TEXT.sub("[REDACTED]", raw.decode(errors="replace")),
            "next_offset": offset + len(raw), "size": path.stat().st_size}


def start(project, mode="update", ref="main", skip_tests=False, simulate_failure=None, local=False, commit=None):
    import adm_host
    if not local:  # the owner's local controls work even with remote host access disabled
        adm_host.require()
    if mode not in MODES or not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", ref):
        raise ValueError("Use update, repair, rollback or recover and a branch name")
    if commit is not None and not (isinstance(commit, str) and store.SHA.fullmatch(commit)):
        raise ValueError("Pin the update to a full 40-character commit SHA")
    if simulate_failure not in (None, *SIMULATIONS):
        raise ValueError("Simulated failures: " + ", ".join(SIMULATIONS))
    if mode == "recover":
        adm_host.audit(project, "self_update", mode=mode)
        return adm_recover.recover("requested") or {"state": "idle"}
    # One starter at a time; the supervisor itself holds run.lock for its whole life.
    with (folder() / "start.lock").open("a") as starter:
        fcntl.flock(starter, fcntl.LOCK_EX)
        if lock_held(folder() / "run.lock"):
            raise ValueError("An ADM self-maintenance run is already active")
        if adm_recover.needed(adm_recover.journal()):
            raise ValueError("A previous ADM installation did not finish. Run mode=recover first.")
        options = {"mode": mode, "ref": ref, "commit": commit, "skip_tests": bool(skip_tests), "simulate_failure": simulate_failure,
                   "project": project, "requested": time.time()}
        save({"state": "starting", "options": options, "phases": []})
        (folder() / "log.txt").write_text("")
        adm_host.audit(project, "self_update", mode=mode, ref=ref)
        child = subprocess.Popen([sys.executable, str(HERE), "run", json.dumps(options)], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                                 close_fds=True, env={**os.environ, "ADM_DATA_DIR": str(ROOT)})
        deadline = time.monotonic() + 10
        while not lock_held(folder() / "run.lock"):
            if child.poll() is not None or time.monotonic() > deadline:
                raise ValueError("The self-maintenance supervisor did not start")
            time.sleep(.05)
    return {"started": True, "mode": mode, "ref": ref,
            "note": "Poll get_adm_self_update. The MCP tunnel restarts during install; reconnect and poll again."}


def source_access(repo=REPO):
    """Can this Mac fetch ADM's source if the repository is private? A public repository answers without credentials,
    so only the push handshake proves that a stored credential works. --dry-run sends nothing."""
    import adm_host
    env = {**adm_host.environment(), "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/usr/bin/true", "GCM_INTERACTIVE": "never"}
    source = folder() / "src"
    if not (source / ".git").is_dir():
        return {"fetch": None, "credential": None, "note": "Run one source update first. The check uses that checkout."}
    def works(*args):
        try:
            return subprocess.run(["git", "-C", str(source), *args], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False
    fetch = works("ls-remote", "--exit-code", repo, "HEAD")
    credential = works("push", "--dry-run", repo, "HEAD:refs/heads/adm-access-check")
    return {"fetch": fetch, "credential": credential,
            "note": "ADM can update from a private repository." if credential else
                    "Git has no working credential for this repository. Sign in with a credential that can read it before making it private."}


def lock_held(path):
    return adm_recover.lock_held(path)


def worker_python():
    """The interpreter the login worker already uses, so updates never move it to another Python."""
    with contextlib.suppress(OSError, ValueError, IndexError, plistlib.InvalidFileException):
        arguments = plistlib.loads(worker.launch_agent_path().read_bytes())["ProgramArguments"]
        if os.access(arguments[0], os.X_OK):
            return arguments[0]
    return sys.executable


def rename_swap(first, second):
    """Atomically exchange two paths on APFS; fall back to two renames elsewhere."""
    if sys.platform == "darwin":
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renamex_np(os.fsencode(first), os.fsencode(second), 0x2) == 0:  # RENAME_SWAP
            return True
    return False


BUNDLE = "com.underchargers.appdatemanager"


def signing_identity():
    """The owner's valid Apple certificate: Developer ID first, then Apple Development. Expired ones are not listed by macOS."""
    if sys.platform != "darwin":
        return None
    listed = subprocess.run(["/usr/bin/security", "find-identity", "-v", "-p", "codesigning"], capture_output=True, text=True, timeout=30).stdout
    found = re.findall(r'\b([0-9A-F]{40}) "((Developer ID Application|Apple Development): [^"]+)"', listed)
    for ident, name, kind in sorted(found, key=lambda row: row[2] != "Developer ID Application"):
        # The name of a development certificate shows a member number. The team is inside the certificate.
        pem = subprocess.run(["/usr/bin/security", "find-certificate", "-a", "-Z", "-p", "-c", name], capture_output=True, text=True, timeout=30).stdout
        for digest_, certificate in re.findall(r"SHA-1 hash: ([0-9A-F]{40})\n(?:.*\n)*?(-----BEGIN CERTIFICATE-----[^-]+-----END CERTIFICATE-----)", pem):
            subject = subprocess.run(["/usr/bin/openssl", "x509", "-noout", "-subject", "-enddate"], input=certificate, capture_output=True, text=True, timeout=30).stdout
            team = re.search(r"\bOU ?= ?([A-Z0-9]{10})\b", subject)
            if digest_ == ident and team:
                return {"id": ident, "name": name, "team": team[1], "expires": (re.search(r"notAfter=(.+)", subject) or [None, None])[1]}
    return None


class Run:
    def __init__(self, options, app=APP, repo=REPO):
        self.options, self.app, self.repo = options, pathlib.Path(options.get("app", app)), options.get("repo", repo)
        self.current = {"state": "running", "pid": os.getpid(), "options": options, "phases": [], "started": time.time()}
        self.log = open(folder() / "log.txt", "ab")
        self.journal = {}

    def phase(self, name, **fields):
        self.current["phases"].append({"phase": name, "at": time.time(), **fields})
        self.current["phase"] = name
        self.current.update(fields)
        save(self.current)
        self.write(f"== {name} {json.dumps(fields) if fields else ''}\n")

    def write(self, text):
        self.log.write(text.encode())
        self.log.flush()

    def sh(self, argv, cwd=None, env=None, timeout=3600):
        self.write("$ " + " ".join(map(str, argv)) + "\n")
        result = subprocess.run(argv, cwd=cwd, env=env, stdout=self.log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, timeout=timeout)
        if result.returncode:
            raise ValueError(f"{pathlib.Path(str(argv[0])).name} {argv[1] if len(argv) > 1 else ''} failed ({result.returncode})")

    def env(self, extra=None):
        import adm_host
        env = {**adm_host.environment(), "GIT_TERMINAL_PROMPT": "0"}  # A missing credential must fail, not hang the update.
        env.update(extra or {})
        return env

    # -- source, tests, build --

    def source(self):
        src = folder() / "src"
        ref = self.options["ref"]
        git = lambda *args: subprocess.run(["git", "-C", str(src), *args], capture_output=True, text=True)
        if subprocess.run(["git", "ls-remote", "--exit-code", self.repo, ref], env=self.env(), stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=60).returncode:
            raise ValueError(f"Git cannot read {ref} from ADM's repository. Check the network, the branch name, and that Git on this "
                             "Mac is signed in to GitHub if the repository is private")
        previous = None
        if not (src / ".git").is_dir():
            shutil.rmtree(src, ignore_errors=True)
            self.sh(["git", "clone", "--branch", ref, self.repo, str(src)], env=self.env(), timeout=900)
            head = git("rev-parse", "HEAD").stdout.strip()
        else:
            previous = git("rev-parse", "HEAD").stdout.strip()
            self.sh(["git", "-C", str(src), "fetch", "origin", ref], env=self.env(), timeout=900)
            head = git("rev-parse", "FETCH_HEAD").stdout.strip()
        target = head
        commit = self.options.get("commit")
        if commit:
            # A pinned commit must exist and already be part of the branch: never build an unreviewed side commit.
            if git("cat-file", "-e", commit + "^{commit}").returncode or git("merge-base", "--is-ancestor", commit, head).returncode:
                raise ValueError(f"Commit {commit} is not on {ref}")
            target = commit
        if previous and git("merge-base", "--is-ancestor", previous, target).returncode:
            raise ValueError("The fetched source is not a fast-forward of the last built source")
        self.sh(["git", "-C", str(src), "checkout", "--detach", "--force", target])
        self.sh(["git", "-C", str(src), "clean", "-fdq"])
        sha = git("rev-parse", "HEAD").stdout.strip()
        if not store.SHA.fullmatch(sha) or (commit and sha != commit):
            raise ValueError("Could not identify the source commit")
        if git("fsck", "--no-dangling", "--connectivity-only").returncode:
            raise ValueError("The source repository failed its integrity check")
        return src, sha

    def version(self, src):
        config = json.loads((src / "src-tauri/tauri.conf.json").read_text())["version"]
        package = json.loads((src / "package.json").read_text())["version"]
        cargo = (src / "src-tauri/Cargo.toml").read_text()
        if package != config or f'name = "appdatemanager"\nversion = "{config}"' not in cargo or not VERSION.fullmatch(config):
            raise ValueError("ADM version manifests disagree")
        installed = installed_version(self.app)
        if installed and VERSION.fullmatch(installed):
            order = (tuple(map(int, config.split("."))) > tuple(map(int, installed.split(".")))) - (
                tuple(map(int, config.split("."))) < tuple(map(int, installed.split("."))))
            if order < 0 or order == 0 and self.options["mode"] != "repair":
                raise ValueError(f"Source version {config} is not newer than installed {installed}; use repair to rebuild it")
        return config, installed

    def tests(self, src):
        if self.options.get("simulate_failure") == "tests":
            raise ValueError("Simulated test failure")
        if self.options.get("skip_tests"):
            self.write("tests skipped by request\n")
            return
        with tempfile.TemporaryDirectory(prefix="adm-self-test-") as state_dir:
            env = self.env({"PYTHONPATH": str(src / "worker"), "ADM_DATA_DIR": state_dir, "ADM_NATIVE_TERMINAL": "off"})
            self.sh([sys.executable, "-m", "unittest", "discover", "-s", "worker/tests"], cwd=src, env=env)
        self.sh(["npm", "ci", "--no-audit", "--no-fund"], cwd=src, env=self.env(), timeout=1800)
        self.sh(["npm", "run", "build"], cwd=src, env=self.env(), timeout=1800)

    def build(self, src, version):
        if self.options.get("prebuilt"):
            return pathlib.Path(self.options["prebuilt"])
        if sys.platform != "darwin":
            raise ValueError("Native ADM builds run on the Mac")
        extra = {}
        key = pathlib.Path.home() / ".adm-updater.key.pub"
        if key.is_file():
            # Keep the signed updater channel working in a locally built bundle. Public key only.
            extra["ADM_UPDATER_PUBLIC_KEY"] = key.read_text().strip()
        self.sh(["npm", "run", "tauri", "build", "--", "--bundles", "app"], cwd=src, env=self.env(extra), timeout=5400)
        app = src / "src-tauri/target/release/bundle/macos/AppDateManager.app"
        self.sign(app)
        return app

    def sign(self, app):
        """Give every version the same identity, so macOS keeps the owner's privacy choices after an update.

        The identity is the team, not one certificate: a renewed certificate still matches. The secure timestamp keeps the installed app valid
        after the certificate expires. The certificate and its key stay in the Keychain.
        """
        identity = signing_identity()
        if not identity:
            self.write("No valid Apple signing certificate on this Mac. macOS will ask for its privacy permissions again after this update.\n")
            return
        rule = f'=designated => identifier "{BUNDLE}" and anchor apple generic and certificate leaf[subject.OU] = "{identity["team"]}"'
        self.sh(["/usr/bin/codesign", "--force", "--timestamp", "--identifier", BUNDLE, "-r", rule, "--sign", identity["id"], str(app)], timeout=300)
        self.write(f"Signed for team {identity['team']}\n")

    def verify(self, app, version, sha):
        if installed_version(app) != version:
            raise ValueError("The built bundle reports a different version")
        resources = app / "Contents/Resources/worker"
        for name in ("adm_worker.py", "mcp_server.py", "adm_host.py", "adm_self_update.py", "adm_recover.py",
                     "adm_native_terminal.py"):
            if not (resources / name).is_file():
                raise ValueError("The built bundle is missing " + name)
        if sys.platform == "darwin":
            self.sh(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(app)])
        with tempfile.TemporaryDirectory(prefix="adm-self-smoke-") as state_dir:
            result = subprocess.run([sys.executable, str(resources / "adm_worker.py"), "call"], text=True,
                                    input=json.dumps({"action": "overview", "data": {}}), capture_output=True, timeout=60,
                                    env={**self.env(), "ADM_DATA_DIR": state_dir})
            if "ok" not in json.loads(result.stdout or "{}"):
                raise ValueError("The built bundle's worker failed its isolated smoke test")
        artifacts = folder() / "artifacts"
        artifacts.mkdir(exist_ok=True)
        archive = artifacts / f"AppDateManager-{version}-{sha[:12]}.zip"
        archive.unlink(missing_ok=True)
        if sys.platform == "darwin":
            self.sh(["/usr/bin/ditto", "-c", "-k", "--keepParent", str(app), str(archive)])
        else:
            shutil.make_archive(str(archive.with_suffix("")), "zip", app.parent, app.name)
        for old in sorted(artifacts.glob("*.zip"), key=lambda p: p.stat().st_mtime)[:-3]:
            old.unlink()
        with archive.open("rb") as stream:
            return str(archive), hashlib.file_digest(stream, "sha256").hexdigest()

    # -- install --

    def snapshot(self):
        with database() as db:
            projects = [row["id"] for row in db.execute("SELECT id FROM projects ORDER BY rowid")]
            grants = {row["key"]: json.loads(row["value"]).get("projects") for row in
                      db.execute("SELECT key,value FROM settings WHERE key LIKE 'mcp_permissions:%'")}
            host = setting(db, "owner_host_access", {})
            return {"projects": projects, "profiles": {p: permissions.development(db, p)["profile"] for p in projects},
                    "grants": grants, "host_access": host.get("enabled", False),
                    "terminal_mode": host.get("terminal_mode", "visible"),
                    "registered": setting(db, "mcp_registered", {})}

    def reserve(self, installed, target):
        deadline = time.monotonic() + 900
        while True:
            with database() as db:
                db.execute("BEGIN IMMEDIATE")
                if setting(db, "self_update_pending", None):
                    raise ValueError("Another ADM update is holding the queue")
                if not db.execute("SELECT 1 FROM jobs WHERE state IN ('queued','running','publishing')").fetchone():
                    put_setting(db, "self_update_pending", {"current": installed, "target": target, "phase": "reserved",
                                                            "was_paused": setting(db, "paused", False),
                                                            "source": "self_maintenance"})
                    put_setting(db, "paused", True)
                    return
            if time.monotonic() > deadline:
                raise ValueError("Queued or active jobs did not finish within 15 minutes")
            time.sleep(5)

    def restrict(self, new_app):
        """Rolling back to a version without permission rules must not bring back what the owner restricted."""
        if "SEALED" in (new_app / "Contents/Resources/worker/adm_store.py").read_text():
            return
        import adm_policy
        self.record("restricting")  # From here a failure restores the database backup made a moment ago.
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            kept = adm_policy.restrict_for_downgrade(db)
            db.execute(f"PRAGMA user_version={store.SCHEMA_VERSION}")
        self.current["access_after_rollback"] = kept

    def quit_app(self):
        if sys.platform != "darwin":
            return
        subprocess.run(["/usr/bin/osascript", "-e", 'quit app "AppDateManager"'], capture_output=True, timeout=30)
        binary = str(self.app / "Contents/MacOS")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if subprocess.run(["/usr/bin/pgrep", "-f", binary], capture_output=True).returncode:
                return
            time.sleep(.5)
        subprocess.run(["/usr/bin/pkill", "-f", binary], capture_output=True)

    def open_app(self):
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/open", "-g", str(self.app)], capture_output=True, timeout=30)

    def copy_app(self, source, target):
        if self.options.get("simulate_failure") == "copy":
            raise ValueError("Simulated bundle copy failure")
        if sys.platform == "darwin":
            self.sh(["/usr/bin/ditto", str(source), str(target)])
        else:
            shutil.copytree(source, target, symlinks=True)

    def bundle_call(self, action, data=None, app=None):
        script = (app or self.app) / "Contents/Resources/worker/adm_worker.py"
        result = subprocess.run([self.journal.get("python", sys.executable), str(script), "call"], text=True,
                                capture_output=True, timeout=120, input=json.dumps({"action": action, "data": data or {}}),
                                env={**self.env(), "ADM_DATA_DIR": str(ROOT)})
        response = json.loads(result.stdout or '{"error":"no response"}')
        if "error" in response:
            raise ValueError(f"{action}: {response['error']}")
        return response["ok"]

    def record(self, phase, **fields):
        self.journal.update(phase=phase, **fields)
        self.journal.setdefault("phases", []).append({"phase": phase, "at": time.time()})
        adm_recover.write_journal(self.journal)
        self.phase(phase)

    def install_watchdog(self):
        """A launchd job outside the bundle that finishes recovery if this process or the Mac stops mid-install."""
        script = folder() / "recover.py"
        shutil.copy2(pathlib.Path(adm_recover.__file__), script)
        if sys.platform != "darwin":
            return
        plist = pathlib.Path.home() / "Library/LaunchAgents" / (adm_recover.WATCHDOG + ".plist")
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(plistlib.dumps({
            "Label": adm_recover.WATCHDOG, "RunAtLoad": True, "StartInterval": 60,
            "ProgramArguments": [self.journal["python"], str(script), "watchdog"],
            "EnvironmentVariables": {"ADM_DATA_DIR": str(ROOT), "PATH": self.env()["PATH"]}}))
        target = f"gui/{os.getuid()}"
        subprocess.run(["/bin/launchctl", "bootout", f"{target}/{adm_recover.WATCHDOG}"], capture_output=True, timeout=20)
        if subprocess.run(["/bin/launchctl", "bootstrap", target, str(plist)], capture_output=True, timeout=20).returncode:
            raise ValueError("launchd could not load the ADM recovery watchdog")

    def backup(self, previous):
        """Verified full copy of the current bundle, made before anything in /Applications changes."""
        backups = folder() / "backups"
        backups.mkdir(exist_ok=True)
        target = backups / f"{previous or 'unknown'}-{int(time.time())}" / "AppDateManager.app"
        target.parent.mkdir()
        self.copy_app(self.app, target)
        if previous and not adm_recover.valid(target, previous):
            raise ValueError("The backup of the installed ADM bundle could not be verified")
        keep = {target.parent}
        for stale in sorted(backups.iterdir(), key=lambda p: p.stat().st_mtime)[:-3]:
            if stale not in keep:
                shutil.rmtree(stale, ignore_errors=True)
        return target

    def swap(self, new_app):
        staged = self.app.with_name(".AppDateManager.app.adm-new")
        old = self.app.with_name(".AppDateManager.app.adm-old")
        for leftover in (staged, old):
            shutil.rmtree(leftover, ignore_errors=True)
        self.copy_app(new_app, staged)
        self.record("swapping", staged=str(staged), old=str(old))
        if self.app.exists() and rename_swap(staged, self.app):
            os.rename(staged, old)  # staged now holds the previous bundle
        else:
            if self.app.exists():
                os.rename(self.app, old)
            os.rename(staged, self.app)
        self.record("swapped")
        if self.options.get("simulate_failure") == "crash_after_swap":
            os._exit(9)

    def health(self, version, before):
        import adm_host
        with database() as db:
            heartbeat = setting(db, "worker", {})
            pending = setting(db, "self_update_pending", None)
        if pending or heartbeat.get("bundle_version") != version or not worker.worker_active():
            raise ValueError("The installed worker did not report the new version")
        probe = adm_host.mcp_probe(self.app / "Contents/Resources/worker", self.journal.get("python"))
        if not probe["initialized"] or probe["missing_tools"]:
            raise ValueError("The installed MCP server did not initialize: " + str(probe.get("error") or probe["missing_tools"]))
        if probe["version"] != version or probe["revision"] != permissions.PROTOCOL:
            raise ValueError("The installed MCP bridge version or protocol is incompatible")
        if sys.platform == "darwin":
            self.sh(["/usr/bin/codesign", "--verify", "--deep", "--strict", str(self.app)])
        after = self.snapshot()
        if after != before:
            raise ValueError("Project registrations or permissions changed during the update")
        if self.options.get("simulate_failure") == "health":
            raise ValueError("Simulated post-install health failure")
        return {"worker_pid": heartbeat.get("pid"), "mcp_tools": probe["tools"], "projects": len(after["projects"])}

    def restart_tunnels(self):
        if self.options.get("simulate_failure") == "tunnel":
            raise ValueError("Simulated tunnel restart failure")
        if sys.platform != "darwin":
            return
        # Retry only a previously loaded service that failed to start. Never restart
        # a running recovered service again; launchd KeepAlive handles network recovery.
        import adm_host
        failures = []
        for label in self.journal.get("tunnel_agents", []):
            for attempt in range(3):
                try:
                    ok = subprocess.run(["/bin/launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"],
                                        capture_output=True, timeout=20).returncode == 0
                except (OSError, subprocess.TimeoutExpired):
                    ok = False
                if ok:
                    break
                time.sleep(2)
                if adm_host.launchd(label) == "running":
                    break
            else:
                failures.append(label)
        return failures

    def execute(self):
        import adm_host
        options = self.options
        previous = installed_version(self.app)
        self.journal = {"python": worker_python()}
        try:
            if options["mode"] == "rollback":
                backups = sorted((folder() / "backups").glob("*/AppDateManager.app"), key=lambda p: p.stat().st_mtime)
                backups = [b for b in backups if installed_version(b) and installed_version(b) != previous]
                if not backups:
                    raise ValueError("No different previous ADM bundle is retained")
                new_app, target = backups[-1], installed_version(backups[-1])
                self.phase("validated", target=target, installed=previous)
            else:
                self.phase("fetching")
                src, sha = self.source()
                target, previous = self.version(src)
                self.phase("validated", sha=sha, target=target, installed=previous)
                self.phase("testing")
                self.tests(src)
                self.phase("building")
                new_app = self.build(src, target)
                self.phase("verifying")
                archive, digest = self.verify(new_app, target, sha)
                self.phase("verified", artifact=archive, artifact_sha256=digest)
            before = self.snapshot()
            with database() as db:
                schema = db.execute("PRAGMA user_version").fetchone()[0]
            self.phase("backing_up")
            backup = self.backup(previous)
            self.journal.update(state="open", app=str(self.app), previous=previous, target=target, backup=str(backup),
                                schema_before=schema, started=time.time(),
                                tunnel_agents=[label for label in adm_host.TUNNEL_AGENTS
                                               if adm_host.launchd(label) not in (None, "not_loaded", "unavailable")])
            self.install_watchdog()
            self.record("prepared")
            self.reserve(previous or target, target)
            self.phase("stopping_services")
            self.bundle_call("self_update_prepare", {"current": previous, "target": target})
            with database() as db:
                pending = setting(db, "self_update_pending", None)
            self.record("services_stopped", db_backup=pending.get("backup"), login_agent=pending.get("login_agent"),
                        tunnel=pending.get("tunnel"))
            self.quit_app()
            if options["mode"] == "rollback":
                self.restrict(new_app)
                before = self.snapshot()
            self.swap(new_app)
            if options.get("simulate_failure") == "worker_start":
                raise ValueError("Simulated worker start failure")
            self.bundle_call("self_maintenance_finish", {"current": target})
            tunnel_failures = self.restart_tunnels() or []
            self.record("started")
            self.open_app()
            self.phase("health_check")
            result = self.health(target, before)
            result["local_install_verified"] = True
            result["tunnel_restart_failures"] = tunnel_failures
            # This is deliberately a dated local receipt, not a promise that remote clients can connect.
            result["remote_verification"] = adm_host.connection_status()[0]["remote"]
            self.journal.update(state="committed", committed=time.time())
            adm_recover.write_journal(self.journal)
            adm_recover.remove_watchdog()
            if self.journal.get("old"):
                shutil.rmtree(self.journal["old"], ignore_errors=True)
            self.current.update(state="succeeded", finished=time.time(), result=result, backup=str(backup))
            self.phase("done")
        except Exception as error:  # noqa: BLE001 - every failure ends recoverable
            reason = str(error) if isinstance(error, (ValueError, OSError)) else type(error).__name__
            self.write(f"!! {reason}\n")
            self.current.update(error=reason)
            save(self.current)
            if self.journal.get("state") == "open":
                entry = adm_recover.recover("supervisor: " + reason, held=True)
                state = {"recovered": "rolled_back" if entry.get("phase") in adm_recover.SWAPPED else "failed"}.get(
                    entry["state"], "recovery_failed")
                self.current.update(state=state, recovery=entry.get("recovery_error"), finished=time.time(),
                                    database_restored=entry.get("database_restored"))
            else:
                self.current.update(state="failed", finished=time.time())
            save(self.current)
        finally:
            self.log.close()
        return self.current


def installed_version(app):
    with contextlib.suppress(OSError, ValueError, plistlib.InvalidFileException):
        with (pathlib.Path(app) / "Contents/Info.plist").open("rb") as stream:
            return plistlib.load(stream).get("CFBundleShortVersionString")
    return None


def main():
    os.umask(0o077)
    if len(sys.argv) != 3 or sys.argv[1] != "run":
        raise SystemExit("usage: adm_self_update.py run OPTIONS_JSON")
    with (folder() / "run.lock").open("a") as lock:
        try:
            store.take_lock(lock)
        except BlockingIOError:
            raise SystemExit("already running") from None
        Run(json.loads(sys.argv[2])).execute()


if __name__ == "__main__":
    main()
