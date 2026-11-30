"""Inspect project input availability and edit locally approved public values."""
import time
from types import SimpleNamespace

from adm_preflight import Blocked, file_environment
from adm_store import database, encode, project_row, put_setting, revision, setting


def status(project, env):
    with database() as db:
        current = project_row(db, project)
        names = {row["name"] for row in db.execute("SELECT name FROM credentials WHERE project=?", (project,))}
        backup = setting(db, "project_environment_backup:" + project, {})
    manifest = current.get("public_inputs", {})
    required = set(current.get("required_env", ()))
    problem = None
    literals = {}
    try:
        # Use the same explicit dotenv names and validation as the job runner.
        probe = SimpleNamespace(env={**env, **dict.fromkeys(names, "")}, add_secret=lambda _: None)
        literals = file_environment(probe, current)
    except Blocked as error:
        problem = error.code
    inputs = {}
    for name in sorted(required | manifest.keys()):
        info = {"required": name in required, "available": True}
        if name in names:
            info["source"] = "credential_registered"
        elif env.get(name, "").strip():
            info["source"] = "project_environment"
        elif literals.get(name, "").strip():
            info["source"] = "selected_dotenv"
        else:
            info.update(available=False, source="missing")
        if name in manifest:
            configured = current["env"].get(name)
            info["options"] = manifest[name]
            info["selection"] = configured if configured in manifest[name] else None
        inputs[name] = info
    return {"project": project, "revision": current["revision"], "inputs": inputs, "dotenv_problem": problem,
            "missing": sorted(name for name in required if not inputs[name]["available"]),
            "can_restore": backup.get("after") == current["revision"]}


def update(project, expected_revision, changes, restore, approved):
    if approved is not True:
        raise ValueError("Approve the public environment change")
    if restore is True and changes is not None:
        raise ValueError("Choose an environment patch or restore the previous patch")
    if restore is not True and (not isinstance(changes, dict) or not 1 <= len(changes) <= 32):
        raise ValueError("Provide up to 32 locally approved public environment fields")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = project_row(db, project)
        if current["revision"] != expected_revision:
            raise ValueError("Project configuration changed. Reload the environment before editing.")
        if setting(db, "self_update_pending", None):
            raise ValueError("Finish the ADM desktop update before editing the environment.")
        key = "project_environment_backup:" + project
        manifest = current.get("public_inputs", {})
        registered = {row["name"] for row in db.execute("SELECT name FROM credentials WHERE project=?", (project,))}
        if restore is True:
            backup = setting(db, key, {})
            if backup.get("after") != expected_revision:
                raise ValueError("The most recent environment change is unavailable for this revision.")
            changes = backup["values"]
        before = {}
        for name, value in changes.items():
            if name not in manifest or name in registered or (value not in manifest[name] and not (restore is True and value is None)):
                raise ValueError("Select from the locally approved public fields and their values.")
            value_before = current["env"].get(name)
            if value_before is not None and value_before not in manifest[name]:
                raise ValueError("Review the current value in the local Project editor before replacing it.")
            if value_before == value:
                continue
            before[name] = value_before
            if value is None:
                current["env"].pop(name)
            else:
                current["env"][name] = value
        if not before:
            return {"project": project, "revision": expected_revision, "fields": [], "restored": False}
        for key_to_omit in ("remote_sha", "poll_error", "revision"):
            current.pop(key_to_omit)
        saved = encode(current)
        updated = revision(saved)
        db.execute("UPDATE projects SET config=? WHERE id=?", (saved, project))
        put_setting(db, key, {} if restore is True else {"after": updated, "values": before})
        history_key = "project_environment_history:" + project
        history = setting(db, history_key, [])
        receipt = {"before": expected_revision, "after": updated, "fields": sorted(before),
                   "at": time.time(), "restored": restore is True}
        put_setting(db, history_key, [*history[-19:], receipt])
        return {"project": project, "revision": updated, "fields": receipt["fields"], "restored": receipt["restored"]}
