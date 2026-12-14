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

import adm_permissions as permissions
import adm_store as store
import adm_worker as worker
from adm_store import ROOT, database, put_setting, setting

HERE = pathlib.Path(__file__).resolve()
REPO = "https://github.com/underchargers-ucmm/AppDateManager.git"
APP = pathlib.Path("/Applications/AppDateManager.app")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
MODES = ("update", "repair", "rollback")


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


def start(project, mode="update", ref="main", skip_tests=False, simulate_failure=None):
    import adm_host
    adm_host.require()
    if mode not in MODES or not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", ref):
        raise ValueError("Use update, repair or rollback and a branch name")
    if simulate_failure not in (None, "tests", "health"):
        raise ValueError("Simulated failures: tests or health")
    if state().get("state") == "running":
        raise ValueError("An ADM self-maintenance run is already active")
    options = {"mode": mode, "ref": ref, "skip_tests": bool(skip_tests), "simulate_failure": simulate_failure,
               "project": project, "requested": time.time()}
    save({"state": "starting", "options": options, "phases": []})
    (folder() / "log.txt").write_text("")
    adm_host.audit(project, "self_update", mode=mode, ref=ref)
    subprocess.Popen([sys.executable, str(HERE), "run", json.dumps(options)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
                     env={**os.environ, "ADM_DATA_DIR": str(ROOT)})
    return {"started": True, "mode": mode, "ref": ref,
            "note": "Poll get_adm_self_update. The MCP tunnel restarts during install; reconnect and poll again."}


class Run:
    def __init__(self, options, app=APP, repo=REPO):
        self.options, self.app, self.repo = options, pathlib.Path(options.get("app", app)), options.get("repo", repo)
        self.current = {"state": "running", "pid": os.getpid(), "options": options, "phases": [], "started": time.time()}
        self.log = open(folder() / "log.txt", "ab")
        self.installed = False
        self.reserved = False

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
        env = adm_host.environment()
        env.update(extra or {})
        return env

    # -- source, tests, build --

    def source(self):
        src = folder() / "src"
        ref = self.options["ref"]
        if not (src / ".git").is_dir():
            shutil.rmtree(src, ignore_errors=True)
            self.sh(["git", "clone", "--branch", ref, self.repo, str(src)], env=self.env(), timeout=900)
        else:
            previous = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
            self.sh(["git", "-C", str(src), "fetch", "origin", ref], env=self.env(), timeout=900)
            fetched = subprocess.run(["git", "-C", str(src), "rev-parse", "FETCH_HEAD"], capture_output=True, text=True,
                                     check=True).stdout.strip()
            if previous and subprocess.run(["git", "-C", str(src), "merge-base", "--is-ancestor", previous, fetched]).returncode:
                raise ValueError("The fetched source is not a fast-forward of the last built source")
            self.sh(["git", "-C", str(src), "checkout", "--detach", "--force", fetched])
            self.sh(["git", "-C", str(src), "clean", "-fdq"])
        sha = subprocess.run(["git", "-C", str(src), "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        if not store.SHA.fullmatch(sha):
            raise ValueError("Could not identify the source commit")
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
            env = self.env({"PYTHONPATH": str(src / "worker"), "ADM_DATA_DIR": state_dir})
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
        return src / "src-tauri/target/release/bundle/macos/AppDateManager.app"

    def verify(self, app, version, sha):
        if installed_version(app) != version:
            raise ValueError("The built bundle reports a different version")
        resources = app / "Contents/Resources/worker"
        for name in ("adm_worker.py", "mcp_server.py", "adm_host.py", "adm_self_update.py"):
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
            return {"projects": projects, "profiles": {p: permissions.development(db, p)["profile"] for p in projects},
                    "grants": grants, "host_access": setting(db, "owner_host_access", {}).get("enabled", False)}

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
                    self.reserved = True
                    return
            if time.monotonic() > deadline:
                raise ValueError("Queued or active jobs did not finish within 15 minutes")
            time.sleep(5)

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
        if sys.platform == "darwin":
            self.sh(["/usr/bin/ditto", str(source), str(target)])
        else:
            shutil.copytree(source, target, symlinks=True)

    def swap(self, new_app):
        staged = self.app.with_name(".AppDateManager.app.adm-new")
        old = self.app.with_name(".AppDateManager.app.adm-old")
        for leftover in (staged, old):
            shutil.rmtree(leftover, ignore_errors=True)
        self.copy_app(new_app, staged)
        backups = folder() / "backups"
        backups.mkdir(exist_ok=True)
        backup = backups / f"{installed_version(self.app) or 'unknown'}-{int(time.time())}" / "AppDateManager.app"
        backup.parent.mkdir()
        if self.app.exists():
            os.rename(self.app, old)
        self.installed = True
        os.rename(staged, self.app)
        if old.exists():
            shutil.move(old, backup)
        for stale in sorted(backups.iterdir(), key=lambda p: p.stat().st_mtime)[:-3]:
            shutil.rmtree(stale, ignore_errors=True)
        return backup

    def bundle_call(self, action, data=None, app=None):
        script = (app or self.app) / "Contents/Resources/worker/adm_worker.py"
        result = subprocess.run([sys.executable, str(script), "call"], text=True, capture_output=True, timeout=120,
                                input=json.dumps({"action": action, "data": data or {}}),
                                env={**self.env(), "ADM_DATA_DIR": str(ROOT)})
        response = json.loads(result.stdout or '{"error":"no response"}')
        if "error" in response:
            raise ValueError(f"{action}: {response['error']}")
        return response["ok"]

    def health(self, version, before):
        with database() as db:
            heartbeat = setting(db, "worker", {})
            pending = setting(db, "self_update_pending", None)
        if pending or heartbeat.get("bundle_version") != version or not worker.worker_active():
            raise ValueError("The installed worker did not report the new version")
        probe = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import mcp_server, asyncio; "
                                "print(len(asyncio.run(mcp_server.mcp.list_tools())))",
                                str(self.app / "Contents/Resources/worker")], capture_output=True, text=True, timeout=60,
                               env={**self.env(), "ADM_DATA_DIR": str(ROOT)})
        if probe.returncode or not probe.stdout.strip().isdigit() or int(probe.stdout) < 50:
            raise ValueError("The installed MCP server did not load its tools")
        after = self.snapshot()
        if after != before:
            raise ValueError("Project registrations or permissions changed during the update")
        if self.options.get("simulate_failure") == "health":
            raise ValueError("Simulated post-install health failure")
        return {"worker_pid": heartbeat.get("pid"), "mcp_tools": int(probe.stdout), "projects": len(after["projects"])}

    def restart_tunnels(self, tunnel):
        if sys.platform != "darwin":
            return
        import adm_host
        for label in adm_host.TUNNEL_AGENTS:
            if adm_host.launchd(label) not in (None, "not_loaded"):
                subprocess.run(["/bin/launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{label}"], capture_output=True, timeout=20)
        if not tunnel and not permissions.service_running():
            # finish_update restarts the Homebrew tunnel it recorded; restart it here when it was not recorded.
            for name in permissions.PREFIXES:
                if (permissions.PREFIXES[name] / "bin/brew").exists():
                    permissions.restart(name)
                    break

    def rollback(self, backup, previous):
        self.phase("rolling_back")
        with database() as db:
            heartbeat = setting(db, "worker", {})
            pending = setting(db, "self_update_pending", None) or {}
        with contextlib.suppress(Exception):
            if sys.platform == "darwin" and worker.launch_agent_path().is_file():
                worker.launch_agent(False, remove=False)
        with contextlib.suppress(ValueError):
            worker.shutdown_worker(heartbeat)
        if self.installed and backup and backup.exists():
            self.quit_app()
            failed = self.app.with_name(".AppDateManager.app.adm-failed")
            shutil.rmtree(failed, ignore_errors=True)
            if self.app.exists():
                os.rename(self.app, failed)
            self.copy_app(backup, self.app)
            shutil.rmtree(failed, ignore_errors=True)
        self.release(pending)
        self.restart_tunnels(None)
        self.open_app()
        if installed_version(self.app) != previous:
            raise ValueError("Rollback could not restore the previous bundle")

    def release(self, pending):
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            current = setting(db, "self_update_pending", None)
            if current and current.get("source") == "self_maintenance":
                put_setting(db, "self_update_pending", None)
                put_setting(db, "paused", current.get("was_paused", False))
        if pending.get("login_agent") and sys.platform == "darwin":
            self.bundle_call("launch_agent", {"enabled": True})
        self.bundle_call("wake")

    def execute(self):
        options = self.options
        previous = installed_version(self.app)
        backup = None
        try:
            if options["mode"] == "rollback":
                backups = sorted((folder() / "backups").glob("*/AppDateManager.app"), key=lambda p: p.stat().st_mtime)
                if not backups:
                    raise ValueError("No previous ADM bundle is retained")
                new_app, target, sha, archive = backups[-1], installed_version(backups[-1]), None, None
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
            self.phase("reserving_queue")
            self.reserve(previous or target, target)
            self.phase("stopping_services")
            worker.prepare_update({"current": worker.START_WORKER_VERSION, "target": target})
            self.phase("installing")
            self.quit_app()
            backup = self.swap(new_app)
            self.phase("installed", backup=str(backup))
            self.phase("starting")
            with database() as db:
                pending = setting(db, "self_update_pending", None)
            self.bundle_call("self_maintenance_finish", {"current": target})
            self.restart_tunnels(pending.get("tunnel"))
            self.open_app()
            self.phase("health_check")
            result = self.health(target, before)
            self.current.update(state="succeeded", finished=time.time(), result=result)
            self.phase("done")
        except Exception as error:  # noqa: BLE001 - any failure must end in a recoverable state
            reason = str(error) if isinstance(error, (ValueError, OSError)) else type(error).__name__
            self.write(f"!! {reason}\n")
            self.current.update(error=reason)
            try:
                if self.installed:
                    self.rollback(backup, previous)
                    self.current.update(state="rolled_back", finished=time.time())
                else:
                    if self.reserved:
                        with database() as db:
                            pending = setting(db, "self_update_pending", None) or {}
                        self.release(pending)
                    self.current.update(state="failed", finished=time.time())
            except Exception as failure:  # noqa: BLE001
                self.current.update(state="recovery_failed", recovery_error=str(failure), finished=time.time())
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
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("already running") from None
        Run(json.loads(sys.argv[2])).execute()


if __name__ == "__main__":
    main()
