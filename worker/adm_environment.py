"""Environment profiles, local dotenv import and Keychain-backed process inputs."""
import os
import pathlib
import re
import shlex
import stat
import tempfile
import time

import adm_files as files
import adm_keys as keys
from adm_store import ROOT, contained, database, project_row, put_setting, setting

TEMPLATES = (".env.example", ".env.sample", ".env.template", ".env.defaults", ".env.local.example", ".env.required")
ENV_LINE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)")
MAX_BYTES = 262144


def parse(text, template=False):
    if not isinstance(text, str) or len(text.encode()) > MAX_BYTES:
        raise ValueError("Choose a UTF-8 environment file under 256 KiB")
    values, duplicates = {}, set()
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = ENV_LINE.fullmatch(line)
        if not match:
            if template:
                continue
            raise ValueError(f"Review the dotenv syntax on line {number}")
        name, raw = match.groups()
        try:
            keys.variable(name)
            if template:
                value = ""
            elif raw.startswith(('"', "'")):
                tokens = shlex.split(raw, comments=True, posix=True)
                if len(tokens) != 1:
                    raise ValueError()
                value = tokens[0]
            else:
                value = re.split(r"(?<!\S)#", raw, maxsplit=1)[0].strip()
            if not template and ("\0" in value or ("$" in value and not raw.startswith("'")) or "`" in value):
                raise ValueError()
        except ValueError:
            if template:
                continue
            raise ValueError(f"Review the literal value or variable name on line {number}") from None
        if name in values:
            duplicates.add(name)
        values[name] = value
    return values, duplicates


def templates(project, root=None):
    if root is None:
        if not files.status(project["id"])["ready"]:
            return {}, set(), set()
        root = files.directory(project["id"])
    app = contained(root, project["directory"])
    names, duplicates, required_names = {}, set(), set()
    for base in dict.fromkeys((root, app)):
        for filename in TEMPLATES:
            path = base / filename
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        continue
                    raw = stream.read(MAX_BYTES + 1).decode()
                    values, repeated = parse(raw, template=True)
            except (OSError, UnicodeError, ValueError):
                continue
            duplicates.update(repeated)
            if filename == ".env.required":
                required_names.update(values)
            else:
                for line in raw.splitlines():
                    match = ENV_LINE.fullmatch(line)
                    if match and match[1] in values and re.search(r"\s#\s*required\s*$", match[2], re.I):
                        required_names.add(match[1])
            for name in values:
                names.setdefault(name, []).append(filename)
    return names, duplicates, required_names


def required(project, root):
    return set(project.get("required_env", ())) | templates(project, root)[2]


def inspect(project, base, existing, environment=None):
    detected, duplicates, required_templates = templates(project)
    with database() as db:
        env = environment or keys.active_environment(db, project["id"])
        entries = {row["name"]: row for row in keys.assigned(db, project["id"], env)}
        previous = setting(db, "environment_snapshot:" + project["id"])
        validated = setting(db, "environment_validation:" + project["id"] + ":" + env)
    required_names = set(project.get("required_env", ())) | required_templates
    rows = existing["inputs"]
    for name in sorted(required_names | set(detected) | set(entries) | project["env"].keys()):
        info = rows.setdefault(name, {"required": name in required_names, "available": False, "source": "missing"})
        info["required"] = name in required_names
        info["templates"] = detected.get(name, [])
        info["duplicate"] = name in duplicates or (name in entries and name in project["env"])
        if name in entries:
            entry = entries[name]
            expired = bool(entry["expires"] and entry["expires"] <= time.time())
            info.update(source="key_manager", credential=entry["id"], available=not expired and entry["validation"] != "invalid_or_unavailable",
                        validation="expired" if expired else entry["validation"])
        elif base.get(name, "").strip():
            info.update(source="project_environment", available=True)
        elif info["source"] == "credential_registered":
            info.update(source="missing", available=False)
    return {**existing, "environment": env, "missing": sorted(name for name in required_names if not rows[name]["available"]),
            "last_validation": validated, "has_snapshot": bool(previous)}


def snapshot(db, project):
    return {"environment": keys.active_environment(db, project),
            "assignments": [dict(row) for row in db.execute("SELECT * FROM key_assignments WHERE project=?", (project,))]}


def configure(project, operation, data):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        state_key = "environment_profile:" + project
        backup_key = "environment_snapshot:" + project
        if operation == "select":
            put_setting(db, state_key, keys.environment_name(data["environment"]))
        elif operation == "backup":
            put_setting(db, backup_key, snapshot(db, project))
        elif operation == "restore":
            old = setting(db, backup_key)
            if not old:
                raise ValueError("No environment configuration backup is available")
            before = snapshot(db, project)
            rows = [(keys.get_entry(db, row["credential"]), row) for row in old["assignments"]]
            db.execute("DELETE FROM key_assignments WHERE project=?", (project,))
            for entry, row in rows:
                keys.assignment(db, entry, project, row["env_name"], row["environment"], bool(row["terminal"]))
            put_setting(db, state_key, old["environment"])
            put_setting(db, backup_key, before)
        else:
            raise ValueError("Unknown environment configuration operation")
        return snapshot(db, project)


def import_dotenv(project, text, filename, environment):
    if filename not in (".env", ".env.local"):
        raise ValueError("Select a .env or .env.local file")
    environment = keys.environment_name(environment)
    values, duplicates = parse(text)
    if duplicates:
        raise ValueError("Resolve repeated dotenv variables: " + ", ".join(sorted(duplicates)))
    values = {name: value for name, value in values.items() if value}
    if not values or len(values) > 150:
        raise ValueError("Import between 1 and 150 nonempty variable values")
    def change(db, staged):
        project_row(db, project)
        put_setting(db, "environment_snapshot:" + project, snapshot(db, project))
        for name, value in values.items():
            row = keys.create(db, (name, "Dotenv", "environment_variable", name, environment, "", None), value, staged, "imported")
            keys.assignment(db, row, project, name, environment)
        return {"imported": sorted(values), "environment": environment}
    return keys.transaction(change)


def validate(project, existing):
    env = existing["environment"]
    with database() as db:
        rows = keys.assigned(db, project["id"], env)
        result = {"at": time.time(), "invalid": [], "missing": list(existing["missing"]), "duplicate": [
            name for name, info in existing["inputs"].items() if info.get("duplicate")]}
        for row in rows:
            try:
                keys.working_value(row)
                state = "valid"
                if row["name"] in result["missing"]:
                    result["missing"].remove(row["name"])
            except (OSError, ValueError):
                state = "invalid_or_unavailable"
                result["invalid"].append(row["name"])
            db.execute("UPDATE key_entries SET validation=?,validated=? WHERE id=? AND slot=?",
                       (state, result["at"], row["id"], row["slot"]))
            keys.event(db, row["id"], "validated", project["id"])
        result["ok"] = not (result["invalid"] or result["missing"] or result["duplicate"] or existing["dotenv_problem"])
        put_setting(db, "environment_validation:" + project["id"] + ":" + env, result)
    return result


def private_file(job, row, value):
    root = ROOT / "private-process-inputs" / str(job)
    if root.resolve() != root:
        raise ValueError("Private process input directory changed")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    suffix = keys.FILE_KINDS[row["kind"]]
    fd, path = tempfile.mkstemp(prefix="credential-", suffix=suffix, dir=root)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(value)
    return pathlib.Path(path)


def export_local(project, environment):
    """Owner-only export outside Git worktrees. Each export is private and independent."""
    environment = keys.environment_name(environment)
    root = ROOT / "environment-files" / project
    if root.resolve() != root:
        raise ValueError("Environment export location changed")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with database() as db:
        current = project_row(db, project)
        rows = keys.for_scripts(db, keys.assigned(db, project, environment))
    values = {**current["env"], **{row["name"]: keys.working_value(row) for row in rows
              if row["kind"] not in keys.FILE_KINDS and row["name"] not in keys.TERMINAL_RESERVED}}
    if any("\n" in value or "\r" in value or "'" in value for value in values.values()):
        raise ValueError("Use direct injection for multiline or quoted values")
    fd, temporary = tempfile.mkstemp(prefix=".env-", dir=root)
    path = root / (".env." + environment + ".local")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            for name, value in sorted(values.items()):
                stream.write(f"{keys.variable(name)}='{value}'\n")
        os.replace(temporary, path)
    finally:
        pathlib.Path(temporary).unlink(missing_ok=True)
    return str(path)
