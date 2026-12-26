"""Local, revision-checked feature/subfeature contracts and managed file write protection."""
import contextlib
import json
import re
import time
import uuid

from adm_store import SHA, database, project_row, setting, put_setting, workspace_path

MAX_FEATURES = 500
LEVELS = {"unlocked", "protected", "locked"}
ID = re.compile(r"[a-f0-9]{32}")
TEST_KINDS = ("unit", "integration", "ui")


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
        data = snapshot(db, project)
        recent = db.execute("""SELECT value FROM settings WHERE key LIKE ?
                            ORDER BY json_extract(value,'$.at') DESC LIMIT 30""",
                            ("regression_history:" + project + ":%",))
        return {**data, "baseline": setting(db, "regression_baseline:" + project, None),
                "history": [json.loads(row["value"]) for row in recent]}


def pin_baseline(project, sha, expected, approved):
    if approved is not True or type(expected) is not int or not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise ValueError("Approve the exact reviewed commit and current feature registry revision")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = project_row(db, project)
        data = snapshot(db, project)
        if data["revision"] != expected:
            raise ValueError("Regression registry changed; reload before pinning")
        if current.get("remote_sha") != sha:
            raise ValueError("Fetch the project head and review its full commit before pinning")
        required = required_checks(data)
        if required:
            evidence = setting(db, evidence_key(project, sha, expected), None)
            if (not evidence or evidence["configuration"] != current["revision"]
                    or not required <= set(evidence["checks"])
                    or not db.execute("SELECT 1 FROM jobs WHERE id=? AND state='success'", (evidence["job"],)).fetchone()):
                raise ValueError("Run the reviewed head validation and pass its required checks before pinning.")
        value = {"sha": sha, "revision": expected, "repo": current["repo"], "branch": current["branch"]}
        put_setting(db, "regression_baseline:" + project, value)
        record_history(db, project, "baseline", value)
        return value



def record_history(db, project, operation, fields):
    put_setting(db, f"regression_history:{project}:{uuid.uuid4().hex}",
                {"operation": operation, "at": time.time(), **fields})


def evidence_key(project, sha, revision):
    return f"regression_evidence:{project}:{sha}:{revision}"


def required_checks(data):
    records = {item["id"]: item for item in data["features"]}
    return {check for item in records.values()
            if any(parent["protection"] != "unlocked" for parent in chain(records, item))
            for check in item.get("checks", ())}


def review_target(db, project, sha, expected, approved):
    if approved is not True or type(expected) is not int or not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise ValueError("Approve validation of the exact fetched head and current feature registry")
    data = snapshot(db, project["id"])
    if project["remote_sha"] != sha or data["revision"] != expected:
        raise ValueError("The fetched head or feature registry changed. Review the target again.")
    checks = required_checks(data)
    if not checks or any(not project["commands"].get(check) for check in checks):
        raise ValueError("Configure an ADM test command for every required feature check.")
    return {"revision": expected, "checks": [check for check in TEST_KINDS if check in checks], "configuration": project["revision"]}


def record_validation(db, project, job, review):
    current = project_row(db, project)
    if review_target(db, current, job["sha"], review["revision"], True) != review:
        raise ValueError("The approved regression validation target changed.")
    value = {"operation": "validation", "at": time.time(), "sha": job["sha"], "job": job["id"], **review}
    put_setting(db, evidence_key(project, job["sha"], review["revision"]), value)
    record_history(db, project, "validation", value)


def protected_rules(data):
    records = {item["id"]: item for item in data["features"]}
    return sorted({rule for item in records.values()
                   if any(x["protection"] != "unlocked" for x in chain(records, item))
                   for rule in (*item["paths"], *item.get("dependencies", ()))})


def check_commit(runner, checkout, project, sha, git, ensure_commit):
    with database() as db:
        data = snapshot(db, project["id"])
        baseline = setting(db, "regression_baseline:" + project["id"], None)
        current = project_row(db, project["id"])
    paths = protected_rules(data)
    if not paths:
        return
    if (not baseline or baseline["revision"] != data["revision"] or
            baseline["repo"] != current["repo"] or baseline["branch"] != current["branch"] or
            project["repo"] != current["repo"] or project["branch"] != current["branch"]):
        raise ValueError("Regression Guard: pin a locally reviewed commit for the current protected feature registry")
    base = baseline["sha"]
    if base == sha:
        return
    ensure_commit(base)
    # Use literal Git pathspecs, including descendant files for folder rules.
    # Comparing trees also detects additions, removals, mode changes and renames.
    for start in range(0, len(paths), 128):
        runner.check()
        diff = git(runner, checkout, ["--literal-pathspecs", "diff", "--name-only", "--no-renames",
                   base, sha, "--", *(path.rstrip("/") for path in paths[start:start + 128])], "Check protected source paths")
        if diff:
            affected = sorted({feature["name"] for path in diff.splitlines() for feature in blockers(data, path)})
            suffix = (" Affected features: " + ", ".join(affected[:12]) + ".") if affected else ""
            raise ValueError("Regression Guard: protected source changed relative to the reviewed baseline; review locally." + suffix)
    runner.log("Regression Guard: protected paths match reviewed source baseline")


def changes(project):
    """What differs in the protected files between the version the owner accepted and the newest one. Reads a checkout that has both."""
    import subprocess
    import adm_finder
    import adm_sources
    import adm_store
    with database() as db:
        data, current = snapshot(db, project), project_row(db, project)
        baseline = setting(db, "regression_baseline:" + project, None)
    paths, head = protected_rules(data), current.get("remote_sha")
    result = {"head": head, "files": [], "features": [], "diff": ""}
    if not paths or not head:
        return {**result, "state": "nothing" if not paths else "not_fetched"}
    if not baseline or baseline["revision"] != data["revision"]:
        return {**result, "state": "not_accepted"}
    if baseline["sha"] == head:
        return {**result, "state": "same"}
    env = {**adm_sources.local_git_env(), "GIT_OPTIONAL_LOCKS": "0"}

    def git(place, *argv):
        return subprocess.run(["git", "-c", "core.fsmonitor=false", "--literal-pathspecs", *argv], cwd=place, env=env, capture_output=True, text=True, errors="replace", timeout=30)
    for place in [*adm_finder.places(project), str(adm_sources.checkout(adm_store.ROOT, current))]:
        try:
            if any(git(place, "cat-file", "-e", sha + "^{commit}").returncode for sha in (baseline["sha"], head)):
                continue
            tail = [baseline["sha"], head, "--", *(path.rstrip("/") for path in paths)]
            names = git(place, "diff", "--name-only", "--no-renames", "--no-ext-diff", *tail)
            text = git(place, "diff", "--no-renames", "--no-ext-diff", "--no-textconv", *tail)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if names.returncode or text.returncode:
            continue
        found = names.stdout.splitlines()
        return {**result, "state": "changed" if found else "same", "files": found[:200], "diff": text.stdout[:60000],
                "features": sorted({row["name"] for path in found for row in blockers(data, path)})}
    return {**result, "state": "unknown"}


def require_terminal_unlocked(project):
    with database() as db:
        if protected_rules(snapshot(db, project)):
            raise ValueError("Regression Guard: terminal recipes are disabled for protected projects; use scoped file editing or review protections locally")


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
        # A running recipe may execute arbitrary locally approved code. Do not
        # change protection while it owns the development checkout.
        if db.execute("SELECT 1 FROM jobs WHERE project=? AND kind='terminal' AND state='running'", (project,)).fetchone():
            raise ValueError("Wait for the running terminal recipe before changing feature contracts")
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
        tests = feature.get("checks", old.get("checks", []) if old else [])
        if not isinstance(tests, list) or any(not isinstance(test, str) or test not in TEST_KINDS for test in tests):
            raise ValueError("Select configured unit, integration or UI checks")
        if not local and (tests or feature.get("dependencies")):
            raise ValueError("Configure feature dependencies and required tests locally")
        item = {"id": ident, "parent_id": parent,
                "name": text_field(feature.get("name"), "feature name", 160),
                "contract": text_field(feature.get("contract"), "feature contract", 16000),
                "protection": level, "paths": rules(feature.get("paths", [])),
                "dependencies": rules(feature.get("dependencies", old.get("dependencies", []) if old else [])),
                "checks": sorted(set(tests)), "updated": time.time()}
        records[ident] = item
        list(chain(records, item))
        # Protect the exact record paths and all descendants' registered paths.
        if level != "unlocked" and not (item["paths"] or item["dependencies"]) and not any(x["parent_id"] == ident for x in records.values()):
            raise ValueError("Register protected file paths or child features before locking")
        result = {"revision": expected + 1, "repo": current["repo"], "features": list(records.values())}
        put_setting(db, key(project), result)
        record_history(db, project, "feature", {"revision": result["revision"], "before": old, "after": item})
        return result


def blockers(data, path):
    records = {item["id"]: item for item in data["features"]}
    result = []
    for item in records.values():
        if not any(path == rule or (rule.endswith("/") and path.startswith(rule)) for rule in (*item["paths"], *item.get("dependencies", ()))):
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

def merge_cloud_feature(db, project, row, expected):
    """Explicit local merge of an unlocked metadata contract, never a protection grant."""
    data = snapshot(db, project)
    if type(expected) is not int or data["revision"] != expected:
        raise ValueError("Local feature registry changed; review the merge again")
    if row.get("archived_at"):
        raise ValueError("Archived cloud features cannot be imported")
    records = {item["id"]: item for item in data["features"]}
    ident = uuid.UUID(row["id"]).hex
    parent = uuid.UUID(row["parent_id"]).hex if row.get("parent_id") else None
    old = records.get(ident)
    if old and any(x["protection"] != "unlocked" for x in chain(records, old)):
        raise ValueError("Protected local feature cannot be overwritten by cloud metadata")
    if parent and (parent not in records or any(x["protection"] != "unlocked" for x in chain(records, records[parent]))):
        raise ValueError("Import the unlocked parent locally before its child")
    if not old and len(records) >= MAX_FEATURES:
        raise ValueError("Feature registry limit reached")
    item = {"id":ident,"parent_id":parent,"name":text_field(row["name"],"feature name",160),
            "contract":text_field(row["contract"],"feature contract",16000),
            "protection":"unlocked","paths":old["paths"] if old else [],
            "dependencies":old.get("dependencies", []) if old else [], "checks":old.get("checks", []) if old else [],
            "updated":time.time()}
    records[ident] = item
    list(chain(records,item))
    result = {**data,"revision":expected+1,"features":list(records.values())}
    put_setting(db,key(project),result)
    record_history(db, project, "feature", {"revision": result["revision"], "before": old, "after": item})
    return result
