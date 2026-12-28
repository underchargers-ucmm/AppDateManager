"""Owner host access: host files, host commands, services and project registration over the MCP bridge.

The owner enables this once in the local desktop (or local CLI). The setting lives in SQLite and survives
ADM updates. MCP tools still require the per-project grants of the existing tunnel permission profile."""
import base64
import contextlib
import functools
import hashlib
import itertools
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
import zipfile

if __name__ == "__main__":  # Cache files would break the signature of the installed app.
    sys.dont_write_bytecode = True

import adm_platform  # First: on Windows it makes what follows.
import adm_files as files
import adm_permissions as permissions
from adm_sandbox import guarded
from adm_store import PRIVATE_FILE, ROOT, database, integer, project_row, put_setting, setting

KEY = "owner_host_access"
HOME = pathlib.Path.home().resolve()
APP = pathlib.Path("/Applications/AppDateManager.app")
CHUNK = 4 * 1024 * 1024
OUTPUT = 256 * 1024
SHELLS = {"zsh": "/bin/zsh", "bash": "/bin/bash", "sh": "/bin/sh"}
# Credential stores the file tools never touch. The general shell runs as the owner and is not filtered.
PRIVATE_DIRS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".config/gh", ".config/gcloud",
                "Library/Keychains", "Library/Cookies", "Library/Mail", "Library/Messages", ".password-store")
PRIVATE_NAMES = re.compile(r"(^|/)(\.netrc|\.git-credentials|\.npmrc|\.pypirc|\.adm-updater\.key(\.pub)?|id_[a-z0-9_]+)$")


def roots():
    found = [HOME, pathlib.Path("/tmp").resolve(), pathlib.Path("/Volumes"), pathlib.Path("/opt/homebrew"),
             pathlib.Path("/usr/local")]
    if os.environ.get("TMPDIR"):
        found.append(pathlib.Path(os.environ["TMPDIR"]).resolve())
    return list(dict.fromkeys(found))


def status():
    with database() as db:
        record = setting(db, KEY, {"enabled": False, "revision": 0})
    return {**record, "default_profile": record.get("default_profile", "full_development"),
            "terminal_mode": record.get("terminal_mode", "visible"),
            "roots": [str(path) for path in roots()], "audit": str(ROOT / "host-audit.jsonl"),
            "registered": registered_projects()}


def configure(enabled, confirmed, expected, default_profile="full_development", terminal_mode=None):
    """Local-only owner switch. Never call from MCP. Disabling also stops active remote activity."""
    if confirmed is not True or type(expected) is not int or type(enabled) is not bool:
        raise ValueError("Review and confirm owner host access locally")
    if default_profile not in (None, *permissions.PROFILES) or terminal_mode not in (None, "visible", "background"):
        raise ValueError("Choose a supported default project profile and terminal mode")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = setting(db, KEY, {"enabled": False, "revision": 0})
        if current["revision"] != expected:
            raise ValueError("Owner host access changed. Reload it before saving.")
        put_setting(db, KEY, {**current, "enabled": enabled, "revision": expected + 1, "changed": time.time(),
                              "default_profile": default_profile,
                              "terminal_mode": terminal_mode or current.get("terminal_mode", "visible")})
    if current.get("enabled") and not enabled:
        stop_remote_activity()
    return status()


def set_terminal_mode(mode, *, _db=None):
    """Local preference; persists in SQLite across restarts and updates."""
    if mode not in ("visible", "background"):
        raise ValueError("Use visible or background")
    with (database() if _db is None else contextlib.nullcontext(_db)) as db:
        if _db is None:
            db.execute("BEGIN IMMEDIATE")
        current = setting(db, KEY, {"enabled": False, "revision": 0})
        put_setting(db, KEY, {**current, "terminal_mode": mode})
    return status() if _db is None else {"terminal_mode": mode}


def terminal_mode():
    return status()["terminal_mode"]


def stop_remote_activity():
    """Emergency stop: cancel host jobs and stop remote Terminal input. PTY sessions end at the broker's next check."""
    import adm_native_terminal as native
    cancelled = [item["id"] for item in jobs(200) if item["state"] in LIVE]
    for identifier in cancelled:
        with contextlib.suppress(ValueError, OSError):
            cancel_job("owner", identifier)
    revoked = native.revoke_all()
    audit("owner", "emergency_stop", jobs=cancelled, terminals=revoked)
    return {"cancelled_jobs": cancelled, "revoked_terminals": revoked}


def emergency_stop(confirmed, stop_tunnel=False):
    """Local owner control: disable host access, cancel jobs, stop remote terminals, optionally stop the tunnel."""
    if confirmed is not True:
        raise ValueError("Confirm the emergency stop locally")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = setting(db, KEY, {"enabled": False, "revision": 0})
        put_setting(db, KEY, {**current, "enabled": False, "revision": current["revision"] + 1, "changed": time.time()})
        if full := setting(db, "full_terminal", None):
            put_setting(db, "full_terminal", {**full, "enabled": False, "revision": full["revision"] + 1, "changed": time.time()})
    result = stop_remote_activity()
    if stop_tunnel and sys.platform == "darwin":
        set_tunnel(False)
        result["tunnel_stopped"] = True
    return {**result, "owner_host_access": status()}


def require(db=None):
    record = setting(db, KEY, {}) if db else status()
    if not record.get("enabled"):
        raise ValueError("Enable Owner Host Access once in ADM Settings on the Mac")


AUDIT_LIMIT = 5 * 1024 * 1024


def audit(project, operation, **fields):
    """Append-only, hash-chained and rotated (5 MiB x 4). Values are redacted before they are written."""
    import fcntl
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = ROOT / "host-audit.jsonl"
    with (ROOT / "host-audit.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = last_hash(path)
        if path.exists() and path.stat().st_size > AUDIT_LIMIT:
            for index in (3, 2, 1):
                older = path.with_name(f"host-audit.{index}.jsonl")
                if older.exists():
                    os.replace(older, path.with_name(f"host-audit.{index + 1}.jsonl"))
            os.replace(path, path.with_name("host-audit.1.jsonl"))
            path.with_name("host-audit.5.jsonl").unlink(missing_ok=True)
        clean = {key: redact(value) if isinstance(value, str) else value for key, value in fields.items()}
        entry = {"at": time.time(), "project": project, "operation": operation, **clean, "prev": previous}
        entry["hash"] = hashlib.sha256(json.dumps(entry, sort_keys=True, default=str).encode()).hexdigest()
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a") as out:
            out.write(json.dumps(entry, default=str) + "\n")


def last_hash(path):
    with contextlib.suppress(FileNotFoundError, ValueError, IndexError, KeyError):
        with path.open("rb") as stream:
            # A host command can itself exceed 8 KiB. Locate a complete final
            # JSONL record rather than trying to parse a truncated tail.
            size = os.fstat(stream.fileno()).st_size
            window = 8192
            while True:
                start = max(0, size - window)
                stream.seek(start)
                tail = stream.read().rstrip(b"\n")
                if start == 0 or b"\n" in tail:
                    return json.loads(tail.rsplit(b"\n", 1)[-1])["hash"]
                window *= 2
    return None


def audit_report(path=None):
    """Check every hash and link in the current audit file, and name the one harmless cause of a gap.

    Before f26bfbe (0.5.12) the tail reader saw only 8 KiB, so a longer record made the next one start with
    prev=None. Only that exact pattern counts as a legacy gap. Every other mismatch is a failure.
    problems names the first records concerned, never their content.
    """
    counts = {"records": 0, "legacy_gaps": 0, "altered": 0, "broken_links": 0, "unreadable": 0}
    previous, previous_bytes, problems = None, 0, []

    def problem(kind, entry=None):
        counts[kind] += 1
        if len(problems) < 20:
            entry = entry or {}
            problems.append({"record": counts["records"], "problem": kind.removesuffix("s"), "at": entry.get("at"), "operation": entry.get("operation")})
    with contextlib.suppress(FileNotFoundError), (path or ROOT / "host-audit.jsonl").open("rb") as stream:
        for line in stream:
            counts["records"] += 1
            try:
                entry = json.loads(line)
                claimed = entry.pop("hash", None)
            except (ValueError, AttributeError):
                problem("unreadable")
                previous, previous_bytes = None, 0
                continue
            if previous is not None and entry.get("prev") != previous:
                problem("legacy_gaps" if entry.get("prev") is None and previous_bytes > 8192 else "broken_links", entry)
            if hashlib.sha256(json.dumps(entry, sort_keys=True, default=str).encode()).hexdigest() != claimed:
                problem("altered", entry)
            previous, previous_bytes = claimed, len(line)
    failed = counts["altered"] or counts["broken_links"] or counts["unreadable"]
    status = "failed" if failed else "legacy_gaps" if counts["legacy_gaps"] else "intact"
    return {"status": status, "note": {"failed": "Records were altered, removed or cannot be read. Review the host audit log.", "intact": "Every record is there and unchanged.",
                                       "legacy_gaps": "Old gaps from ADM 0.5.11 or earlier. Nothing was altered, and this is not new damage."}[status], **counts, "problems": problems}


def verify_audit():
    """True only for an unbroken chain. audit_report() explains why it is not."""
    return audit_report()["status"] == "intact"


def history(limit=100):
    limit = integer(limit, 1, 500, "History size")
    with contextlib.suppress(FileNotFoundError):
        lines = (ROOT / "host-audit.jsonl").read_text().splitlines()[-limit:]
        return [json.loads(line) for line in lines]
    return []


# ---- paths ----

def within(path, place):
    """Is path inside place? macOS ignores case, so ~/library is ~/Library. Compare names loosely and folders by identity."""
    path, place = pathlib.Path(path), pathlib.Path(place)
    if pathlib.PurePath(str(path).casefold()).is_relative_to(str(place).casefold()):
        return True
    try:
        target = place.stat()
    except OSError:
        return False
    for ancestor in (path, *path.parents):
        with contextlib.suppress(OSError):
            found = ancestor.stat()
            if (found.st_dev, found.st_ino) == (target.st_dev, target.st_ino):
                return True
    return False


def resolve(value, *, must_exist=False):
    if not isinstance(value, str) or not value or "\0" in value or len(value) > 4096:
        raise ValueError("Provide an absolute host path or one starting with ~")
    path = pathlib.Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("Provide an absolute host path or one starting with ~")
    # Resolve the parent strictly-ish so a final symlink is judged by its own location.
    path = path.parent.resolve() / path.name if path.name not in ("", "..") else path.resolve()
    if not any(path == root or path.is_relative_to(root) for root in roots()):
        raise ValueError("The path is outside the owner's development locations")
    if adm_platform.WINDOWS:
        list(map(adm_platform.adm_windows.plain, path.parts[1:]))
    real = path.resolve()
    for candidate in {path, real}:
        if within(candidate, ROOT):
            raise ValueError("ADM's private state is managed by ADM itself")
        if any(within(candidate, HOME / item) for item in PRIVATE_DIRS):
            raise ValueError("Credential stores are not available to host file tools")
        if PRIVATE_NAMES.search(candidate.as_posix().casefold()) or PRIVATE_NAMES.search(candidate.as_posix()) or PRIVATE_FILE.search(candidate.name):
            raise ValueError("Credential and signing files are not available to host file tools")
    if must_exist and not path.exists() and not path.is_symlink():
        raise ValueError("The host path does not exist")
    return path


STANDARD = {"Desktop", "Documents", "Downloads", "Library", "Applications", "Movies", "Music", "Pictures",
            "Public", "Sites", "Developer", ".Trash"}


def protected_root(path):
    """Roots and the owner's standard home folders are never moved or deleted as a whole."""
    return path in roots() or path.parent == HOME and path.name in STANDARD


def describe(path):
    info = path.lstat()
    kind = "link" if path.is_symlink() else "directory" if path.is_dir() else "file" if path.is_file() else "other"
    return {"path": str(path), "name": path.name, "type": kind, "size": info.st_size,
            "modified": info.st_mtime, "mode": oct(info.st_mode & 0o7777)}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def listing(path, pattern=None, recursive=False, after="", limit=200):
    folder = resolve(path, must_exist=True)
    if not folder.is_dir():
        raise ValueError("Select a directory")
    limit = integer(limit, 1, 1000, "Listing size")
    if pattern is not None and (not isinstance(pattern, str) or not 1 <= len(pattern) <= 200):
        raise ValueError("Use a glob pattern up to 200 characters")
    iterator = folder.rglob(pattern or "*") if recursive else folder.glob(pattern or "*")
    # shortcut: walks at most 50000 entries per call; narrow path/pattern for bigger trees.
    walked = list(itertools.islice(iterator, 50000))
    entries, more, skipped = [], len(walked) == 50000, 0
    for item in sorted(walked):
        name = str(item)
        if name <= after:
            continue
        try:
            resolve(name)
        except ValueError:
            skipped += 1
            continue
        if len(entries) == limit:
            more = True
            break
        with contextlib.suppress(OSError):
            entries.append(describe(item))
    return {"path": str(folder), "entries": entries, "next": entries[-1]["path"] if more and entries else None,
            "hidden_protected": skipped, "walk_capped": len(walked) == 50000}


def stat(path, checksum=False):
    target = resolve(path)
    if not target.exists() and not target.is_symlink():
        return {"path": str(target), "exists": False}
    result = {**describe(target), "exists": True}
    if checksum and target.is_file():
        result["sha256"] = digest(target)
    return result


def read(path, offset=0, length=1024 * 1024, encoding="auto"):
    target = resolve(path, must_exist=True)
    if not target.is_file():
        raise ValueError("Select a regular file")
    offset = integer(offset, 0, 2**62, "Offset")
    length = integer(length, 1, CHUNK, "Read length")
    size = target.stat().st_size
    with target.open("rb") as stream:
        stream.seek(offset)
        raw = stream.read(length)
    if encoding not in ("auto", "text", "base64"):
        raise ValueError("Use auto, text or base64")
    text = None
    if encoding != "base64":
        try:
            text = raw.decode()
        except UnicodeDecodeError:
            if encoding == "text":
                raise ValueError("The file is not UTF-8 text at this range; read it as base64") from None
    if text is not None and files.PRIVATE_TEXT.search(text):
        raise ValueError("The file contains credential material")
    end = offset + len(raw)
    return {"path": str(target), "size": size, "offset": offset, "length": len(raw), "eof": end >= size,
            "next_offset": end, "encoding": "text" if text is not None else "base64",
            "data": text if text is not None else base64.b64encode(raw).decode(),
            "chunk_sha256": hashlib.sha256(raw).hexdigest(),
            **({"sha256": digest(target)} if end >= size else {})}


def refuse_persistence(path):
    """Startup files, login items and tool settings run later with the owner's full access."""
    from adm_sandbox import TOOLS, TRUSTED_HOME
    for place in (*(HOME / name for name in TRUSTED_HOME), *map(pathlib.Path, TOOLS)):
        if within(path, place) or within(place, path):
            raise ValueError("Change login items, shell startup files, Git settings and installed tools yourself on the Mac")


def write(project, path, data, encoding="text", mode="create", offset=None, expected_sha256=None,
          final_sha256=None, mkdirs=True):
    target = resolve(path)
    if encoding not in ("text", "base64") or not isinstance(data, str):
        raise ValueError("Send text or base64 data")
    raw = data.encode() if encoding == "text" else base64.b64decode(data, validate=True)
    if len(raw) > CHUNK:
        raise ValueError("Send at most 4 MiB per call; continue with mode=offset")
    if mode not in ("create", "overwrite", "append", "offset"):
        raise ValueError("Use create, overwrite, append or offset")
    if target.is_symlink() or target.exists() and not target.is_file():
        raise ValueError("The destination is not a regular file")
    refuse_persistence(target)
    if mkdirs:
        target.parent.mkdir(parents=True, exist_ok=True)
    if mode == "create" and target.exists():
        raise ValueError("The file exists. Use overwrite with its expected_sha256.")
    if mode == "overwrite" and target.exists() and expected_sha256 and digest(target) != expected_sha256:
        raise ValueError("The file changed since it was read")
    if mode in ("create", "overwrite"):
        staged = target.with_name(f".{target.name}.adm-{uuid.uuid4().hex[:8]}")
        try:
            staged.write_bytes(raw)
            if target.exists():
                shutil.copymode(target, staged)
            os.replace(staged, target)
        finally:
            staged.unlink(missing_ok=True)
    else:
        current = target.stat().st_size if target.exists() else 0
        if mode == "offset" and integer(offset, 0, 2**62, "Offset") != current:
            raise ValueError(f"Resume at offset {current}")
        with target.open("ab") as stream:
            stream.write(raw)
    result = stat(str(target), checksum=True)
    if final_sha256 and result["sha256"] != final_sha256:
        raise ValueError("The written file does not match final_sha256; resume or rewrite it")
    audit(project, "write", path=str(target), mode=mode, bytes=len(raw), sha256=result["sha256"])
    return result


def operate(project, operation, path, destination=None, overwrite=False, permanent=False, archive_format="zip"):
    source = resolve(path, must_exist=operation not in ("mkdir",))
    target = resolve(destination) if destination else None
    if target is not None:
        refuse_persistence(target)
    if operation == "mkdir" or operation in ("move", "delete") and not protected_root(source):  # Those refuse roots below.
        refuse_persistence(source)
    if operation == "mkdir":
        source.mkdir(parents=True, exist_ok=True)
        result = describe(source)
    elif operation == "hash":
        if not source.is_file():
            raise ValueError("Select a regular file")
        result = {**describe(source), "sha256": digest(source)}
    elif operation in ("copy", "move"):
        if target is None:
            raise ValueError("Provide a destination")
        if operation == "move" and protected_root(source):
            raise ValueError("Top-level folders cannot be moved")
        if target.exists() or target.is_symlink():
            if not overwrite or target.is_dir() != source.is_dir():
                raise ValueError("The destination exists")
            discard(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        if operation == "move":
            shutil.move(source, target)
        elif source.is_dir() and not source.is_symlink():
            shutil.copytree(source, target, symlinks=True)
        else:
            shutil.copy2(source, target, follow_symlinks=False)
        result = describe(target)
        if target.is_file():
            result["sha256"] = digest(target)
    elif operation == "delete":
        if protected_root(source):
            raise ValueError("Top-level folders cannot be deleted")
        result = {"path": str(source), "removed": True, "trash": None if permanent else str(discard(source, keep=True))}
        if permanent:
            discard(source)
    elif operation == "archive":
        if target is None or archive_format not in ("zip", "tar.gz"):
            raise ValueError("Provide a destination and zip or tar.gz")
        if target.exists():
            raise ValueError("The destination exists")
        target.parent.mkdir(parents=True, exist_ok=True)
        if archive_format == "zip":
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
                items = [source] if source.is_file() else sorted(p for p in source.rglob("*") if not p.is_symlink())
                for item in items:
                    bundle.write(item, item.relative_to(source.parent))
        else:
            with tarfile.open(target, "w:gz") as bundle:
                bundle.add(source, arcname=source.name)
        result = {**describe(target), "sha256": digest(target)}
    elif operation == "extract":
        if target is None:
            raise ValueError("Provide a destination directory")
        target.mkdir(parents=True, exist_ok=True)
        if zipfile.is_zipfile(source):
            with zipfile.ZipFile(source) as bundle:
                for name in bundle.namelist():
                    resolved = (target / name).resolve()
                    if not resolved.is_relative_to(target.resolve()):
                        raise ValueError("The archive contains a path outside its destination")
                bundle.extractall(target)
        else:
            with tarfile.open(source) as bundle:
                if not hasattr(tarfile, "data_filter"):
                    raise ValueError("Extract tar archives with Python 3.11.4 or newer")
                bundle.extractall(target, filter="data")
        result = describe(target)
    else:
        raise ValueError("Use mkdir, hash, copy, move, delete, archive or extract")
    audit(project, operation, path=str(source), destination=str(target) if target else None,
          permanent=bool(permanent) if operation == "delete" else None)
    return result


def discard(path, keep=False):
    if keep:
        bin_ = HOME / ".Trash"
        bin_.mkdir(exist_ok=True)
        moved = bin_ / f"{path.name}.adm-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        shutil.move(path, moved)
        return moved
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


# ---- commands ----

def environment(extra=None):
    from adm_worker import configured_env
    env = configured_env()
    env.update({name: value for name, value in os.environ.items()
                if name in {"SHELL", "SSH_AUTH_SOCK", "TMPDIR", "LANG", "LC_ALL", "USER", "LOGNAME"}})
    env.update(HOME=str(HOME), TERM="xterm-256color")
    for name in ("CI", "TAURI_SIGNING_PRIVATE_KEY", "TAURI_SIGNING_PRIVATE_KEY_PASSWORD", "ADM_DATA_DIR"):
        env.pop(name, None)
    for name, value in (extra or {}).items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,99}", name) or not isinstance(value, str):
            raise ValueError("Use simple environment variable names and text values")
        env[name] = value
    return env


def shell(name):
    path = SHELLS.get(name or "zsh")
    if not path:
        raise ValueError("Use zsh, bash or sh")
    if not os.access(path, os.X_OK):
        path = shutil.which(name or "zsh") or "/bin/sh"
    return path


def directory(value):
    folder = resolve(value or str(HOME), must_exist=True)
    if not folder.is_dir():
        raise ValueError("Select a working directory")
    return folder


ENV_SECRET = re.compile(r"(?im)^((?:export\s+)?[A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|API_KEY|PRIVATE_KEY|CREDENTIAL|AUTH)[A-Z0-9_]*=)\S.*$")


def redact(text):
    """Best effort for known token formats and NAME=value environment dumps; not a credential boundary."""
    return files.PRIVATE_TEXT.sub("[REDACTED]", ENV_SECRET.sub(r"\1[REDACTED]", text))


def check_command(command):
    if not isinstance(command, str) or not 1 <= len(command) <= 32768 or "\0" in command:
        raise ValueError("Provide a command of up to 32768 characters")


def run(project, command, cwd=None, timeout=120, shell_name="zsh", env=None, stdin=None):
    check_command(command)
    timeout = integer(timeout, 1, 900, "Timeout seconds")
    folder = directory(cwd)
    import adm_resources
    if adm_resources.heavy_command(command):
        with database() as db:
            reason = adm_resources.blocked(db)
        if reason:
            raise ValueError(reason)
    started = time.time()
    audit(project, "command", command=redact(command), cwd=str(folder))
    process = subprocess.Popen(guarded([shell(shell_name), "-lc", command], simulators=True), cwd=folder, env=environment(env),
                               stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        output, _ = process.communicate(stdin.encode() if stdin is not None else None, timeout=timeout)
        timed_out = False
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        output, _ = process.communicate()
        timed_out = True
    text = output.decode(errors="replace")
    truncated = len(text) > OUTPUT
    return {"exit_code": process.returncode, "timed_out": timed_out, "duration": round(time.time() - started, 3),
            "cwd": str(folder), "truncated": truncated, "output": redact(text[-OUTPUT:])}


JOBS = "host-jobs"
JOB_ID = re.compile(r"[a-f0-9]{16}")
LIVE = ("waiting", "running")


def job_dir():
    folder = ROOT / JOBS
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder


@functools.lru_cache(1)
def boot():
    """Changes at every start of the computer, so a process number from before means nothing."""
    with contextlib.suppress(OSError):
        return pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        return subprocess.run(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"], capture_output=True, text=True, timeout=5).stdout.strip() or None


def start_job(project, command, cwd=None, name="", shell_name="zsh", env=None, timeout=86400, *, needs_gib=0, scoped=None, prepared=None, stdin=None, **marks):
    """scoped is an (argv, env) pair already confined by adm_scoped, and prepared one from adm_full; otherwise the command runs as the owner, guarded."""
    check_command(command)
    timeout = integer(timeout, 1, 7 * 86400, "Timeout seconds")
    folder = pathlib.Path(cwd) if scoped or prepared else directory(cwd)
    import adm_chats
    import adm_resources
    integer(needs_gib, 0, 500, "Needed disk space (GiB)")
    if needs_gib and (free := adm_resources.shutil.disk_usage(ROOT).free / adm_resources.GIB) < needs_gib:
        raise ValueError(f"Not enough disk space: {free:.1f} GiB is free, this command needs {needs_gib} GiB.")
    argv, variables = scoped or prepared or (guarded([shell(shell_name), "-lc", command], simulators=True), environment(env))
    identifier = uuid.uuid4().hex[:16]
    meta = {"id": identifier, "project": project, "name": str(name)[:80], "command": redact(command),
            "cwd": str(folder), "started": time.time(), "state": "running", "timeout": timeout,
            "scoped": scoped is not None, "boot": boot(), **adm_chats.marks(command), **marks, "needs_gib": needs_gib, "large": bool(needs_gib) or adm_resources.heavy_command(command)}
    base = job_dir() / identifier
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if scoped:
            import adm_scoped
            meta["boundaries"] = adm_scoped.config(db, project)["revision"]
        if meta["large"] and (reason := adm_resources.turn(db, needs_gib)):
            meta.update(state="waiting", detail=reason)
        (base.with_suffix(".json")).write_text(json.dumps(meta))
    spec = base.with_suffix(".spec")
    spec.touch(mode=0o600)
    spec.write_text(json.dumps({"argv": argv, "cwd": str(folder), "env": variables, "timeout": timeout, "stdin": stdin}))
    # A separate session survives MCP and tunnel restarts; the supervisor records the exit code.
    subprocess.Popen([sys.executable, str(pathlib.Path(__file__).resolve()), "job", identifier],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True, close_fds=True, env={**os.environ, "ADM_DATA_DIR": str(ROOT)})
    audit(project, "start_scoped_job" if scoped else "start_job", job=identifier, command=meta["command"], cwd=str(folder),
          **({"full": True, "unprotected": marks["unprotected"]} if marks.get("full") else {}))
    return job(identifier)


def update_job(identifier, **fields):
    import fcntl
    path = job_dir() / (identifier + ".json")
    with (ROOT / "host-jobs.lock").open("a") as lock:  # ADM and the job's own process both write here, for example at a cancel.
        fcntl.flock(lock, fcntl.LOCK_EX)
        meta = {**json.loads(path.read_text()), **fields}
        staged = path.with_suffix(".tmp")
        staged.write_text(json.dumps(meta))
        os.replace(staged, path)
    return meta


def wait_for_turn(identifier, meta, deadline):
    """Return None once this command owns the build slot, or the state it ended in while waiting."""
    import adm_resources
    path = job_dir() / (identifier + ".json")
    while True:
        if json.loads(path.read_text()).get("cancelled"):
            return "cancelled"
        if deadline and time.time() >= deadline:
            return "timed_out"
        with contextlib.suppress(OSError), database() as db:
            if meta["scoped"]:
                import adm_scoped
                now = adm_scoped.config(db, meta["project"])
                if not now["enabled"] or now["revision"] != meta.get("boundaries"):
                    return "cancelled"  # The owner changed what this command was allowed to do.
            db.execute("BEGIN IMMEDIATE")
            reason = adm_resources.turn(db, meta["needs_gib"])
            if reason is None:
                update_job(identifier, state="running", detail="", waited=round(time.time() - meta["started"]))
                return None
        if reason != meta.get("detail"):
            meta = update_job(identifier, detail=reason)
        time.sleep(1)


def supervise(identifier):
    base = job_dir() / identifier
    spec = json.loads(base.with_suffix(".spec").read_text())
    base.with_suffix(".spec").unlink()
    meta = update_job(identifier, supervisor=os.getpid())
    # An owner-approved host command ends with the time it was given, so waiting uses that time up.
    limit = spec["timeout"] if meta["scoped"] else meta["started"] + spec["timeout"] - time.time()
    if meta["state"] == "waiting":
        ended = wait_for_turn(identifier, meta, None if meta["scoped"] else meta["started"] + spec["timeout"])
        if ended:
            update_job(identifier, state=ended, finished=time.time())
            return
        limit = spec["timeout"] if meta["scoped"] else meta["started"] + spec["timeout"] - time.time()
    with os.fdopen(os.open(base.with_suffix(".log"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "ab") as log:
        words = tempfile.TemporaryFile() if spec.get("stdin") is not None else None
        if words:
            words.write(spec["stdin"].encode())
            words.seek(0)
        child = subprocess.Popen(spec["argv"], cwd=spec["cwd"], env=spec["env"], stdin=words or subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        update_job(identifier, pid=child.pid)
        state = "exited"
        try:
            code = child.wait(timeout=max(1, limit))
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            code, state = child.wait(), "timed_out"
    meta = json.loads(base.with_suffix(".json").read_text())
    update_job(identifier, state="cancelled" if meta.get("cancelled") else state, exit_code=code, finished=time.time())


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def job(identifier, offset=0, limit=OUTPUT):
    if not isinstance(identifier, str) or not JOB_ID.fullmatch(identifier):
        raise ValueError("Unknown host job")
    path = job_dir() / (identifier + ".json")
    if not path.is_file():
        raise ValueError("Unknown host job")
    meta = json.loads(path.read_text())
    if meta["state"] in LIVE and (meta.get("boot") and boot() and meta["boot"] != boot() or time.time() - meta["started"] > 15
                                  and not alive(meta.get("supervisor")) and not alive(meta.get("pid"))):
        meta = update_job(identifier, state="lost", finished=time.time())
    offset = integer(offset, 0, 2**62, "Output offset")
    limit = integer(limit, 1, OUTPUT, "Output limit")
    log = path.with_suffix(".log")
    size = log.stat().st_size if log.exists() else 0
    raw = b""
    if log.exists():
        with log.open("rb") as stream:
            stream.seek(offset)
            raw = stream.read(limit)
    return {**{k: v for k, v in meta.items() if k not in ("supervisor",)}, "output": raw.decode(errors="replace") if meta.get("raw") else redact(raw.decode(errors="replace")),
            "offset": offset, "next_offset": offset + len(raw), "output_size": size}


def jobs(limit=30):
    limit = integer(limit, 1, 200, "Job count")
    entries = sorted(job_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
    result = []
    for entry in entries:
        item = job(entry.stem, limit=1)
        item.pop("output")
        result.append(item)
    return result


def cancel_job(project, identifier):
    meta = job(identifier, limit=1)
    if meta["state"] not in LIVE:
        return meta
    waiting = meta["state"] == "waiting"
    update_job(identifier, cancelled=True)
    deadline = time.monotonic() + 5
    while waiting and time.monotonic() < deadline:
        meta = job(identifier, limit=1)
        if meta["state"] not in LIVE:
            audit(project, "cancel_job", job=identifier)
            return meta
        waiting = meta["state"] == "waiting"
        time.sleep(.1)
    deadline = time.monotonic() + 3  # The supervisor records the process a moment after the job starts.
    while not meta.get("pid") and meta["state"] == "running" and time.monotonic() < deadline:
        time.sleep(.05)
        meta = json.loads((job_dir() / (identifier + ".json")).read_text())
    if not meta.get("pid"):
        raise ValueError("The command has not started yet. Try again.")
    with contextlib.suppress(ProcessLookupError, TypeError):
        os.killpg(meta["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 5
    while alive(meta.get("pid")) and time.monotonic() < deadline:
        time.sleep(.1)
    with contextlib.suppress(ProcessLookupError, TypeError):
        os.killpg(meta["pid"], signal.SIGKILL)
    audit(project, "cancel_job", job=identifier)
    return job(identifier, limit=1)


# ---- services ----

TUNNEL_AGENTS = ("com.adm.tunnel-work",)


def set_tunnel(on):
    """Local only. Both ways ChatGPT reaches this Mac, now and after a restart."""
    if sys.platform != "darwin":
        return
    run = lambda *command: subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    user = f"gui/{os.getuid()}"
    for label in TUNNEL_AGENTS:
        path = pathlib.Path.home() / f"Library/LaunchAgents/{label}.plist"
        run("/bin/launchctl", "enable" if on else "disable", f"{user}/{label}")  # Disabled stays off after a restart. The file is kept.
        if not on:
            run("/bin/launchctl", "bootout", f"{user}/{label}")
        elif path.is_file() and launchd(label) == "not_loaded":
            run("/bin/launchctl", "bootstrap", user, str(path))
    for prefix in ("/opt/homebrew", "/usr/local"):
        if os.access(f"{prefix}/bin/brew", os.X_OK):
            run(f"{prefix}/bin/brew", "services", "start" if on else "stop", permissions.SERVICE)
    audit("owner", "tunnel", on=on)


def launchd(label):
    if sys.platform != "darwin":
        return None
    try:
        result = subprocess.run(["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return "unavailable"
    if result.returncode:
        return "not_loaded"
    match = re.search(rb"(?m)^\s*state = (\w+)", result.stdout)
    return match.group(1).decode() if match else "loaded"


def login_service():
    """Separate "the owner left it off" from "enabled, but launchd is not running it"."""
    import adm_worker as worker
    configured, state = worker.launch_agent_path().is_file(), launchd(worker.LABEL)
    if state is None:
        return {"configured": configured, "status": "unsupported"}
    if state in ("not_loaded", "unavailable"):
        status_value = "unavailable" if state == "unavailable" else "needs_reload" if configured else "off"
        step = {"needs_reload": "Restart the ADM worker to load it again.",
                "off": "Turn on Start worker at login in Settings if the queue should run without the app."}.get(status_value)
        return {"configured": configured, "status": status_value, "next_step": step}
    return {"configured": configured, "status": state}


def installed_version(app=None):
    import plistlib
    info = (app or APP) / "Contents/Info.plist"
    with contextlib.suppress(OSError, ValueError, plistlib.InvalidFileException):
        with info.open("rb") as stream:
            return plistlib.load(stream).get("CFBundleShortVersionString")
    return None


def connection_status(probe=False):
    """Report separate local service and dated remote-call evidence, even when offline."""
    import adm_worker as worker
    with database() as db:
        heartbeat = setting(db, "worker", {})
        update_health = setting(db, "self_update_health", None)
        seen = [json.loads(row["value"]) for row in db.execute("SELECT value FROM settings WHERE key LIKE 'mcp_seen:%'")]
        restarts = [json.loads(row["value"]) for row in db.execute("SELECT value FROM settings WHERE key LIKE 'mcp_restarted:%'")]
    installed = installed_version()
    last_seen = max((item["at"] for item in seen if permissions.compatible_bridge(item, installed)), default=None)
    last_restart = max([value for value in restarts if isinstance(value, (int, float))]
                       + [(update_health or {}).get("finished") or 0], default=0)
    worker_ok = worker.worker_active() and heartbeat.get("bundle_version") == installed
    tunnel = {"homebrew_running": permissions.service_running(), **{label: launchd(label) for label in TUNNEL_AGENTS}}
    running = tunnel["homebrew_running"] or "running" in tunnel.values()
    verified = bool(last_seen and last_seen >= last_restart)
    remote = ("not_yet_verified" if not verified else "last_verified_idle" if time.time() - last_seen > 300 else "verified")
    if not running:
        remote = "service_not_running"
    return {"local_worker": "running" if worker_ok else "not_running_or_mismatched",
            "mcp_initialized": mcp_probe()["initialized"] if probe else None,
            "tunnel_service": "running" if running else "not_running",
            "remote": remote, "remote_last_call": last_seen, "last_restart": last_restart or None}, tunnel


def health(probe=True):
    import adm_worker as worker
    import adm_self_update as updater
    with database() as db:
        heartbeat = setting(db, "worker", {})
        pending = setting(db, "self_update_pending", None)
        update_health = setting(db, "self_update_health", None)
        active = db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running','publishing')").fetchone()[0]
        paused = setting(db, "paused", False)
    connection, tunnel = connection_status(probe=probe)
    import adm_recover
    report = audit_report()
    return {
        "running_bundle_version": worker.START_WORKER_VERSION, "installed_app_version": installed_version(),
        "protocol": permissions.PROTOCOL, "platform": sys.platform,
        "worker": {"active": worker.worker_active(), "pid": heartbeat.get("pid"),
                   "bundle_version": heartbeat.get("bundle_version"), "schema": heartbeat.get("schema"),
                   "heartbeat": heartbeat.get("updated"), "login_agent": launchd(worker.LABEL), "login_service": login_service()},
        "tunnel": tunnel, "connection": connection,
        "queue": {"paused": paused, "active_jobs": active},
        "self_update_pending": pending, "last_signed_update": update_health,
        "self_maintenance": updater.state(), "install_journal": adm_recover.journal(),
        "owner_host_access": status(), "audit_intact": report["status"] == "intact", "audit": report,
    }


EXPECTED_TOOLS = {"get_adm_capabilities", "host_run", "host_shell", "native_terminal", "get_adm_health",
                  "start_adm_self_update", "list_projects"}


def mcp_probe(worker_dir=None, python=None):
    """Start the stdio MCP server and complete a real initialize + tools/list handshake."""
    worker_dir = pathlib.Path(worker_dir or pathlib.Path(__file__).resolve().parent)
    code = ("import asyncio,json,sys\n"
            "from mcp import ClientSession, StdioServerParameters\n"
            "from mcp.client.stdio import stdio_client\n"
            "async def main():\n"
            "    p=StdioServerParameters(command=sys.executable,args=[sys.argv[1]],env=dict(__import__('os').environ))\n"
            "    async with stdio_client(p) as (r,w), ClientSession(r,w) as s:\n"
            "        info=await s.initialize()\n"
            "        tools=[t.name for t in (await s.list_tools()).tools]\n"
            "        response=await s.call_tool('get_adm_capabilities',{})\n"
            "        caps=json.loads(response.content[0].text)\n"
            "        print(json.dumps({'protocol':info.protocolVersion,'tools':tools,'version':caps['bundle_version'],'revision':caps['protocol_revision']}))\n"
            "asyncio.run(main())\n")
    try:
        result = subprocess.run([python or sys.executable, "-c", code, str(worker_dir / "mcp_server.py")],
                                capture_output=True, text=True, timeout=60,
                                env={**os.environ, "ADM_DATA_DIR": str(ROOT), "PYTHONPATH": str(worker_dir)})
        reply = json.loads(result.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as error:
        return {"initialized": False, "tools": 0, "missing_tools": sorted(EXPECTED_TOOLS),
                "error": redact(type(error).__name__)}
    return {"initialized": True, "version": reply["version"], "revision": reply["revision"], "protocol": reply["protocol"], "tools": len(reply["tools"]),
            "missing_tools": sorted(EXPECTED_TOOLS - set(reply["tools"]))}


def restart_service(project, name):
    import adm_worker as worker
    audit(project, "restart_service", service=name)
    if name == "worker":
        if sys.platform == "darwin" and launchd(worker.LABEL) not in (None, "not_loaded"):
            result = subprocess.run(["/bin/launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{worker.LABEL}"],
                                    capture_output=True, timeout=20)
            if result.returncode:
                raise ValueError("launchd could not restart the ADM worker")
            return {"service": name, "restarted": True}
        if sys.platform == "darwin" and worker.launch_agent_path().is_file():
            # The owner enabled this service. Hand the queue back to launchd instead of leaving a detached worker.
            with database() as db:
                if db.execute("SELECT 1 FROM jobs WHERE state IN ('running','publishing')").fetchone():
                    raise ValueError("Wait for the active job or cancel it before restarting the worker")
                heartbeat = setting(db, "worker", {})
            worker.shutdown_worker(heartbeat)  # First: launchd's copy would otherwise take the lock this waits on.
            try:
                worker.launch_agent(True)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                worker.ensure_worker()
                raise ValueError("launchd could not load the login service. The queue is running without it.") from None
            return {"service": name, "restarted": True, "login_service_reloaded": True}
        return {"service": name, "restarted": worker.call("restart", {})}
    if name in ("tunnel", "app"):
        # Restarting the tunnel ends this MCP call; schedule it in a separate session and reconnect.
        script = {"tunnel": restart_tunnel_script(), "app": restart_app_script()}[name]
        if name == "tunnel":
            with database() as db:
                put_setting(db, "mcp_restarted:scheduled", time.time() + 2)
        subprocess.Popen(["/bin/sh", "-c", "sleep 2; " + script], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
        return {"service": name, "scheduled": True, "reconnect_after_seconds": 10}
    raise ValueError("Use worker, tunnel or app")


def restart_tunnel_script():
    uid = os.getuid()
    parts = [f"{prefix}/bin/brew services restart {permissions.SERVICE}" for prefix in ("/opt/homebrew", "/usr/local")
             if os.access(f"{prefix}/bin/brew", os.X_OK)]
    if permissions.service_running() is False:
        parts = []
    parts += [f"/bin/launchctl kickstart -k gui/{uid}/{label}" for label in TUNNEL_AGENTS if launchd(label) not in (None, "not_loaded", "unavailable")]
    return "; ".join(parts) or "true"


def restart_app_script():
    return ("/usr/bin/osascript -e 'quit app \"AppDateManager\"'; sleep 3; /usr/bin/open -a "
            + str(APP).replace(" ", "\\ "))


# ---- projects ----

def inherit(db, identifier):
    """New projects take the owner's configured default access profile while owner host access is on."""
    record = setting(db, KEY, {})
    shared = setting(db, "development_shared", {})
    default = shared.get("profile", record.get("default_profile", "full_development"))
    if "profile" in shared or (record.get("enabled") and default):
        current = permissions.development(db, identifier)
        put_setting(db, "development_access:" + identifier, {"profile": default, "revision": current["revision"] + 1})

def register_project(caller_project, actor, draft):
    """Enroll a project remotely. It inherits the owner's default profile (inherit) and the caller's MCP scope:
    the tunnel profile's grants, or for --project tunnels membership in that tunnel's scope. Revocable per project."""
    import adm_sources as sources
    if not isinstance(draft, dict) or draft.get("id"):
        raise ValueError("Provide a new project definition")
    with database() as db:
        require(db)
    project = sources.enroll({"project": draft, "confirmed": True})
    identifier = project["id"]
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        profile = actor.get("profile")
        if profile:
            policy = setting(db, permissions.key(profile), {})
            scopes = policy.get("projects", {})
            if caller_project in scopes:
                scopes[identifier] = sorted(scopes[caller_project])
                put_setting(db, permissions.key(profile), {**policy, "projects": scopes,
                                                           "revision": policy.get("revision", 0) + 1})
        registered = setting(db, "mcp_registered", {})
        registered[identifier] = {"caller": caller_project, "profile": profile, "at": time.time(), "name": project["name"]}
        put_setting(db, "mcp_registered", registered)
        default = permissions.development(db, identifier)["profile"]
    audit(caller_project, "register_project", registered=identifier, profile=default)
    with database() as db:
        return {"project": project_row(db, identifier), "profile": default, "mcp_scope_inherited_from": caller_project}


def registered_projects():
    with database() as db:
        return setting(db, "mcp_registered", {})


def revoke_registration(identifier, confirmed):
    """Local owner control: remove a remotely registered project from every MCP scope it inherited."""
    if confirmed is not True:
        raise ValueError("Confirm the revocation locally")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        registered = setting(db, "mcp_registered", {})
        record = registered.pop(identifier, None)
        if record is None:
            raise ValueError("This project was not registered remotely")
        put_setting(db, "mcp_registered", registered)
        if record.get("profile"):
            policy = setting(db, permissions.key(record["profile"]), {})
            if policy.get("projects", {}).pop(identifier, None) is not None:
                put_setting(db, permissions.key(record["profile"]), {**policy, "revision": policy.get("revision", 0) + 1})
    audit("owner", "revoke_registration", registered=identifier)
    return status()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "job" and JOB_ID.fullmatch(sys.argv[2]):
        os.umask(0o077)
        supervise(sys.argv[2])
