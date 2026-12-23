"""Bounded, reviewable and recoverable cleanup of an approved ADM workspace.

No arbitrary host paths, recursive delete, secret reads, or remote permission grants.
A scan only inventories; a plan selects exact hashes; remove quarantines the bytes.
"""
import contextlib
import hashlib
import json
import os
import re
import stat
import time
import uuid
from collections import Counter

import adm_files as files
import adm_permissions as permissions
from adm_store import database, put_setting, setting, workspace_path

MAX_ENTRIES = 10000
MAX_FILES = 200
MAX_FILE = 256 * 1024 * 1024
MAX_BYTES = 512 * 1024 * 1024
TTL = 1800
ID = re.compile(r"[a-f0-9]{32}\Z")
PROTECTED = {"agents.md", "claude.md", "session_state.md", "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "cargo.toml", "cargo.lock", "podfile", "podfile.lock", "gradlew", "gradlew.bat", "eas.json", "app.json", "app.config.js", "app.config.ts", "tsconfig.json", "tauri.conf.json"}
PRIVATE_PARTS = {"governance", "migrations", "secrets", "credentials", "keystore", "keychain", "signing", "backups", "backup"}
GENERATED = {"node_modules", "dist", "build", "coverage", "target", "__pycache__"}
ARTIFACTS = {".apk", ".aab", ".ipa", ".dmg", ".zip", ".tar", ".gz", ".bundle"}


def operation(db, project, actor, name):
    if name not in permissions.mcp_grants(db, project, actor):
        raise ValueError("Grant this cleanup operation to the exact project in local ADM permissions")


def safe_path(path, rules):
    parts = workspace_path(path)
    if not files.allow(rules, path):
        raise ValueError("Outside approved workspace file scope")
    if any(part.casefold() in PRIVATE_PARTS for part in parts) or parts[-1].casefold() in PROTECTED:
        raise ValueError("Protected project file")
    return parts


def category(path):
    parts = path.casefold().split('/')
    name = parts[-1]
    if any(part in GENERATED for part in parts[:-1]):
        return "generated-review"
    if any(name.endswith(suffix) for suffix in ARTIFACTS):
        return "artifact-review"
    if name.endswith(('.md', '.pdf', '.csv', '.txt', '.log')):
        return "document-review"
    return "source-review"


def fingerprint(fd, name, budget=MAX_FILE):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=fd), 'rb') as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError("Only regular, singly linked files can be cleaned")
        if before.st_size > min(MAX_FILE, budget):
            raise ValueError("File exceeds cleanup hashing budget")
        sha = hashlib.sha256()
        remaining = before.st_size
        sample = bytearray()
        while remaining:
            chunk = stream.read(min(1024 * 1024, remaining))
            if not chunk:
                raise ValueError("File changed during scan")
            sha.update(chunk)
            if len(sample) <= files.MAX_BYTES:
                sample.extend(chunk[:max(0, files.MAX_BYTES + 1 - len(sample))])
            remaining -= len(chunk)
        after = os.fstat(stream.fileno())
        key = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink)
        if key(before) != key(after) or stream.read(1):
            raise ValueError("File changed during scan")
        if b'\0' not in sample and files.PRIVATE_TEXT.search(sample.decode('utf-8', errors='ignore')):
            raise ValueError("Credential-related content is protected")
    return {"sha256": sha.hexdigest(), "size": before.st_size, "modified_ns": before.st_mtime_ns,
            "device": before.st_dev, "inode": before.st_ino}


def scan(project, actor, path='', limit=100):
    if type(limit) is not int or not 1 <= limit <= MAX_FILES:
        raise ValueError("Choose 1 to 200 files per scoped scan")
    root, rules = files.verified_workspace(project)
    parts = workspace_path(path) if path else ()
    if not files.allow(rules, path, browsing=True):
        raise ValueError("Choose an approved workspace directory first")
    with database() as db:
        operation(db, project, actor, 'scan_project_cleanup')
    result, seen, skipped, total = [], 0, 0, 0
    truncated = False
    # Iterative descriptor-based traversal. Never follow links or hidden paths.
    stack = [parts]
    while stack and not truncated:
        prefix = stack.pop()
        with files.open_directory(root, prefix) as fd, os.scandir(fd) as listing:
            for entry in listing:
                seen += 1
                if seen > MAX_ENTRIES or len(result) >= limit:
                    truncated = True
                    break
                name = '/'.join((*prefix, entry.name))
                try:
                    components = workspace_path(name)
                    if any(p.casefold() in PRIVATE_PARTS for p in components):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if files.allow(rules, name, browsing=True):
                            stack.append(components)
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    safe_path(name, rules)
                    data = fingerprint(fd, entry.name, MAX_BYTES - total)
                except (OSError, ValueError):
                    skipped += 1
                    continue
                total += data['size']
                result.append({'path': name, 'category': category(name), **data})
    counts = Counter((x['sha256'], x['size']) for x in result)
    for item in result:
        item['duplicate_in_scan'] = counts[item['sha256'], item['size']] > 1
    record = {'scan_id': uuid.uuid4().hex, 'project': project, 'created': time.time(),
              'files': sorted(result, key=lambda x: x['path']), 'bytes': total,
              'examined': seen, 'skipped': skipped, 'partial': truncated,
              'scope': path, 'note': 'Review candidates only. Duplicate detection covers this scan, not the whole disk.'}
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        operation(db, project, actor, 'scan_project_cleanup')
        put_setting(db, 'cleanup_scan:' + project, record)
    return record


def valid_record(record, field, value):
    if not isinstance(value, str) or not ID.fullmatch(value) or not record or record.get(field) != value or time.time() - record['created'] > TTL:
        raise ValueError('The cleanup review expired or changed. Scan and review again.')
    return record


def selection(paths, items):
    if not isinstance(paths, list) or not paths or len(paths) > MAX_FILES or any(not isinstance(p, str) for p in paths) or len(set(paths)) != len(paths):
        raise ValueError('Select distinct exact file paths from the scan')
    index = {x['path']: x for x in items}
    if any(p not in index for p in paths):
        raise ValueError('A selected file was not in the reviewed scan')
    return [index[p] for p in paths]


def plan(project, actor, scan_id, paths):
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        operation(db, project, actor, 'scan_project_cleanup')
        record = valid_record(setting(db, 'cleanup_scan:' + project, None), 'scan_id', scan_id)
        selected = selection(paths, record['files'])
        review = {'plan_id': uuid.uuid4().hex, 'scan_id': scan_id, 'project': project, 'created': time.time(),
                  'files': selected, 'bytes': sum(x['size'] for x in selected),
                  'effect': 'Remove selected files from workspace into private recoverable quarantine. No permanent deletion.'}
        put_setting(db, 'cleanup_plan:' + project, review)
    return review


@contextlib.contextmanager
def quarantine(project, batch=None, create=False):
    # Open each directory without following symlinks. Keep receipts outside source.
    with contextlib.ExitStack() as stack:
        fd = os.open(files.ROOT, files.DIR_FLAGS)
        stack.callback(os.close, fd)
        for part in ('cleanup-quarantine', project) + ((batch,) if batch else ()):
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    if part == batch:
                        raise
            fd = os.open(part, files.DIR_FLAGS, dir_fd=fd)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError('Cleanup quarantine must remain private and owned by the local user')
        yield fd


def receipt(fd, data=None):
    if data is None:
        with os.fdopen(os.open('receipt.json', files.FILE_FLAGS, dir_fd=fd), 'rb') as stream:
            return json.loads(stream.read(1024 * 1024))
    name = 'receipt-' + uuid.uuid4().hex
    try:
        with os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd), 'w') as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, 'receipt.json', src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name, dir_fd=fd)


def same(fd, name, item, *, restoring=False):
    """restoring: the Mac may have restarted since the file was removed, which gives its volume another device number."""
    current = fingerprint(fd, name)
    return all(current[key] == item[key] for key in ('sha256', 'size', 'modified_ns', 'inode', *(() if restoring else ('device',))))


def remove(project, actor, plan_id, approved=False, lease_id=None, fence=None):
    if approved is not True:
        raise ValueError('Approve the exact cleanup plan before removing files')
    from adm_cloud import workspace_lease
    from adm_regression import snapshot, blockers
    root, rules = files.verified_workspace(project)
    with files.workspace_lock(root, project), workspace_lease(project, lease_id, fence), database() as db:
        db.execute('BEGIN IMMEDIATE')
        operation(db, project, actor, 'delete_project_files')
        review = valid_record(setting(db, 'cleanup_plan:' + project, None), 'plan_id', plan_id)
        guard = snapshot(db, project)
        # Preflight every selected entry before changing any file.
        for item in review['files']:
            path = item['path']
            parts = safe_path(path, rules)
            if blockers(guard, path):
                raise ValueError('Regression Guard: protected feature; review locally')
            with files.open_directory(root, parts[:-1]) as parent:
                if not same(parent, parts[-1], item):
                    raise ValueError('A file changed after review; scan again')
        batch = uuid.uuid4().hex
        records = [{**item, 'slot': str(i), 'status': 'planned'} for i, item in enumerate(review['files'])]
        data = {'batch_id': batch, 'project': project, 'plan_id': plan_id, 'created': time.time(), 'files': records}
        with quarantine(project, batch, create=True) as dest:
            receipt(dest, data)
            for item in records:
                try:
                    parts = safe_path(item['path'], rules)
                    with files.open_directory(root, parts[:-1]) as parent:
                        if not same(parent, parts[-1], item):
                            raise ValueError('File changed during execution')
                        os.rename(parts[-1], item['slot'], src_dir_fd=parent, dst_dir_fd=dest)
                        # A race is recoverable, not silent: keep the bytes and report.
                        item['status'] = 'removed' if same(dest, item['slot'], item) else 'review-quarantine'
                        os.fsync(parent)
                except (OSError, ValueError):
                    item['status'] = 'review-quarantine' if slot_exists(dest, item['slot']) else 'not-removed'
                receipt(dest, data)
                if item['status'] != 'removed':
                    break
        # Consume the reviewed plan. Interrupted batches have an on-disk receipt.
        put_setting(db, 'cleanup_plan:' + project, None)
        return data


def slot_exists(fd, name):
    try:
        os.stat(name, dir_fd=fd, follow_symlinks=False)
        return True
    except FileNotFoundError:
        return False


def history(project, actor, limit=30):
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError('Choose 1 to 100 cleanup history entries')
    with database() as db:
        operation(db, project, actor, 'scan_project_cleanup')
    output = []
    try:
        with quarantine(project) as parent, os.scandir(parent) as batches:
            for count, batch in enumerate(batches):
                if count >= MAX_ENTRIES:
                    raise ValueError("Cleanup history exceeds the bounded listing limit; review locally")
                if ID.fullmatch(batch.name) and batch.is_dir(follow_symlinks=False):
                    try:
                        with quarantine(project, batch.name) as fd:
                            data = receipt(fd)
                            if data['project'] != project or data['batch_id'] != batch.name:
                                continue
                            for item in data['files']:
                                item['in_quarantine'] = slot_exists(fd, item['slot'])
                            output.append(data)
                    except (OSError, ValueError, KeyError):
                        continue
    except FileNotFoundError:
        pass
    return sorted(output, key=lambda x: x['created'], reverse=True)[:limit]


def restore(project, actor, batch_id, paths, approved=False, lease_id=None, fence=None):
    if approved is not True or not isinstance(batch_id, str) or not ID.fullmatch(batch_id):
        raise ValueError('Approve an exact cleanup batch and selection to restore')
    from adm_cloud import workspace_lease
    from adm_regression import snapshot, blockers
    root, rules = files.verified_workspace(project)
    with files.workspace_lock(root, project), workspace_lease(project, lease_id, fence), database() as db:
        db.execute('BEGIN IMMEDIATE')
        operation(db, project, actor, 'restore_project_files')
        guard = snapshot(db, project)
        with quarantine(project, batch_id) as src:
            data = receipt(src)
            if data['project'] != project or data['batch_id'] != batch_id:
                raise ValueError('Cleanup batch is not in this project')
            chosen = selection(paths, data['files'])
            for item in chosen:
                parts = safe_path(item['path'], rules)
                if blockers(guard, item['path']):
                    raise ValueError('Regression Guard: protected feature; review locally')
                if not same(src, item['slot'], item, restoring=True):
                    raise ValueError('Quarantined bytes changed; review locally')
                with files.open_directory(root, parts[:-1]) as parent:
                    if slot_exists(parent, parts[-1]):
                        raise ValueError('Restore would overwrite an existing file')
            for item in chosen:
                parts = safe_path(item['path'], rules)
                with files.open_directory(root, parts[:-1]) as parent:
                    # Exclusive link, never overwrite; unlink quarantine only after link succeeds.
                    os.link(item['slot'], parts[-1], src_dir_fd=src, dst_dir_fd=parent, follow_symlinks=False)
                    os.fsync(parent)
                    os.unlink(item['slot'], dir_fd=src)
                    item['status'] = 'restored'
                receipt(src, data)
            return data
