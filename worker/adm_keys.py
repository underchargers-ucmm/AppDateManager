"""Project-scoped credential metadata and versioned macOS Keychain storage."""
import contextlib
import json
import math
import pathlib
import re
import secrets
import time
import uuid

import adm_keychain as keychain
from adm_store import ENV, RUNTIME_PREFIXES, database, project_row, setting

NAMESPACE = "key-manager"
ACCOUNTS = {"github": "github_accounts", "supabase": "supabase_accounts"}  # Settings of adm_accounts.
KINDS = ("api_key", "publishable_key", "access_token", "oauth_client_id", "oauth_client_secret",
         "environment_variable", "signing_password", "keystore_reference", "firebase_config",
         "certificate", "ssh_key_reference", "service_account", "custom")
FILE_KINDS = {"firebase_config": ".json", "certificate": ".pem", "service_account": ".json"}
REFERENCE_KINDS = {"keystore_reference", "ssh_key_reference"}
TERMINAL_RESERVED = keychain.MANAGED | REFERENCE_KINDS | FILE_KINDS.keys()


def environment_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}", value) or value == "legacy":
        raise ValueError("Use development, staging, production or a custom environment slug")
    return value


def variable(value):
    if (not isinstance(value, str) or len(value) > 120 or not ENV.fullmatch(value)
            or (value.upper().startswith(RUNTIME_PREFIXES) and value not in keychain.MANAGED)
            or value.upper() in {"HOME", "ENV", "IFS", "SHELL", "TERM", "TMPDIR", "CDPATH", "ZDOTDIR",
                                 "KRB5_CONFIG", "BUNDLE_GEMFILE", "RUBYOPT", "PERL5OPT", "BROWSER"}):
        raise ValueError("Choose an environment variable that does not override process or toolchain controls")
    return value


def metadata(data):
    def field(name, maximum, required=True):
        value = data.get(name, "")
        if not isinstance(value, str):
            raise ValueError("Review credential metadata")
        value = value.strip()
        if len(value) > maximum or (required and not value) or any(ord(c) < 32 for c in value):
            raise ValueError("Review credential metadata")
        return value
    kind = data.get("kind")
    if kind not in KINDS:
        raise ValueError("Select a supported credential type")
    expiry = data.get("expires")
    if expiry is not None and (type(expiry) not in (float, int) or not math.isfinite(expiry) or expiry <= 0):
        raise ValueError("Choose a valid expiration date")
    return (field("label", 120), field("provider", 120), kind, variable(data.get("env_name")),
            environment_name(data.get("environment")), field("description", 1000, False), expiry)


def get_entry(db, ident):
    row = db.execute("SELECT * FROM key_entries WHERE id=?", (ident,)).fetchone()
    if row is None:
        raise ValueError("Credential not found")
    return dict(row)


def secret(row):
    return keychain.get(row["legacy_project"] or NAMESPACE, row["slot"])


def shape(kind, value):
    if not isinstance(value, str) or not value.strip() or "\0" in value or len(value.encode()) > 262144:
        raise ValueError("Enter a nonempty value of at most 256 KiB")
    if kind in REFERENCE_KINDS:
        path = pathlib.Path(value)
        if not path.is_absolute() or not path.is_file():
            raise ValueError("Select an existing absolute file reference")
    elif kind in {"firebase_config", "service_account"}:
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            raise ValueError("Supply a valid JSON configuration file") from None
        if not isinstance(parsed, dict) or not parsed:
            raise ValueError("Supply a JSON configuration object")
        if kind == "service_account" and not all(parsed.get(field) for field in ("client_email", "private_key")):
            raise ValueError("Service account configuration is missing its email or private key")
    elif kind == "certificate" and not re.search(r"-----BEGIN CERTIFICATE-----[\s\S]+-----END CERTIFICATE-----", value):
        raise ValueError("Supply a PEM certificate")
    return value


def event(db, ident, operation, project=None, related=None):
    db.execute("INSERT INTO key_history(credential,project,operation,related,created) VALUES(?,?,?,?,?)",
               (ident, project, operation, related, time.time()))


def assignment(db, row, project, name, env, terminal=False):
    project_row(db, project)
    name = variable(name)
    if env != "legacy":
        environment_name(env)
    if terminal and (env != "development" or name in TERMINAL_RESERVED or row["kind"] in TERMINAL_RESERVED):
        raise ValueError("Protected terminal injection is for explicitly selected development values")
    duplicate = db.execute("""SELECT 1 FROM key_assignments WHERE project=? AND env_name=? AND
                             (environment=? OR environment='legacy' OR ?='legacy')""", (project, name, env, env)).fetchone()
    legacy = db.execute("""SELECT 1 FROM credentials c WHERE c.project=? AND c.name=? AND NOT EXISTS (
                         SELECT 1 FROM key_entries e WHERE e.legacy_project=c.project AND e.legacy_name=c.name)""",
                        (project, name)).fetchone()
    if duplicate or legacy:
        raise ValueError("An assignment already uses " + name + " in that project environment")
    db.execute("INSERT INTO key_assignments VALUES(?,?,?,?,?)", (row["id"], project, name, env, int(terminal)))
    event(db, row["id"], "assigned", project)


def create(db, fields, value, staged, operation="added"):
    ident, slot = uuid.uuid4().hex, uuid.uuid4().hex
    now = time.time()
    shape(fields[2], value)
    keychain.change(NAMESPACE, slot, value)
    staged.append(slot)
    db.execute("""INSERT INTO key_entries(id,slot,label,provider,kind,env_name,environment,description,expires,created,updated)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (ident, slot, *fields, now, now))
    event(db, ident, operation)
    return get_entry(db, ident)


def retire(db, row):
    if row["legacy_project"]:
        db.execute("DELETE FROM credentials WHERE project=? AND name=?", (row["legacy_project"], row["legacy_name"]))
    db.execute("INSERT OR IGNORE INTO key_cleanup VALUES(?,?)", (row["legacy_project"] or NAMESPACE, row["slot"]))


def cleanup():
    # The reference change is already committed. A locked Keychain can retry this queue.
    with database() as db:
        for row in db.execute("SELECT * FROM key_cleanup ORDER BY rowid LIMIT 100").fetchall():
            try:
                keychain.change(row["project"], row["slot"])
            except (ValueError, OSError):
                continue
            db.execute("DELETE FROM key_cleanup WHERE project=? AND slot=?", tuple(row))


def transaction(change):
    staged = []
    try:
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if setting(db, "self_update_pending", None):
                raise ValueError("Finish the ADM update before changing credentials")
            result = change(db, staged)
    except BaseException:
        for slot in staged:
            with contextlib.suppress(ValueError, OSError):
                keychain.change(NAMESPACE, slot)
        raise
    cleanup()
    return result


def public(row):
    return {k: v for k, v in dict(row).items() if k not in {"slot", "legacy_project", "legacy_name"}}


def listing(project=None, ident=None):
    with database() as db:
        if project:
            project_row(db, project)
            rows = db.execute("""SELECT e.* FROM key_entries e JOIN key_assignments a ON a.credential=e.id
                                 WHERE a.project=? ORDER BY e.label,e.id""", (project,))
        else:
            rows = db.execute("SELECT * FROM key_entries ORDER BY label,id")
        result = []
        for row in rows:
            if ident and row["id"] != ident:
                continue
            assignments = db.execute("""SELECT project,environment,env_name,terminal FROM key_assignments
                                         WHERE credential=? AND (? IS NULL OR project=?) ORDER BY project""",
                                     (row["id"], project, project))
            item = {**public(row), "assignments": [dict(a) for a in assignments]}
            if project:
                item.pop("last_used")  # The most recent use may belong to another project.
            if ident:
                item["history"] = [dict(h) for h in db.execute("""SELECT project,operation,related,created FROM key_history
                    WHERE credential=? AND (? IS NULL OR project=?) ORDER BY id DESC LIMIT 100""", (ident, project, project))]
                if project:
                    for history in item["history"]:
                        history.pop("related")
            result.append(item)
        return result


def mutate(operation, data):
    def change(db, staged):
        ident = data.get("id")
        if operation in {"add", "import", "generate"}:
            fields = metadata(data)
            if operation == "generate" and fields[2] not in {"custom", "environment_variable", "signing_password"}:
                raise ValueError("Local generation supports signing passwords, custom secrets and environment values")
            value = secrets.token_urlsafe(36) if operation == "generate" else data.get("value")
            row = create(db, fields, value, staged, {"add": "added", "import": "imported", "generate": "generated"}[operation])
            if data.get("project"):
                assignment(db, row, data["project"], row["env_name"], row["environment"])
            return row["id"]
        row = get_entry(db, ident)
        if operation == "edit":
            fields = metadata(data)
            if fields[2] != row["kind"]:
                shape(fields[2], secret(row))
            db.execute("""UPDATE key_entries SET label=?,provider=?,kind=?,env_name=?,environment=?,
                         description=?,expires=?,updated=?,validation='unchecked',validated=NULL WHERE id=?""",
                       (*fields, time.time(), ident))
            event(db, ident, "edited")
        elif operation in {"replace", "rotate"}:
            value = shape(row["kind"], data.get("value"))
            slot = uuid.uuid4().hex
            keychain.change(NAMESPACE, slot, value)
            staged.append(slot)
            db.execute("""UPDATE key_entries SET slot=?,legacy_project=NULL,legacy_name=NULL,updated=?,
                         validation='unchecked',validated=NULL WHERE id=?""", (slot, time.time(), ident))
            retire(db, row)
            event(db, ident, "rotated" if operation == "rotate" else "replaced")
        elif operation == "validate":
            try:
                state = "expired" if row["expires"] and row["expires"] <= time.time() else "valid"
                shape(row["kind"], secret(row))
            except (ValueError, OSError):
                state = "invalid_or_unavailable"
            db.execute("UPDATE key_entries SET validation=?,validated=? WHERE id=?", (state, time.time(), ident))
            event(db, ident, "validated")
            return state
        elif operation == "assign":
            assignment(db, row, data["project"], data.get("env_name", row["env_name"]),
                       data.get("environment", "development" if row["environment"] == "legacy" else row["environment"]),
                       data.get("terminal") is True)
        elif operation == "remap":
            project = data["project"]
            existing = db.execute("SELECT * FROM key_assignments WHERE credential=? AND project=?", (ident, project)).fetchone()
            if not existing:
                raise ValueError("Choose an existing project assignment")
            db.execute("DELETE FROM key_assignments WHERE credential=? AND project=?", (ident, project))
            assignment(db, row, project, data["env_name"], environment_name(data["environment"]))
            event(db, ident, "remapped", project)
        elif operation == "terminal":
            project = data["project"]
            target = db.execute("SELECT * FROM key_assignments WHERE credential=? AND project=?", (ident, project)).fetchone()
            if not target or type(data.get("enabled")) is not bool:
                raise ValueError("Select an assigned credential and explicit terminal preference")
            if data["enabled"] and (target["environment"] != "development" or target["env_name"] in TERMINAL_RESERVED
                                    or row["kind"] in TERMINAL_RESERVED):
                raise ValueError("Only eligible development values can be used with the protected local terminal")
            db.execute("UPDATE key_assignments SET terminal=? WHERE credential=? AND project=?", (int(data["enabled"]), ident, project))
            event(db, ident, "terminal_allowed" if data["enabled"] else "terminal_revoked", project)
        elif operation == "unassign":
            if not db.execute("DELETE FROM key_assignments WHERE credential=? AND project=?", (ident, data["project"])).rowcount:
                raise ValueError("Credential assignment not found")
            event(db, ident, "unassigned", data["project"])
        elif operation == "delete":
            if data.get("approved") is not True:
                raise ValueError("Confirm deletion in local ADM")
            db.execute("DELETE FROM key_entries WHERE id=?", (ident,))
            retire(db, row)
            event(db, ident, "deleted")
        elif operation == "copy":
            destinations = data.get("destinations")
            if not isinstance(destinations, list) or not 1 <= len(destinations) <= 20:
                raise ValueError("Choose one to twenty destination projects")
            projects = {d["project"] for d in destinations}
            assigned = {a[0] for a in db.execute("SELECT project FROM key_assignments WHERE credential=?", (ident,))}
            if len(projects) != len(destinations) or projects & assigned:
                raise ValueError("Choose distinct destination projects outside the original assignments")
            source_project = data.get("source_project")
            if source_project:
                source = db.execute("SELECT environment FROM key_assignments WHERE credential=? AND project=?", (ident, source_project)).fetchone()
                if not source or source["environment"] != "development" or row["environment"] != "development":
                    raise ValueError("Select a development credential assigned to the source project")
            value = secret(row)
            copies = []
            for dest in destinations:
                name, env = dest["env_name"], dest["environment"]
                fields = metadata({**row, "env_name": name, "environment": env})
                copy = create(db, fields, value, staged, "copied_in")
                assignment(db, copy, dest["project"], name, env)
                event(db, ident, "copied_out", related=copy["id"])
                copies.append(copy["id"])
            return copies
        else:
            raise ValueError("Unsupported Key Manager operation")
        return True
    return transaction(change)


def active_environment(db, project):
    return setting(db, "environment_profile:" + project, "development")


def for_scripts(db, rows):
    """Without the owner's account logins: those open everything he has there, so build scripts and exported files never get one."""
    accounts = {ident for name in ACCOUNTS.values() for ident in setting(db, name, {})}
    return [row for row in rows if row["id"] not in accounts]


def assigned(db, project, environment=None):
    rows = [dict(row) for row in db.execute("""SELECT e.*,a.env_name AS name,a.environment AS target_environment,a.terminal
        FROM key_entries e JOIN key_assignments a ON a.credential=e.id
        WHERE a.project=? AND a.environment IN (?, 'legacy') ORDER BY a.env_name""",
        (project, environment or active_environment(db, project)))]
    # An old, already-running worker may still write the previous metadata table.
    # Keep reading that registration during the desktop upgrade.
    for old in db.execute("""SELECT * FROM credentials c WHERE c.project=? AND NOT EXISTS (
              SELECT 1 FROM key_entries e WHERE e.legacy_project=c.project AND e.legacy_name=c.name)""", (project,)):
        if not any(row["name"] == old["name"] for row in rows):
            rows.append({"id": None, "kind": "environment_variable", "name": old["name"], "slot": old["name"],
                         "legacy_project": project, "target_environment": "legacy", "terminal": 0,
                         "expires": None, "validation": "unchecked", "updated": old["updated"]})
    return rows


def resolve(project, name, environment=None):
    with database() as db:
        row = next((row for row in assigned(db, project, environment) if row["name"] == name), None)
    if not row:
        raise ValueError("Credential is not assigned to the selected project and environment")
    return working_value(row)


def working_value(row):
    if row["expires"] and row["expires"] <= time.time():
        raise ValueError("Assigned credential has expired")
    value = secret(row)
    if row["target_environment"] != "legacy":
        shape(row["kind"], value)
    return value


def used(project, identifiers):
    with database() as db:
        for ident in identifiers:
            if db.execute("UPDATE key_entries SET last_used=? WHERE id=?", (time.time(), ident)).rowcount:
                event(db, ident, "used", project)


def legacy_write(project, name, value):
    def change(db, staged):
        project_row(db, project)
        name_checked = variable(name)
        row = next((row for row in assigned(db, project) if row["name"] == name_checked), None)
        if row and row["target_environment"] != "legacy":
            raise ValueError("Manage this assignment in Key Manager")
        if row and not row["id"]:
            db.execute("DELETE FROM credentials WHERE project=? AND name=?", (project, name))
            db.execute("INSERT OR IGNORE INTO key_cleanup VALUES(?,?)", (project, name))
            row = None
        if value is None:
            if row:
                db.execute("DELETE FROM key_entries WHERE id=?", (row["id"],))
                retire(db, row)
                event(db, row["id"], "deleted", project)
            return True
        fields = (name, "Custom", "environment_variable", name, "legacy", "", None)
        if row:
            db.execute("DELETE FROM key_entries WHERE id=?", (row["id"],))
            retire(db, row)
        created = create(db, fields, value, staged)
        assignment(db, created, project, name, "legacy")
        return True
    return transaction(change)
