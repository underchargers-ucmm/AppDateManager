"""Import approved local sources without executing them. Git stores every pinned revision."""
import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tempfile
import time
import unicodedata
import zipfile

import adm_platform  # First: on Windows it makes what follows.
import fcntl
import adm_store as store

TYPES = ("remote_git", "local_git", "git_bundle", "local_folder", "zip_archive")
ARCHIVES = ("git_bundle", "zip_archive")
SNAPSHOTS = ("local_folder", "zip_archive")
EXCLUDED = {".git", ".hg", ".svn", "__macosx", ".ds_store", "node_modules", ".gradle", ".expo",
            ".next", ".nuxt", ".turbo", ".cache", ".venv", "__pycache__", ".pytest_cache", "pods",
            "deriveddata", "build", "dist", "target", "coverage", "local.properties", ".npmrc", ".netrc",
            ".ssh", ".aws", ".gnupg", "credentials", "secrets"}
ENV_TEMPLATES = {".env.example", ".env.sample", ".env.template", ".env.defaults", ".env.local.example", ".env.required"}
MAX_ENTRIES = 100_000
MAX_BYTES = 2 * 1024**3
MAX_FILE = 512 * 1024**2
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,199}")


def kind(project):
    return project.get("source_type") or ("local_git" if Path(project["repo"]).is_absolute() else "remote_git")


def managed(project):
    return project.get("source_type") in TYPES[1:]


def checkout(root, project):
    key = "managed" if managed(project) else hashlib.sha256(project["repo"].encode()).hexdigest()[:20]
    if project.get("_qa"):
        key += "-qa"
    return root / "workspaces" / project["id"] / key


def location(raw, source_type, *, existing=False):
    if not isinstance(raw, str) or not raw.strip() or any(ord(c) < 32 for c in raw):
        raise ValueError("Enter a valid source location.")
    path = Path(raw.strip()).expanduser()
    if not path.is_absolute():
        raise ValueError("Choose an absolute local source path.")
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError("The selected source path does not exist or is unavailable.") from None
    if (existing and resolved != path) or path.is_symlink():
        raise ValueError("The approved source path may not be redirected through a symlink.")
    if resolved.is_relative_to(store.ROOT) or store.ROOT.is_relative_to(resolved) or resolved == Path.home().resolve():
        raise ValueError("Choose a dedicated source path outside ADM state.")
    if source_type in ARCHIVES:
        if not resolved.is_file() or (source_type == "zip_archive" and resolved.suffix.lower() != ".zip"):
            raise ValueError("Choose a regular Git bundle or ZIP file of the selected type.")
    elif not resolved.is_dir():
        raise ValueError("Choose the source directory.")
    return resolved


def key(project, label):
    return "source:" + project["id"] + ":" + label


def repository(project):
    repo = store.ROOT / "sources" / project["id"]
    if repo.resolve() != repo:
        raise ValueError("Managed source storage must stay inside ADM state.")
    return repo


def local_git_env():
    return {"PATH": os.environ.get("PATH", os.defpath), "LC_ALL": "C", "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "file",
            "GIT_NO_REPLACE_OBJECTS": "1"}


def git(repo, *args, stdin=None, extra=None, allowed=(0,), error="Git could not validate the selected source."):
    try:
        result = subprocess.run(
            ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "fetch.fsckObjects=true",
             "-c", "core.protectHFS=true", "-c", "core.protectNTFS=true", *args],
            cwd=repo, env={**local_git_env(), **(extra or {})}, input=stdin, capture_output=True, timeout=180,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Git source verification timed out.") from None
    except OSError:
        raise ValueError("Git or the managed source directory is unavailable.") from None
    if result.returncode not in allowed:
        raise ValueError(error)
    return result


def output(repo, *args, **kwargs):
    return git(repo, *args, **kwargs).stdout.decode().strip()


@contextlib.contextmanager
def locked(project):
    repo = repository(project)
    if not repo.is_dir():
        raise ValueError("The managed source repository is missing.")
    with (repo / "adm-source.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield repo


def valid_revision(sha):
    if not isinstance(sha, str) or not store.SHA.fullmatch(sha):
        raise ValueError("Select a full source revision identifier.")
    return sha


def excluded(name):
    lower = name.casefold()
    return lower in EXCLUDED or (lower.startswith(".env") and lower not in ENV_TEMPLATES) or bool(
        store.PRIVATE_FILE.search(lower) and not lower.endswith((".md", ".py", ".ts", ".tsx", ".js", ".swift", ".kt"))
    ) or lower.endswith((".apk", ".aab", ".ipa", ".dmg", ".pyc"))


def relative(raw):
    parts = raw.split("/")
    if (len(raw) > 1024 or any(p in ("", ".", "..") or p.endswith((".", " ")) for p in parts)
            or "\\" in raw or ":" in raw or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in raw)):
        raise ValueError("Source contains an unsafe or unsupported path.")
    return PurePosixPath(raw)


def portable_path(item, names):
    for part in (*item.parents, item):
        folded = unicodedata.normalize("NFC", str(part).casefold())
        if names.setdefault(folded, part) != part:
            raise ValueError("Source contains paths that collide on case-insensitive filesystems.")


def copy_regular(fd, name, dest, limit):
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as source:
        before = os.fstat(source.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ValueError("Source exceeds the file size limit or contains a special file.")
        with dest.open("xb") as target:
            remaining = before.st_size
            while remaining:
                block = source.read(min(remaining, 1024**2))
                if not block:
                    raise ValueError("Source changed during import. Retry after it is stable.")
                target.write(block)
                remaining -= len(block)
        after = os.fstat(source.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("Source changed during import. Retry after it is stable.")
        dest.chmod(0o700 if before.st_mode & stat.S_IXUSR else 0o600)
    return before.st_size


def copy_folder(path, dest):
    size, count = 0, 0
    root = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for raw, dirs, files, fd in os.fwalk(".", dir_fd=root, follow_symlinks=False):
            parts = Path(raw).parts
            target = dest / Path(raw)
            target.mkdir(parents=True, exist_ok=True)
            dirs[:] = [name for name in dirs if not excluded(name)]
            file_names = set(files)
            for name in dirs + files:
                if excluded(name):
                    continue
                relative("/".join((*parts, name)))
                count += 1
                if count > MAX_ENTRIES or stat.S_ISLNK(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                    raise ValueError("Source exceeds the entry limit or contains a symlink.")
                if name in file_names:
                    size += copy_regular(fd, name, target / name, min(MAX_FILE, MAX_BYTES - size))
    finally:
        os.close(root)


def extract_zip(path, dest):
    size, names, written = 0, {}, set()
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ENTRIES:
            raise ValueError("ZIP exceeds the entry limit.")
        for entry in entries:
            item = relative(entry.filename.removesuffix("/"))
            mode = entry.external_attr >> 16
            expected = stat.S_IFDIR if entry.is_dir() else stat.S_IFREG
            if (entry.orig_filename != entry.filename or entry.flag_bits & 1 or stat.S_IFMT(mode) not in (0, expected)
                    or entry.file_size > MAX_FILE or item in written):
                raise ValueError("ZIP contains duplicate, oversized, encrypted, or unsafe entries.")
            written.add(item)
            portable_path(item, names)
            size += entry.file_size
            if size > MAX_BYTES:
                raise ValueError("ZIP exceeds the expanded size limit.")
            if entry.is_dir():
                continue
            target = dest / item
            with archive.open(entry) as source:
                if any(excluded(part) for part in item.parts):
                    while source.read(1024**2):
                        pass
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as stream:
                    shutil.copyfileobj(source, stream, 1024**2)
                target.chmod(0o700 if mode & stat.S_IXUSR else 0o600)


def structure(root):
    for adapter, markers in (
        ("expo", ("app.json", "app.config.js", "app.config.ts")), ("web", ("package.json",)),
        ("android", ("gradlew",)), ("ios", ("*.xcodeproj", "*.xcworkspace", "Package.swift")),
        ("flutter", ("pubspec.yaml",)), ("rust", ("Cargo.toml",)), ("custom", ("pyproject.toml", "Makefile")),
    ):
        if any(next(root.glob(marker), None) for marker in markers):
            return adapter
    return None


def snapshot(repo, root, directory):
    app = root / directory
    if not app.is_dir():
        raise ValueError("The application directory was not found in the source.")
    paths = sorted(p for p in root.rglob("*") if p.is_file())
    if not paths:
        raise ValueError("No eligible source files were found.")
    with tempfile.TemporaryDirectory(dir=repo) as work:
        env = {"GIT_INDEX_FILE": str(Path(work) / "index"), "GIT_WORK_TREE": str(root)}
        names = [os.fsencode(p.relative_to(root)) for p in paths]
        ignored = git(repo, "check-ignore", "--no-index", "-z", "--stdin", stdin=b"\0".join(names) + b"\0",
                      extra=env, allowed=(0, 1)).stdout.split(b"\0")
        keep = set(names).difference(ignored)
        files = [(path, name) for path, name in zip(paths, names) if name in keep]
        if not files:
            raise ValueError("All source files were excluded by .gitignore.")
        objects = git(repo, "hash-object", "-w", "--no-filters", "--stdin-paths",
                      stdin=b"\n".join(os.fsencode(path) for path, _ in files) + b"\n").stdout.splitlines()
        index = b"".join((b"100755" if path.stat().st_mode & stat.S_IXUSR else b"100644") + b" " + oid
                         + b"\t" + name + b"\0" for (path, name), oid in zip(files, objects, strict=True))
        git(repo, "update-index", "-z", "--index-info", stdin=index, extra=env)
        tree = output(repo, "write-tree", extra=env)
        identity = {"GIT_" + role + "_" + k: v for role in ("AUTHOR", "COMMITTER") for k, v in
                    (("NAME", "AppDateManager"), ("EMAIL", "snapshot@adm.invalid"), ("DATE", "2000-01-01T00:00:00Z"))}
        sha = output(repo, "commit-tree", tree, "-m", "ADM source snapshot", extra=identity)
    return sha, structure(app)


def git_directory(path):
    repo = path / ".git" if (path / ".git").exists() else path
    if (not repo.is_dir() or repo.resolve() != repo or (repo / "info/grafts").exists() or not (repo / "HEAD").is_file()
            or not (repo / "objects").is_dir() or (repo / "commondir").exists()
            or (repo / "objects/info/alternates").exists()):
        raise ValueError("Select a self-contained Git checkout or bare repository.")
    for raw, dirs, files in os.walk(repo):
        # Git worktree contents are never inspected by the local Git importer.
        if repo == path and Path(raw) == repo:
            dirs[:] = [name for name in dirs if name in ("objects", "refs")]
        if any((Path(raw) / name).is_symlink() for name in dirs + files):
            raise ValueError("Git storage cannot use symlinks outside the approved repository.")
    config = git(repo, "config", "--file", str(repo / "config"), "--no-includes", "--name-only", "--list").stdout.lower()
    if any(name.startswith((b"include.", b"includeif.")) for name in config.splitlines()):
        raise ValueError("Use a self-contained repository without included Git configuration.")
    return repo


def ancestor(repo, before, after):
    return git(repo, "merge-base", "--is-ancestor", before, after, allowed=(0, 1)).returncode == 0


def check_tree(repo, sha, directory):
    tree = git(repo, "ls-tree", "-rz", sha).stdout
    names = {}
    for entry in tree.split(b"\0")[:-1]:
        meta, name = entry.split(b"\t", 1)
        portable_path(relative(os.fsdecode(name)), names)
        if meta.startswith((b"120000 ", b"160000 ")):
            raise ValueError("Imported revisions cannot contain symlinks or submodules.")
    if directory != "." and output(repo, "cat-file", "-t", sha + ":" + directory) != "tree":
        raise ValueError("The application directory does not exist in this source revision.")


def git_stat(repo):
    info = repo.stat()
    return getattr(info, "st_birthtime", None), info.st_dev, info.st_ino


def git_identity(project, *, legacy=False):
    path = location(project["repo"], "local_git", existing=True)
    repo = path / ".git" if (path / ".git").exists() else path
    if repo.resolve() != repo:
        raise ValueError("The enrolled Git directory changed.")
    born, device, inode = git_stat(repo)
    # macOS renumbers st_dev on restart; creation time and inode still identify the directory.
    return [str(repo), device if legacy or born is None else born, inode, project["branch"], project["directory"]]


def same_repository(project, recorded):
    # Receipts from 0.5.20 and earlier hold the device number and must still match it exactly.
    return recorded in (git_identity(project), git_identity(project, legacy=True))


def replaced(project, current):
    """The enrolled path now holds a different Git directory than the last accepted import."""
    recorded = current.get("git_identity")
    return bool(recorded) and not same_repository(project, recorded)


def review_id(pending):
    # Binds an approval to one staged candidate, including its repository identity and staging time.
    return hashlib.sha256(store.encode(pending).encode()).hexdigest()


def import_revision(repo, project, path, checksum=None):
    source_type = kind(project)
    sha256 = None
    if checksum and (source_type not in ARCHIVES or not re.fullmatch(r"[A-Fa-f0-9]{64}", checksum)):
        raise ValueError("Enter the expected 64-digit SHA-256 for the archive or bundle.")
    with tempfile.TemporaryDirectory(prefix="adm-intake-", dir=repo) as work:
        stage = Path(work)
        if source_type in ARCHIVES:
            incoming = stage / "source"
            copy_regular(None, path, incoming, MAX_BYTES)
            sha256 = store.digest_file(incoming)
            if checksum and sha256 != checksum.lower():
                raise ValueError("The source SHA-256 does not match the expected checksum.")
            path = incoming
        branch, branches, source_head, detected = project["branch"], {}, None, None
        if source_type in SNAPSHOTS:
            root = stage / "tree"
            root.mkdir()
            if source_type == "zip_archive":
                try:
                    extract_zip(path, root)
                except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError):
                    raise ValueError("The source ZIP is corrupt or uses an unsupported layout or compression.") from None
                children = list(root.iterdir())
                if len(children) == 1 and children[0].is_dir() and not structure(root):
                    root = children[0]
            else:
                copy_folder(path, root)
            sha, detected = snapshot(repo, root, project["directory"])
        else:
            if source_type == "local_git":
                selected = {**project, "repo": str(path)}
                identity = git_identity(selected)
                path = git_directory(path)
                source_head = output(path, "rev-parse", "--verify", "HEAD^{commit}")
                if not branch:
                    branch = output(path, "symbolic-ref", "--quiet", "--short", "HEAD", allowed=(0, 1))
            else:
                git(repo, "bundle", "verify", str(path),
                    error="Git bundle verification failed. Import a full bundle first or supply its incremental prerequisites.")
            git(repo, "fetch", "--prune", "--no-tags", "--no-write-fetch-head", "--atomic", "--", str(path),
                "+refs/heads/*:refs/adm/incoming/*", error="Git could not import the verified branches.")
            for line in output(repo, "for-each-ref", "--format=%(objectname) %(refname:strip=3)", "refs/adm/incoming/").splitlines():
                oid, name = line.split(" ", 1)
                if BRANCH.fullmatch(name):
                    branches[name] = valid_revision(oid)
            if not branch and len(branches) == 1:
                branch = next(iter(branches))
            if branch not in branches:
                raise ValueError("Select a branch present in the source. Detached repositories need a named branch.")
            sha = branches[branch]
            if pin := project.get("_initial_source_revision"):
                valid_revision(pin)
                if not ancestor(repo, pin, sha):
                    raise ValueError("The selected revision is not part of the tracked branch.")
                sha = pin
        valid_revision(sha)
        check_tree(repo, sha, project["directory"])
        for oid in {sha, *branches.values()}:
            git(repo, "update-ref", "refs/adm/revisions/" + oid, oid)
        scope = {}
        if source_type == "local_git":
            identity[3] = branch
            if identity != git_identity({**selected, "branch": branch}):
                raise ValueError("The source changed during import.")
            scope["git_identity"] = identity
        return {**scope, "sha": sha, "sha256": sha256, "branch": branch, "branches": branches, "source_head": source_head,
                "detected_adapter": detected, "observed": time.time()}


def head(db, project):
    return store.setting(db, key(project, "head"), {})


def receipt(db, project, candidate, previous):
    current = {**candidate, "previous": previous}
    store.put_setting(db, key(project, "head"), current)
    store.put_setting(db, key(project, "revision:" + candidate["sha"]), current)
    store.put_setting(db, key(project, "pending"), None)
    db.execute("UPDATE projects SET remote_sha=?,poll_error=NULL WHERE id=?", (candidate["sha"], project["id"]))
    return current


def enroll(data):
    if data.get("confirmed") is not True or data.get("_actor"):
        raise ValueError("Review and approve this source locally in ADM before enrollment.")
    draft = data["project"]
    project = store.normalize(draft)
    environment = draft.get("build_environment", "development")
    if environment not in ("development", "staging", "production"):
        raise ValueError("Select a supported build environment.")
    if draft.get("id"):
        raise ValueError("Enrollment creates a new project.")
    if not managed(project):
        with store.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if store.setting(db, "self_update_pending", None):
                raise ValueError("Finish the ADM update before enrolling a project.")
            if kind(project) == "remote_git":
                git(store.ROOT, "check-ref-format", "refs/heads/" + project["branch"], error="Select a valid Git branch.")
            project = store.save_project(db, draft, enrolling=True)
            store.put_setting(db, "environment_profile:" + project["id"], environment)
            import adm_host
            adm_host.inherit(db, project["id"])
            return store.project_row(db, project["id"])
    path = location(project["repo"], kind(project))
    project["repo"] = str(path)
    with store.database() as db:
        if project["branch"] or kind(project) in SNAPSHOTS:
            store.reject_duplicate(db, project)
    repo = repository(project)
    repo.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    repo.mkdir(mode=0o700)
    try:
        git(repo, "init", "--bare", "--quiet", "--template=")
        candidate = import_revision(repo, {**project, "_initial_source_revision": draft.get("source_revision")},
                                    path, draft.get("source_checksum"))
        project["branch"] = candidate["branch"]
        with store.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if store.setting(db, "self_update_pending", None):
                raise ValueError("Finish the ADM update before enrolling a project.")
            project = store.save_project(db, project, enrolling=True)
            store.put_setting(db, "environment_profile:" + project["id"], environment)
            import adm_host
            adm_host.inherit(db, project["id"])
            receipt(db, project, candidate, None)
            return store.project_row(db, project["id"])
    except BaseException:
        shutil.rmtree(repo)
        raise


def review_candidate(db, repo, project, candidate, current):
    previous = current["sha"]
    sha = candidate["sha"]
    if kind(project) in SNAPSHOTS:
        if sha != previous and store.setting(db, key(project, "revision:" + sha), None):
            raise ValueError("This snapshot is an older source revision. Select it from history to build it.")
    else:
        for branch, oid in candidate["branches"].items():
            prior = current["branches"].get(branch)
            if prior and prior != oid and not ancestor(repo, prior, oid):
                raise ValueError(f"The Git import would replace the branch {branch} with older or unrelated history.")
        if not ancestor(repo, previous, sha):
            raise ValueError("The incoming commit would replace older or unrelated history.")
        candidate["branches"] = {**current["branches"], **candidate["branches"]}
    return {**candidate, "previous": previous}


def refresh(project, details=None, check=lambda: None):
    with locked(project) as repo:
        with store.database() as db:
            active = store.project_row(db, project["id"])
            current = head(db, active)
            if not current:
                raise ValueError("The project has no verified source revision.")
            if details is None and store.setting(db, key(active, "pending"), None):
                return current["sha"], "An incoming source revision is waiting for local review."
            if details is not None and details.get("expected_sha") != current["sha"]:
                raise ValueError("The current source changed. Reload the revisions before importing.")
        chosen = details.get("path", "") if details else ""
        if details is not None and kind(active) == "local_git":
            if chosen and chosen != active["repo"]:
                raise ValueError("Review the replacement at the enrolled repository path.")
            chosen = ""
            if not replaced(active, current):
                raise ValueError("This repository has not been replaced. Use Refresh source.")
        path = location(chosen or active["repo"], kind(active), existing=not chosen)
        candidate = import_revision(repo, active, path, details.get("checksum") if details else None)
        check()
        with store.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if store.setting(db, "self_update_pending", None):
                raise ValueError("Finish the ADM update before changing the source.")
            if store.project_row(db, active["id"])["revision"] != active["revision"]:
                raise ValueError("Project settings changed. Retry from the current configuration.")
            if details is None and kind(active) == "local_git":
                if replaced(active, current) or candidate["git_identity"] != git_identity(active):
                    raise ValueError("The Git repository changed. Choose Review repository replacement in Projects.")
                if not current.get("git_identity"):
                    # Upgrade an old receipt only from previously approved tracked history.
                    prior = current
                    while prior and not store.setting(db, key(active, "approved:" + prior["sha"]), False):
                        previous = prior.get("previous")
                        prior = store.setting(db, key(active, "revision:" + previous), {}) if previous else {}
                    if not prior or prior["branch"] != active["branch"] or not ancestor(repo, prior["sha"], current["sha"]):
                        candidate.pop("git_identity")
            candidate = review_candidate(db, repo, active, candidate, current)
            if details is not None or kind(active) == "zip_archive" and candidate["sha"] != current["sha"]:
                pending = {**candidate, "path": str(path), "config_revision": active["revision"]}
                store.put_setting(db, key(active, "pending"), pending)
                if kind(active) != "local_git":  # A replaced repository stays blocked until it is approved.
                    db.execute("UPDATE projects SET poll_error=NULL WHERE id=?", (active["id"],))
                return current["sha"], "Source revision is ready for local review."
            new = candidate["sha"] != current["sha"]
            receipt(db, active, candidate, current["sha"] if new else current["previous"])
            return candidate["sha"], "Source refreshed." if new else "Source is up to date."


def apply_candidate(project, expected_sha, checksum, expected_head, review=None):
    with locked(project), store.database() as db:
        db.execute("BEGIN IMMEDIATE")
        active = store.project_row(db, project["id"])
        current = head(db, active)
        pending = store.setting(db, key(active, "pending"), None)
        if (not pending or current["sha"] != expected_head or pending["sha"] != expected_sha
                or pending["sha256"] != checksum or active["revision"] != pending["config_revision"]):
            raise ValueError("The incoming source or configuration changed. Review the current import.")
        if store.setting(db, "self_update_pending", None):
            raise ValueError("Finish the ADM update before changing the source.")
        if kind(active) == "local_git":
            live = git_directory(location(active["repo"], "local_git", existing=True))
            tip = output(live, "rev-parse", "--verify", "refs/heads/" + active["branch"] + "^{commit}")
            if review != review_id(pending) or pending["git_identity"] != git_identity(active) or tip != pending["sha"]:
                raise ValueError("The repository changed after this review. Review the replacement again.")
            log = store.setting(db, key(active, "replacements"), [])
            store.put_setting(db, key(active, "replacements"), [
                {"approved": time.time(), "from": current["git_identity"], "to": pending["git_identity"],
                 "from_sha": expected_head, "to_sha": expected_sha}, *log][:20])
        if pending["path"] != active["repo"]:
            row = db.execute("SELECT config FROM projects WHERE id=?", (active["id"],)).fetchone()
            config = {**json.loads(row["config"]), "repo": pending["path"]}
            store.reject_duplicate(db, config)
            db.execute("UPDATE projects SET config=? WHERE id=?", (store.encode(config), active["id"]))
        candidate = {k: v for k, v in pending.items() if k not in ("path", "config_revision", "previous")}
        return receipt(db, active, candidate, expected_head if expected_head != expected_sha else current["previous"])


def reject_candidate(project, review):
    with locked(project), store.database() as db:
        db.execute("BEGIN IMMEDIATE")
        pending = store.setting(db, key(project, "pending"), None)
        if not pending or review != review_id(pending):
            raise ValueError("The incoming source changed. Review the current import.")
        store.put_setting(db, key(project, "pending"), None)


def execution_allowed(db, project, sha):
    if store.setting(db, key(project, "approved:" + sha), False):
        return True
    if kind(project) != "local_git":
        return False
    import adm_permissions
    if not adm_permissions.full_development(db, project["id"]):
        return False
    receipt = store.setting(db, key(project, "revision:" + sha), {})
    branch = project["branch"]
    return (receipt.get("branches", {}).get(branch) == sha and receipt.get("branch") == branch
            and bool(receipt.get("git_identity")) and receipt["git_identity"] == head(db, project).get("git_identity")
            and same_repository(project, receipt["git_identity"]))


def pinned(db, project, sha, *, execute=False):
    valid_revision(sha)
    active = store.project_row(db, project["id"])
    if not managed(active) or kind(active) != kind(project):
        raise ValueError("The enrolled source changed.")
    repo = repository(active)
    if not store.setting(db, key(active, "revision:" + sha), None):
        branches = head(db, active).get("branches", {})
        exists = git(repo, "cat-file", "-e", sha + "^{commit}", allowed=(0, 1, 128)).returncode == 0
        if not exists or not any(ancestor(repo, sha, tip) for tip in branches.values()):
            raise ValueError("The revision is not part of the enrolled source history.")
    if any(active[field] != project[field] for field in ("repo", "branch", "directory")):
        raise ValueError("The enrolled source changed.")
    if execute and not execution_allowed(db, active, sha):
        raise ValueError("Approve execution of this exact source revision locally in Projects.")
    if execute:
        check_tree(repo, sha, active["directory"])
    return repo


def approve(project, sha):
    with locked(project), store.database() as db:
        db.execute("BEGIN IMMEDIATE")
        repo = pinned(db, project, sha)
        check_tree(repo, sha, project["directory"])
        git(repo, "update-ref", "refs/adm/revisions/" + sha, sha)
        store.put_setting(db, key(project, "approved:" + sha), True)
        return True


def replacement_review(db, project, repo, current, pending):
    """Local-only facts the owner compares before approving; never returned to MCP callers."""
    before, after = current["git_identity"], pending["git_identity"]
    span = pending["previous"] + ".." + pending["sha"]
    warnings = []
    # Only 0.5.20 receipts hold a volume number; a different creation time means the folder was recreated.
    if before[0] == after[0] and before[2] == after[2] and isinstance(before[1], int):
        warnings.append("Path and folder ID are unchanged; only the volume number differs. macOS can renumber volumes after a restart.")
    else:
        warnings.append("This is a different Git folder from the one last accepted.")
    if pending["sha"] == pending["previous"]:
        warnings.append("The incoming revision is identical to the accepted one.")
    if pending["source_head"] != pending["sha"]:
        warnings.append("The checkout is not on the tracked branch tip. ADM imports the tracked branch.")
    incoming = output(repo, "for-each-ref", "--format=%(refname:strip=3)", "refs/adm/incoming/").splitlines()
    if missing := sorted(set(current["branches"]) - set(incoming)):
        warnings.append("Branches missing from this repository, kept from the earlier import: " + ", ".join(missing))
    import adm_permissions
    warnings.append("Full Development lets this revision run without a separate execution approval."
                    if adm_permissions.full_development(db, project["id"])
                    else "Running this revision still needs its own execution approval.")
    return {"before": before[:3], "after": after[:3], "commits": int(output(repo, "rev-list", "--count", span)),
            "log": output(repo, "log", "--max-count=8", "--format=%h %s", span).splitlines(), "warnings": warnings}


def status(db, project, requested=None, *, local=False):
    if not managed(project):
        return {"type": kind(project), "head": project["remote_sha"], "previous": None, "pending": None,
                "revisions": [{"sha": project["remote_sha"], "approved": True}] if project["remote_sha"] else []}
    current = head(db, project)
    pending = store.setting(db, key(project, "pending"), None)
    revisions = [row[0].rsplit(":", 1)[1] for row in db.execute(
        "SELECT key FROM settings WHERE key LIKE ? ORDER BY rowid DESC LIMIT 60", (key(project, "revision:%"),))]
    branches = current.get("branches", {})
    repo = repository(project)
    if branches:
        revisions += output(repo, "rev-list", "--max-count=60", *set(branches.values())).splitlines()
    if requested:
        pinned(db, project, requested)
        revisions.insert(0, requested)
    def changes(before, after):
        return output(repo, "diff", "--no-ext-diff", "--shortstat", before, after)
    extra = {}
    if local and kind(project) == "local_git":
        with contextlib.suppress(ValueError):  # An unavailable path is reported by the refresh itself.
            extra["replaced"] = replaced(project, current)
        extra["replacements"] = store.setting(db, key(project, "replacements"), [])
    if pending and current.get("sha"):
        staged = pending
        pending = {k: staged[k] for k in ("sha", "sha256", "observed", "previous")}
        pending["changes"] = changes(pending["previous"], pending["sha"])
        if local:
            pending["review"] = review_id(staged)
            if kind(project) == "local_git":
                pending["replacement"] = replacement_review(db, project, repo, current, staged)
    return {**extra, "type": kind(project), "head": current.get("sha"), "previous": current.get("previous"),
            "changes": changes(current["previous"], current["sha"]) if current.get("previous") else None,
            "sha256": current.get("sha256"), "source_head": current.get("source_head"), "branches": sorted(branches),
            "detected_adapter": current.get("detected_adapter"), "pending": pending,
            "revisions": [{"sha": sha, "approved": execution_allowed(db, project, sha)}
                          for sha in list(dict.fromkeys(revisions))[:60]]}
