"""Local, revision-checked feature/subfeature contracts and managed file write protection."""
import contextlib
import re
import time
import uuid

from adm_store import database, project_row, setting, put_setting, workspace_path

MAX_FEATURES = 500
LEVELS = {"unlocked", "protected", "locked"}
ID = re.compile(r"[a-f0-9]{32}")


def key(project):
    return "regression_guard:" + project


def snapshot(db, project):
    current = project_row(db, project)
    data = setting(db, key(project), {"revision": 0, "features": [], "repo": current["repo"]})
    if data["repo"] != current["repo"]:
        raise ValueError("Regression contracts belong to a different repository; review the local project")
    return data


def status(project):
    with database() as db:
        return snapshot(db, project)


def text_field(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise ValueError("Invalid " + label)
    return value.strip()


def rules(value):
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError("Choose up to 64 protected file or folder paths")
    result = []
    for path in value:
        if not isinstance(path, str):
            raise ValueError("Use a relative workspace path")
        clean = path[:-1] if path.endswith("/") else path
        workspace_path(clean)
        result.append(clean + ("/" if path.endswith("/") else ""))
    return sorted(set(result))


def chain(records, feature):
    visited = set()
    current = feature
    while current:
        ident = current["id"]
        if ident in visited:
            raise ValueError("Feature hierarchy cannot contain a cycle")
        visited.add(ident)
        yield current
        parent = current["parent_id"]
        current = records.get(parent) if parent else None
        if parent and current is None:
            raise ValueError("Parent feature does not exist")


def save(project, expected, feature, approved, local=False):
    if approved is not True or type(expected) is not int or not isinstance(feature, dict):
        raise ValueError("Approve the feature contract change with the current registry revision")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = snapshot(db, project)
        if current["revision"] != expected:
            raise ValueError("Regression registry changed; reload before saving")
        records = {item["id"]: item for item in current["features"]}
        ident = feature.get("id")
        if ident is None:
            if len(records) >= MAX_FEATURES:
                raise ValueError("Feature registry limit reached")
            ident = uuid.uuid4().hex
        elif not isinstance(ident, str) or not ID.fullmatch(ident) or ident not in records:
            raise ValueError("Unknown feature")
        old = records.get(ident)
        level = feature.get("protection", "unlocked")
        if not isinstance(level, str) or level not in LEVELS:
            raise ValueError("Invalid protection level")
        parent = feature.get("parent_id")
        if parent is not None and (not isinstance(parent, str) or parent not in records):
            raise ValueError("Unknown parent feature")
        if not local:
            if old and any(x["protection"] != "unlocked" for x in chain(records, old)):
                raise ValueError("Protected feature contracts can only be changed locally")
            if level != "unlocked":
                raise ValueError("Enable feature protection locally")
            if parent and any(x["protection"] != "unlocked" for x in chain(records, records[parent])):
                raise ValueError("Protected feature hierarchy can only be changed locally")
        item = {"id": ident, "parent_id": parent,
                "name": text_field(feature.get("name"), "feature name", 160),
                "contract": text_field(feature.get("contract"), "feature contract", 16000),
                "protection": level, "paths": rules(feature.get("paths", [])),
                "updated": time.time()}
        records[ident] = item
        list(chain(records, item))
        # Protect the exact record paths and all descendants' registered paths.
        if level != "unlocked" and not item["paths"] and not any(x["parent_id"] == ident for x in records.values()):
            raise ValueError("Register protected file paths or child features before locking")
        result = {"revision": expected + 1, "repo": current["repo"], "features": list(records.values())}
        put_setting(db, key(project), result)
        return result


def blockers(data, path):
    records = {item["id"]: item for item in data["features"]}
    result = []
    for item in records.values():
        if not any(path == rule or (rule.endswith("/") and path.startswith(rule)) for rule in item["paths"]):
            continue
        protected = next((x for x in chain(records, item) if x["protection"] != "unlocked"), None)
        if protected:
            result.append({"feature": item["id"], "name": item["name"], "protected_by": protected["name"]})
    return result


@contextlib.contextmanager
def allow_write(project, path):
    # Serializes local contract edits with the managed file replacement.
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        blocked = blockers(snapshot(db, project), path)
        if blocked:
            raise ValueError("Regression Guard: protected feature " + blocked[0]["protected_by"] + "; review locally")
        yield
