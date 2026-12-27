"""Exact, one-time local approval of MCP release requests."""
import json
import re
import time
import uuid

import adm_host as host
import adm_permissions as permissions
import adm_policy as policy
from adm_store import SHA, database, encode, integer, project_row, queue, setting

OPERATIONS = {"publish": "publish_ota", "rollback": "rollback_release", "rollout": "rollout_release",
              "distribute": "distribute_artifact", "reconcile": "reconcile_release"}
FIELDS = {"publish": {"sha", "channel"}, "rollback": {"release", "sha", "channel"},
          "rollout": {"release", "channel", "percent"}, "distribute": {"artifact", "tag"},
          "reconcile": {"release", "group"}}
LIFETIME = 3600


def validate(db, project, kind, fields):
    if kind not in OPERATIONS or not isinstance(fields, dict) or set(fields) != FIELDS[kind]:
        raise ValueError("Provide the exact approved target fields for this release operation")
    if kind in ("publish", "rollback", "rollout"):
        if not fields["channel"] or fields["channel"] != project["ota"]["channel"]:
            raise ValueError("Select the configured Expo channel")
    if kind in ("publish", "rollback") and (not isinstance(fields["sha"], str) or not SHA.fullmatch(fields["sha"])):
        raise ValueError("Use the exact source commit SHA")
    if kind == "rollout":
        integer(fields["percent"], 1, 100, "Rollout percentage")
    if kind == "distribute":
        number = integer(fields["artifact"], 1, 2**53 - 1, "Artifact ID")
        if not db.execute("SELECT 1 FROM artifacts WHERE id=? AND project=?", (number, project["id"])).fetchone():
            raise ValueError("Select an artifact from this project")
        if not isinstance(fields["tag"], str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,150}", fields["tag"]):
            raise ValueError("Select the existing GitHub draft release tag")
    if "release" in fields:
        number = integer(fields["release"], 1, 2**53 - 1, "Release ID")
        expected = "uncertain" if kind == "reconcile" else "published"
        release = db.execute("SELECT * FROM releases WHERE id=? AND project=? AND state=?", (number, project["id"], expected)).fetchone()
        if not release:
            raise ValueError("Select a matching release from this project")
        if kind == "rollback" and fields["sha"] != release["sha"]:
            raise ValueError("Rollback must use the source commit of the selected verified release")
    if kind == "reconcile" and fields["group"] is not None:
        try:
            uuid.UUID(fields["group"])
        except (TypeError, AttributeError, ValueError):
            raise ValueError("Use the authoritative Expo group UUID") from None
    return {name: value for name, value in fields.items() if value is not None}


def submit(project, kind, fields, actor):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = project_row(db, project)
        profile = permissions.development(db, project)
        if profile["profile"] == "full_development":
            permissions.terminal_identity(db, project, "mcp", actor.get("profile"), actor.get("legacy", ()))
        else:
            raise ValueError("Use the project's locally configured release permission and approval")
        request = validate(db, current, kind, fields)
        now = time.time()
        encoded = encode(request)
        old = db.execute("""SELECT id,state,job FROM development_approvals WHERE project=? AND kind=? AND request=?
                         AND revision=? AND created>? ORDER BY created DESC LIMIT 1""",
                         (project, kind, encoded, current["revision"], now - LIFETIME)).fetchone()
        if old and old["state"] in ("pending", "approved"):
            return dict(old)
        if db.execute("SELECT count(*) FROM development_approvals WHERE project=? AND state='pending' AND created>?",
                      (project, now - LIFETIME)).fetchone()[0] >= 10:
            raise ValueError("Review the outstanding local release approvals first")
        ident = uuid.uuid4().hex
        db.execute("INSERT INTO development_approvals(id,project,kind,request,revision,created) VALUES(?,?,?,?,?,?)",
                   (ident, project, kind, encoded, current["revision"], now))
        approved = policy.all_on(db)
    # In Trusted Agent Mode every check of an approval by hand still runs.
    if approved:
        host.audit(project, "trusted_agent", tool="request_project_release", permission=kind, approval=ident)
    return {"id": ident, "state": "approved", "job": decide(project, ident, True)} if approved else {"id": ident, "state": "pending", "job": None}


def status(project, ident=None):
    with database() as db:
        project_row(db, project)
        rows = db.execute("""SELECT id,kind,request,created,state,job FROM development_approvals
                          WHERE project=? AND (? IS NULL OR id=?) ORDER BY created DESC LIMIT 30""", (project, ident, ident))
        return [{**dict(row), "request": json.loads(row["request"]),
                 "state": "expired" if row["state"] == "pending" and row["created"] + LIFETIME <= time.time() else row["state"]}
                for row in rows]


def decide(project, ident, approved):
    if type(approved) is not bool:
        raise ValueError("Select a local approval decision")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        current = project_row(db, project)
        row = db.execute("SELECT * FROM development_approvals WHERE id=? AND project=?", (ident, project)).fetchone()
        if not row or row["state"] != "pending" or row["created"] + LIFETIME <= time.time():
            raise ValueError("This local release approval is unavailable or expired")
        if not approved:
            db.execute("UPDATE development_approvals SET state='declined' WHERE id=?", (ident,))
            return None
        if (current["revision"] != row["revision"] or permissions.development(db, project)["profile"] != "full_development"
                or setting(db, "self_update_pending")):
            raise ValueError("Project settings or authorization changed. Request fresh approval.")
        request = json.loads(row["request"])
        if row["kind"] == "reconcile":
            request.setdefault("group", None)
        request = validate(db, current, row["kind"], request)
        number = queue(db, current, row["kind"], {**request, "local_approval": ident,
                       "access_revision": permissions.development(db, project)["revision"]})
        db.execute("UPDATE development_approvals SET state='approved',job=? WHERE id=?", (number, ident))
        return number


def require_current(db, job, request):
    ident = request.get("local_approval")
    if not ident:
        return
    row = db.execute("SELECT * FROM development_approvals WHERE id=? AND job=? AND state='approved'", (ident, job["id"])).fetchone()
    current = project_row(db, job["project"])
    authorization = permissions.development(db, job["project"])
    if not row or row["revision"] != current["revision"] or authorization["profile"] != "full_development" or authorization["revision"] != request["access_revision"]:
        raise ValueError("The local release approval is no longer valid for the current project settings")
