"""Locally enrolled external folders. MCP never grants itself a host path.

File operations are descriptor-relative, scoped, bounded and locally approved.
Removal quarantines files on the same volume; no permanent purge is exposed.
"""
import contextlib
import hashlib
import os
import pathlib
import stat
import time
import uuid
from collections import Counter

import adm_cleanup as cleanup
import adm_files as files
import adm_permissions as permissions
from adm_store import database, project_row, put_setting, setting, workspace_path

OPS = ('scan_host_files', 'read_host_file', 'manage_host_files')
# Never enroll or descend into these areas, even with Home / All selected.
BLOCKED = cleanup.PRIVATE_PARTS | {'library', 'applications', 'system', 'private', 'etc',
    'bin', 'sbin', 'usr', 'var', 'keychains', 'mail', 'messages', 'passwords', 'credentials',
    'appdatemanager', 'com.underchargers.appdatemanager', 'supabase', 'database', 'databases'}
BLOCKED_SUFFIX = {'.db', '.sqlite', '.sqlite3', '.db-wal', '.db-shm', '.key', '.pem', '.p12',
    '.pfx', '.jks', '.keystore', '.mobileprovision', '.cer', '.cert', '.sql', '.env', '.kdbx'}
QUARANTINE = '.adm-file-quarantine'
TTL = 900


def key(project):
    return 'host_file_roots:' + project


def plan_key(project, root_id):
    return 'host_file_plan:' + project + ':' + root_id


def roots(db, project):
    project_row(db, project)
    return {ident: relocated(row) for ident, row in setting(db, key(project), {}).items()}


def born(info):
    return getattr(info, 'st_birthtime', None)


def relocated(row):
    """macOS renumbers devices on restart. Creation time and inode still identify the enrolled folder.
    Rows from before 0.5.22 hold no creation time and must still match exactly."""
    if row.get('born') is not None:
        with contextlib.suppress(OSError):
            info = os.lstat(row['path'])
            if (born(info), info.st_ino) == (row['born'], row['ino']):
                return {**row, 'dev': info.st_dev}
    return row


def components(path):
    parts = workspace_path(path)
    if any(p.casefold() in BLOCKED for p in parts):
        raise ValueError('Protected host directory')
    name = parts[-1].casefold()
    if name in cleanup.PROTECTED or any(name.endswith(s) for s in BLOCKED_SUFFIX):
        raise ValueError('Protected host file')
    return parts


@contextlib.contextmanager
def root_fd(path):
    # Do not follow symlinks at any level, including the enrolled root itself.
    path = pathlib.Path(path)
    if not path.is_absolute():
        raise ValueError('Choose an absolute folder locally')
    with contextlib.ExitStack() as stack:
        fd = os.open(path.anchor, files.DIR_FLAGS)
        stack.callback(os.close, fd)
        for part in path.parts[1:]:
            fd = os.open(part, files.DIR_FLAGS, dir_fd=fd)
            stack.callback(os.close, fd)
        yield fd


def local_path(value):
    if not isinstance(value, str) or len(value) > 4096 or '\0' in value:
        raise ValueError('Choose an existing local folder')
    path = pathlib.Path(os.path.expanduser(value))
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Choose an absolute folder')
    home = pathlib.Path.home()
    # User home and mounted external volumes only; not /, /Users or system paths.
    if path == home or home in path.parents:
        relative = path.relative_to(home)
    elif pathlib.Path('/Volumes') in path.parents and len(path.parts) >= 3:
        relative = path.relative_to('/Volumes')
    else:
        raise ValueError('Choose a folder under your Home or a mounted external volume')
    if relative.parts:
        components(relative.as_posix())
    return path


def enroll(project, path, mode, confirmed):
    """Local desktop action only. Never exposed as an MCP tool."""
    if confirmed is not True or mode not in ('scan', 'read', 'all'):
        raise ValueError('Review and confirm the local folder access')
    path = local_path(path)
    with root_fd(path) as fd, database() as db:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError('Choose a directory')
        db.execute('BEGIN IMMEDIATE')
        saved = roots(db, project)
        if any(r['path'] == str(path) for r in saved.values()):
            raise ValueError('Folder already enrolled; revoke it before changing access')
        if len(saved) >= 20:
            raise ValueError('Folder enrollment limit reached')
        ident = uuid.uuid4().hex
        row = {'id': ident, 'path': str(path), 'label': path.name or 'Home', 'mode': mode,
               'dev': info.st_dev, 'ino': info.st_ino, 'born': born(info), 'created': time.time()}
        put_setting(db, key(project), {**saved, ident: row})
    return row


def revoke(project, root_id, confirmed):
    if confirmed is not True:
        raise ValueError('Confirm revoking this folder')
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        saved = roots(db, project)
        if root_id not in saved:
            raise ValueError('Folder not enrolled')
        put_setting(db, key(project), {k: v for k, v in saved.items() if k != root_id})
        put_setting(db, plan_key(project, root_id), None)
        put_setting(db, 'host_file_scan:' + project + ':' + root_id, None)
    return {'revoked': root_id}


def access(db, project, actor, root_id, op):
    if op not in permissions.mcp_grants(db, project, actor):
        raise ValueError('Grant this file operation to the project locally')
    row = roots(db, project).get(root_id)
    if not row or (op == OPS[1] and row['mode'] == 'scan') or (op == OPS[2] and row['mode'] != 'all'):
        raise ValueError('Folder or operation is not locally authorized')
    return row


def list_roots(project, actor):
    with database() as db:
        if OPS[0] not in permissions.mcp_grants(db, project, actor):
            raise ValueError('Grant file scanning locally')
        return [{k: r[k] for k in ('id', 'label', 'mode')} for r in roots(db, project).values()]


@contextlib.contextmanager
def directory(row, parts=()):
    with root_fd(row['path']) as root, contextlib.ExitStack() as stack:
        info = os.fstat(root)
        if (info.st_dev, info.st_ino) != (row['dev'], row['ino']):
            raise ValueError('Enrolled folder changed; revoke and enroll it again locally')
        fd = root
        for part in parts:
            fd = os.open(part, files.DIR_FLAGS, dir_fd=fd)
            stack.callback(os.close, fd)
            if os.fstat(fd).st_dev != row['dev']:
                raise ValueError('Nested mount requires separate enrollment')
        yield fd


def checked_file(row, parent, name):
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if info.st_dev != row['dev'] or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Only regular unlinked files on the enrolled volume are supported')
    return info


def browse(project, actor, root_id, path='', after='', limit=100):
    if type(limit) is not int or not 1 <= limit <= 200:
        raise ValueError('Choose 1 to 200 entries per page')
    if after and (not isinstance(after, str) or '/' in after or len(after) > 255):
        raise ValueError('Use the returned continuation cursor')
    parts = components(path) if path else ()
    with database() as db:
        row = access(db, project, actor, root_id, OPS[0])
    entries = []
    with directory(row, parts) as fd, os.scandir(fd) as listing:
        for count, entry in enumerate(listing, 1):
            if count > cleanup.MAX_ENTRIES:
                raise ValueError('Directory too large for bounded listing; select a narrower folder locally')
            if entry.name <= after:
                continue
            rel = '/'.join((*parts, entry.name))
            try:
                components(rel)
                info = os.stat(entry.name, dir_fd=fd, follow_symlinks=False)  # entry.stat() has no volume on Windows.
                if info.st_dev != row['dev']:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    kind = 'directory'
                elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    kind = 'file'
                else:
                    continue
                entries.append({'name': entry.name, 'path': rel, 'type': kind,
                                'size': info.st_size, 'modified_ns': info.st_mtime_ns})
            except (OSError, ValueError):
                continue
    with database() as db:
        if access(db, project, actor, root_id, OPS[0]) != row:
            raise ValueError('Folder authorization changed')
    page = sorted(entries, key=lambda e: e['name'])[:limit]
    return {'entries': page, 'next_cursor': page[-1]['name'] if len(entries) > limit else None}


def scan(project, actor, root_id, path='', limit=100):
    if type(limit) is not int or not 1 <= limit <= cleanup.MAX_FILES:
        raise ValueError('Choose 1 to 200 files per scan')
    parts = components(path) if path else ()
    with database() as db:
        row = access(db, project, actor, root_id, OPS[0])
    result, skipped, seen, total = [], 0, 0, 0
    todo, partial = [parts], False
    while todo and not partial:
        prefix = todo.pop()
        try:
            with directory(row, prefix) as fd, os.scandir(fd) as listing:
                for entry in listing:
                    seen += 1
                    if seen > cleanup.MAX_ENTRIES or len(result) >= limit:
                        partial = True
                        break
                    rel = '/'.join((*prefix, entry.name))
                    try:
                        child = components(rel)
                        if entry.is_dir(follow_symlinks=False):
                            if os.stat(entry.name, dir_fd=fd, follow_symlinks=False).st_dev == row['dev']:  # entry.stat() has no volume on Windows.
                                todo.append(child)
                            continue
                        checked_file(row, fd, entry.name)
                        item = cleanup.fingerprint(fd, entry.name, cleanup.MAX_BYTES - total)
                        if item['device'] != row['dev']:
                            raise ValueError('Unexpected volume')
                    except (OSError, ValueError):
                        skipped += 1
                        continue
                    total += item['size']
                    result.append({'path': rel, 'category': cleanup.category(rel), **item})
        except (OSError, ValueError):
            if prefix == parts:
                raise
            skipped += 1
    counts = Counter((i['sha256'], i['size']) for i in result)
    for item in result:
        item['duplicate_in_scan'] = counts[item['sha256'], item['size']] > 1
    data = {'scan_id': uuid.uuid4().hex, 'root_id': root_id, 'created': time.time(),
            'files': sorted(result, key=lambda i: i['path']), 'partial': partial,
            'examined': seen, 'skipped': skipped, 'bytes': total, 'scope': path}
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        if access(db, project, actor, root_id, OPS[0]) != row:
            raise ValueError('Folder authorization changed')
        put_setting(db, 'host_file_scan:' + project + ':' + root_id, data)
    return data


def read(project, actor, root_id, path):
    parts = components(path)
    with database() as db:
        row = access(db, project, actor, root_id, OPS[1])
    with directory(row, parts[:-1]) as parent:
        checked_file(row, parent, parts[-1])
        data, info = files.file_bytes(parent, parts[-1])
        if info.st_dev != row['dev']:
            raise ValueError('Unexpected volume')
        result = {'path': path, 'content': files.readable(data), 'sha256': hashlib.sha256(data).hexdigest()}
    with database() as db:
        if access(db, project, actor, root_id, OPS[1]) != row:
            raise ValueError('Folder authorization changed')
    return result


def validate_receipt(data, project, root_id, batch_id):
    if (not isinstance(data, dict) or data.get('project') != project or data.get('root_id') != root_id
            or data.get('batch_id') != batch_id or not isinstance(data.get('files'), list)
            or len(data['files']) > cleanup.MAX_FILES):
        raise ValueError('Batch not in this scope')
    for i, item in enumerate(data['files']):
        if item.get('slot') != str(i):
            raise ValueError('Invalid quarantine receipt')
        components(item['path'])
    return data


def current_plan(db, project, root_id, plan_id):
    data = setting(db, plan_key(project, root_id), None)
    if not data or data['plan_id'] != plan_id or time.time() - data['created'] > TTL:
        raise ValueError('Plan expired or changed; review again')
    return data


def new_plan(project, actor, root_id, operation, scan_id=None, paths=None, destination=None, content=None, batch_id=None):
    """Only plans; actual mutation requires exact local desktop approval."""
    if operation not in ('remove', 'move', 'write', 'restore'):
        raise ValueError('Unknown file operation')
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        row = access(db, project, actor, root_id, OPS[2])
        data = {'plan_id': uuid.uuid4().hex, 'root_id': root_id, 'created': time.time(),
                'operation': operation, 'approved': False, 'files': []}
        if operation in ('remove', 'move'):
            record = cleanup.valid_record(setting(db, 'host_file_scan:' + project + ':' + root_id, None), 'scan_id', scan_id)
            data['files'] = cleanup.selection(paths, record['files'])
            if operation == 'move':
                if len(data['files']) != 1:
                    raise ValueError('Move one reviewed file at a time')
                components(destination)
                data['destination'] = destination
        elif operation == 'write':
            # New UTF-8 file only. Existing files cannot be overwritten via this tool.
            components(destination)
            if not isinstance(content, str):
                raise ValueError('Supply UTF-8 text')
            raw = content.encode('utf-8')
            files.readable(raw)
            data.update(destination=destination, content_sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
        else:
            if not isinstance(batch_id, str) or not cleanup.ID.fullmatch(batch_id):
                raise ValueError('Select an exact cleanup batch')
            with quarantine(row, batch_id) as fd:
                receipt = validate_receipt(cleanup.receipt(fd), project, root_id, batch_id)
                data['files'] = cleanup.selection(paths, receipt['files'])
                data['batch_id'] = batch_id
        for item in data['files']:
            components(item['path'])
        put_setting(db, plan_key(project, root_id), data)
    return data


def local_status(project):
    with database() as db:
        saved = roots(db, project)
        plans = [p for root_id in saved if (p := setting(db, plan_key(project, root_id), None)) and time.time() - p['created'] <= TTL]
        return {'roots': list(saved.values()), 'plans': plans}


def approve(project, root_id, plan_id, confirmed):
    """Local desktop action only; approval cannot be supplied by MCP."""
    if confirmed is not True:
        raise ValueError('Review the exact file selection locally')
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        if roots(db, project).get(root_id, {}).get('mode') != 'all':
            raise ValueError('Folder management not locally enabled')
        data = current_plan(db, project, root_id, plan_id)
        data = {**data, 'approved': True}
        put_setting(db, plan_key(project, root_id), data)
        return data


@contextlib.contextmanager
def quarantine(row, batch=None, create=False):
    with directory(row) as root, contextlib.ExitStack() as stack:
        fd = root
        for part in (QUARANTINE, row['id']) + ((batch,) if batch else ()):
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    if part == batch:
                        raise
            fd = os.open(part, files.DIR_FLAGS, dir_fd=fd)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_dev != row['dev']:
                raise ValueError('Quarantine must be private, local and on the same volume')
        yield fd


def history(project, actor, root_id):
    with database() as db:
        row = access(db, project, actor, root_id, OPS[0])
    output = []
    try:
        with quarantine(row) as fd, os.scandir(fd) as entries:
            for n, entry in enumerate(entries):
                if n >= cleanup.MAX_ENTRIES:
                    raise ValueError('History exceeds bounded listing; review locally')
                if not cleanup.ID.fullmatch(entry.name) or not entry.is_dir(follow_symlinks=False):
                    continue
                try:
                    with quarantine(row, entry.name) as batch:
                        data = validate_receipt(cleanup.receipt(batch), project, root_id, entry.name)
                        for item in data['files']:
                            item['in_quarantine'] = cleanup.slot_exists(batch, item['slot'])
                        output.append(data)
                except (OSError, ValueError, KeyError):
                    continue
    except FileNotFoundError:
        pass
    return sorted(output, key=lambda i: i['created'], reverse=True)[:100]


def verify(row, item):
    parts = components(item['path'])
    with directory(row, parts[:-1]) as parent:
        checked_file(row, parent, parts[-1])
        if not cleanup.same(parent, parts[-1], item):
            raise ValueError('File changed after review; scan again')


def execute(project, actor, root_id, plan_id, content=None):
    # DB write lock serializes ADM operations and grant revocation. All paths rechecked.
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        row = access(db, project, actor, root_id, OPS[2])
        plan = current_plan(db, project, root_id, plan_id)
        if plan['approved'] is not True:
            raise ValueError('Approve this exact plan in local ADM before executing')
        # Consume the approval before touching files; interruption is not a retry authorization.
        put_setting(db, plan_key(project, root_id), None)
        db.commit()
    # Recheck grants with a lock spanning mutation; revocation in between blocks execution.
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        if access(db, project, actor, root_id, OPS[2]) != row:
            raise ValueError('Folder authorization changed')
        op = plan['operation']
        if op in ('remove', 'move'):
            for item in plan['files']:
                verify(row, item)
        if op in ('move', 'write'):
            dest = components(plan['destination'])
            with directory(row, dest[:-1]) as parent:
                if cleanup.slot_exists(parent, dest[-1]):
                    raise ValueError('Destination already exists; no overwrite allowed')
                if op == 'write':
                    if not isinstance(content, str):
                        raise ValueError('Supply the reviewed text')
                    raw = content.encode('utf-8')
                    files.readable(raw)
                    if hashlib.sha256(raw).hexdigest() != plan['content_sha256']:
                        raise ValueError('Content changed after review')
                    tmp = '.adm-file-write-' + uuid.uuid4().hex
                    try:
                        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent), 'wb') as out:
                            out.write(raw)
                            out.flush()
                            os.fsync(out.fileno())
                        os.link(tmp, dest[-1], src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
                    finally:
                        with contextlib.suppress(FileNotFoundError):
                            os.unlink(tmp, dir_fd=parent)
                else:
                    item = {**plan['files'][0], 'slot': '0', 'status': 'planned'}
                    parts = components(item['path'])
                    batch = uuid.uuid4().hex
                    data = {'batch_id': batch, 'project': project, 'root_id': root_id,
                            'created': time.time(), 'move_destination': plan['destination'], 'files': [item]}
                    with quarantine(row, batch, create=True) as q:
                        cleanup.receipt(q, data)
                        try:
                            with directory(row, parts[:-1]) as src:
                                if not cleanup.same(src, parts[-1], item):
                                    raise ValueError('File changed after review')
                                os.rename(parts[-1], item['slot'], src_dir_fd=src, dst_dir_fd=q)
                                os.fsync(src)
                            if not cleanup.same(q, item['slot'], item):
                                raise ValueError('File changed during move')
                            os.link(item['slot'], dest[-1], src_dir_fd=q, dst_dir_fd=parent, follow_symlinks=False)
                            os.fsync(parent)
                            os.unlink(item['slot'], dir_fd=q)
                            item['status'] = 'moved'
                        except (OSError, ValueError):
                            item['status'] = 'review-quarantine' if cleanup.slot_exists(q, item['slot']) else 'not-moved'
                        cleanup.receipt(q, data)
                        return data
                os.fsync(parent)
            return {'operation': op, 'status': 'completed', 'destination': plan['destination']}
        if op == 'remove':
            batch = uuid.uuid4().hex
            data = {'batch_id': batch, 'project': project, 'root_id': root_id, 'created': time.time(),
                    'files': [{**item, 'slot': str(i), 'status': 'planned'} for i, item in enumerate(plan['files'])]}
            with quarantine(row, batch, create=True) as dest:
                cleanup.receipt(dest, data)
                for item in data['files']:
                    try:
                        parts = components(item['path'])
                        with directory(row, parts[:-1]) as src:
                            if not cleanup.same(src, parts[-1], item):
                                raise ValueError('File changed during removal')
                            os.rename(parts[-1], item['slot'], src_dir_fd=src, dst_dir_fd=dest)
                            item['status'] = 'removed' if cleanup.same(dest, item['slot'], item) else 'review-quarantine'
                            os.fsync(src)
                    except (OSError, ValueError):
                        item['status'] = 'review-quarantine' if cleanup.slot_exists(dest, item['slot']) else 'not-removed'
                    cleanup.receipt(dest, data)
                    if item['status'] != 'removed':
                        break
            return data
        with quarantine(row, plan['batch_id']) as src:
            data = validate_receipt(cleanup.receipt(src), project, root_id, plan['batch_id'])
            selected = cleanup.selection([item['path'] for item in plan['files']], data['files'])
            for item in selected:
                parts = components(item['path'])
                if not cleanup.same(src, item['slot'], item, restoring=True):
                    raise ValueError('Quarantined bytes changed')
                with directory(row, parts[:-1]) as parent:
                    if cleanup.slot_exists(parent, parts[-1]):
                        raise ValueError('Restore would overwrite an existing file')
            for item in selected:
                parts = components(item['path'])
                with directory(row, parts[:-1]) as parent:
                    os.link(item['slot'], parts[-1], src_dir_fd=src, dst_dir_fd=parent, follow_symlinks=False)
                    os.fsync(parent)
                    os.unlink(item['slot'], dir_fd=src)
                    item['status'] = 'restored'
                cleanup.receipt(src, data)
            return data
