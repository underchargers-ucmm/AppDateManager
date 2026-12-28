"""Bounded text-file access in an explicitly scoped, separate development checkout."""
import contextlib
import difflib
import hashlib
import os
import pathlib
import re
import shutil
import stat
import subprocess
import tempfile
import uuid

import adm_platform  # First: on Windows it makes what follows.
import fcntl
from adm_store import ROOT, database, integer, project_row, put_setting, setting, workspace_path
import adm_sources as sources

MAX_BYTES = 512 * 1024
DIFF_BYTES = 128 * 1024
PRIVATE_TEXT = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:gh[pousr]_|github_pat_|sb_secret_|sk_(?:live|test)_)[\w-]+"
    r"|(?:https?://)[^/\s]+:[^/\s]+@|\b(?:password|private_key|secret|access_token|service_role)"
    r"\s*[\"']?\s*[:=]\s*[\"'][^\"'\r\n]+|\beyJ[A-Za-z0-9_-]{16,}\."
    r"|\bAKIA[A-Z0-9]{16}\b|\bAIza[A-Za-z0-9_-]{30,}", re.I)
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
FILE_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW


def directory(project):
    path = ROOT / "development" / project
    if path.resolve() != path:
        raise ValueError("Development workspace must stay inside ADM's data directory")
    return path


def source(db, project):
    return setting(db, "development_source:" + project, {})


def status(project):
    with database() as db:
        current = project_row(db, project)
        saved = source(db, project)
    ready = directory(project).is_dir() and (saved.get("repo") == current["repo"]
                                              or sources.managed(current) and saved.get("source_type") == sources.kind(current))
    return {"ready": ready, "base_sha": saved.get("sha") if ready else None,
            "paths": current.get("workspace_paths", [])}


def initialize(runner, project, checkout, sha, git):
    path = directory(project["id"])
    with database() as db:
        saved = source(db, project["id"])
    if path.exists() and saved:
        if saved["repo"] != project["repo"] and saved.get("source_type") != project.get("source_type", False):
            raise ValueError("The existing development workspace belongs to a different repository.")
        return "Existing development checkout preserved at base " + saved["sha"]
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.exists():
        with tempfile.TemporaryDirectory(prefix=".checkout-", dir=path.parent) as temp:
            stage = pathlib.Path(temp) / "source"
            stage.mkdir(mode=0o700)
            local = sources.managed(project)
            env = {k: v for k, v in sources.local_git_env().items() if k != "PATH"} if local else None
            git(runner, stage, ["init", "--quiet", *(["--template="] if local else [])], "Initialize independent development checkout", env)
            if sources.kind(project) in sources.SNAPSHOTS:
                attrs = stage / ".git/info/attributes"
                attrs.parent.mkdir(exist_ok=True)
                attrs.write_text("* -text -crlf -ident -filter -working-tree-encoding\n")
            git(runner, stage, ["fetch", "--no-tags", "--depth=1", "--", str(checkout), sha],
                "Import the pinned source into the development checkout", env)
            git(runner, stage, ["checkout", "--quiet", "--detach", sha], "Open the pinned development source", env)
            if not local:
                git(runner, stage, ["remote", "add", "origin", project["repo"]], "Set the configured development origin")
            runner.check()
            stage.rename(path)
    # A worker interruption after the rename can safely finish the source receipt.
    if git(runner, path, ["rev-parse", "HEAD"], "Verify development source") != sha:
        raise ValueError("The unregistered development checkout uses a different commit. Review it locally.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = project_row(db, project["id"])
        if current["repo"] != project["repo"] and not sources.managed(project):
            raise ValueError("The configured repository changed while preparing the checkout.")
        put_setting(db, "development_source:" + project["id"], {"repo": project["repo"], "sha": sha,
                                                               "source_type": project.get("source_type")})
    return "Prepared an independent development checkout at " + sha


def allow(rules, path, browsing=False):
    return any(path == rule.rstrip("/") or (rule.endswith("/") and path.startswith(rule))
               or (browsing and (not path or rule.startswith(path + "/"))) for rule in rules)


def verified_workspace(project):
    current = status(project)
    if not current["ready"]:
        raise ValueError("Prepare the project's independent development checkout first")
    return directory(project), current["paths"]


@contextlib.contextmanager
def open_directory(root, parts):
    with contextlib.ExitStack() as stack:
        fd = os.open(root, DIR_FLAGS)
        stack.callback(os.close, fd)
        for part in parts:
            fd = os.open(part, DIR_FLAGS, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


def browse(project, path="", after="", limit=60):
    limit = integer(limit, 1, 100, "File page size")
    if after and len(workspace_path(after)) != 1:
        raise ValueError("Use the directory's last entry as the cursor")
    root, rules = verified_workspace(project)
    parts = workspace_path(path) if path else ()
    if not allow(rules, path, browsing=True):
        if not path:
            return {"entries": [], "next_cursor": None}
        raise ValueError("The directory is outside the approved file scope")
    entries = []
    with open_directory(root, parts) as fd, os.scandir(fd) as children:
        for count, entry in enumerate(children, start=1):
            if count > 5_000:
                raise ValueError("The directory exceeds ADM's listing limit. Open a scoped subdirectory.")
            if entry.name <= after:
                continue
            try:
                workspace_path(entry.name)
            except ValueError:
                continue
            name = "/".join((*parts, entry.name))
            if entry.is_dir(follow_symlinks=False) and allow(rules, name, browsing=True):
                entries.append({"name": entry.name, "path": name, "type": "directory"})
            elif entry.is_file(follow_symlinks=False) and allow(rules, name):
                entries.append({"name": entry.name, "path": name, "type": "file"})
    page = sorted(entries, key=lambda entry: entry["name"])[:limit]
    return {"entries": page, "next_cursor": page[-1]["name"] if len(entries) > limit else None}


def readable(content):
    if b"\0" in content or len(content) > MAX_BYTES:
        raise ValueError("File access supports UTF-8 text up to 512 KiB")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("File access supports UTF-8 text up to 512 KiB") from None
    if PRIVATE_TEXT.search(text):
        raise ValueError("File contains material that must stay in the local credential store")
    return text


def file_bytes(fd, name):
    with os.fdopen(os.open(name, FILE_FLAGS, dir_fd=fd), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Open a regular workspace file with no external links")
        content = file.read(MAX_BYTES + 1)
    return content, info


@contextlib.contextmanager
def workspace_lock(root, project):
    lock = os.open(root.parent / ("." + project + ".file-lock"), os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(lock, "r+b") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another ADM operation is modifying this development checkout.") from None
        yield


def read(project, path):
    root, rules = verified_workspace(project)
    parts = workspace_path(path)
    if not allow(rules, path):
        raise ValueError("The file is outside the approved file scope")
    with open_directory(root, parts[:-1]) as fd:
        content, _ = file_bytes(fd, parts[-1])
    return {"path": path, "content": readable(content), "sha256": hashlib.sha256(content).hexdigest()}


def diff(project, path, context=3):
    context = integer(context, 0, 8, "Diff context lines")
    current = read(project, path)
    root = directory(project)
    with database() as db:
        base = source(db, project)["sha"]
    env = {**(adm_platform.adm_windows.basics() if adm_platform.WINDOWS else {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}), "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    executable = shutil.which("git", path=env["PATH"])
    if not executable:
        raise ValueError("Git is required to compare the development file with its base")

    def git(*args):
        try:
            return subprocess.check_output([executable, "--literal-pathspecs", *args], cwd=root, env=env,
                                           stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            raise ValueError("Git could not read the pinned development base") from None

    entry = git("ls-tree", "-z", base, "--", path)
    original = ""
    if entry:
        metadata, _, _ = entry.partition(b"\t")
        mode, kind, obj = metadata.decode().split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError("The pinned path is outside regular file comparison")
        if int(git("cat-file", "-s", obj)) > DIFF_BYTES:
            raise ValueError("Diff supports files up to 128 KiB")
        original = readable(git("cat-file", "blob", obj))
    if len(current["content"].encode()) > DIFF_BYTES:
        raise ValueError("Diff supports files up to 128 KiB")
    before, after = original.splitlines(keepends=True), current["content"].splitlines(keepends=True)
    if max(len(before), len(after)) > 4000:
        raise ValueError("Diff supports files up to 4,000 lines")
    lines = difflib.unified_diff(before, after, n=context, fromfile="base/" + path,
                                 tofile="workspace/" + path)
    patch = []
    length = 0
    for line in lines:
        fragment = line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
        size = len(fragment.encode())
        if length + size > 48 * 1024:
            return {"path": path, "base_sha": base, "sha256": current["sha256"],
                    "diff": "".join(patch), "truncated": True}
        patch.append(fragment)
        length += size
    return {"path": path, "base_sha": base, "sha256": current["sha256"], "diff": "".join(patch), "truncated": False}


def write(project, path, content, expected, approved, lease_id=None, fence=None):
    if approved is not True:
        raise ValueError("Approve the workspace file change")
    if not isinstance(content, str) or len(content) > MAX_BYTES:
        raise ValueError("File access supports UTF-8 text up to 512 KiB")
    encoded = content.encode("utf-8")
    readable(encoded)
    if expected is not None and (not isinstance(expected, str) or not re.fullmatch("[a-f0-9]{64}", expected)):
        raise ValueError("Use the current SHA-256 for replacement, or omit it for a new file")
    root, rules = verified_workspace(project)
    parts = workspace_path(path)
    if not allow(rules, path):
        raise ValueError("The file is outside the approved file scope")
    from adm_regression import allow_write
    from adm_cloud import workspace_lease
    with workspace_lock(root, project), workspace_lease(project,lease_id,fence), allow_write(project, path), open_directory(root, parts[:-1]) as fd:
        name = parts[-1]
        try:
            previous, info = file_bytes(fd, name)
        except FileNotFoundError:
            previous, info = None, None
        before = hashlib.sha256(previous).hexdigest() if previous is not None else None
        if expected != before:
            raise ValueError("The file changed. Read the current revision before saving.")
        if previous is not None:
            readable(previous)
        temp = ".adm-write-" + uuid.uuid4().hex
        try:
            file_fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
            with os.fdopen(file_fd, "wb") as file:
                if info and info.st_mode & 0o100:
                    os.fchmod(file.fileno(), 0o700)
                file.write(encoded)
                file.flush()
                os.fsync(file.fileno())
            if before is None:
                os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            else:
                latest, latest_info = file_bytes(fd, name)
                if info.st_ino != latest_info.st_ino or latest != previous:
                    raise ValueError("The file changed while saving. Read the current revision and retry.")
                os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            try:
                os.unlink(temp, dir_fd=fd)
            except FileNotFoundError:
                pass
    return {"path": path, "previous_sha256": before, "sha256": hashlib.sha256(encoded).hexdigest()}
