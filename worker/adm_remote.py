"""Narrow, project-scoped MCP configuration and diagnostic contracts.

The caller must enforce the explicit project and operation grant. No remote
credential values, shell commands, repository redirects, or arbitrary paths.
"""
import hashlib
import re

from adm_store import ACTIVE, database, digest, encode, integer, normalize, project_row, put_setting, setting

RELEASE_ENV = re.compile(r"([A-Z][A-Z0-9_]{0,60})_PRODUCTION_(ANDROID_PACKAGE|VERSION_CODE|VERSION_NAME)")
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")
VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
CREDENTIALS = ("ADM_STORE_PASSWORD", "ADM_KEY_PASSWORD", "EXPO_TOKEN", "GITHUB_TOKEN")


def revision(config):
    return hashlib.sha256(config.encode()).hexdigest()


def receipt(db, project):
    row = db.execute("SELECT config FROM projects WHERE id=?", (project,)).fetchone()
    if row is None:
        raise ValueError("Project not found")
    p = project_row(db, project)
    a = p["android"]
    return {
        "project": project, "revision": revision(row["config"]),
        "android": {key: a[key] for key in ("package", "sha1", "sha256", "version_floor", "alias")},
        "keystore_selected": bool(a["keystore"]),
        "release_env": {key: value for key, value in p["env"].items()
                        if RELEASE_ENV.fullmatch(key) and (
                            PACKAGE.fullmatch(value) or VERSION.fullmatch(value) or value.isdecimal())},
        "ota": {key: p["ota"][key] for key in ("channel", "environment", "profile", "auto")},
        "credential_status": credential_status(db, project),
    }


def credential_status(db, project):
    project_row(db, project)
    names = {row["name"] for row in db.execute("SELECT name FROM credentials WHERE project=?", (project,))}
    return {name: {"registered": name in names} for name in CREDENTIALS}


def get_release_config(project):
    with database() as db:
        return receipt(db, project)


def update_release_config(project, expected_revision, patch, approved):
    if approved is not True:
        raise ValueError("Explicit approval required for a release configuration change")
    if not isinstance(patch, dict) or not patch or set(patch) - {"android", "release_env"}:
        raise ValueError("Only Android identity and bounded release environment fields are supported")
    changes = patch.get("android", {})
    env = patch.get("release_env", {})
    if not isinstance(changes, dict) or set(changes) - {"package", "sha1", "sha256", "version_floor"}:
        raise ValueError("Keystore path, alias and other local settings must be selected in ADM")
    if not isinstance(env, dict) or len(env) > 12 or not (changes or env):
        raise ValueError("Provide a nonempty release patch")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        before = receipt(db, project)
        if before["revision"] != expected_revision:
            raise ValueError("Configuration changed; reload before applying a patch")
        if setting(db, "self_update_pending", None) or db.execute(
            "SELECT 1 FROM jobs WHERE project=? AND state IN " + str(ACTIVE), (project,)
        ).fetchone():
            raise ValueError("Finish active jobs or desktop update before editing release settings")
        p = project_row(db, project)
        if p["adapter"] not in ("expo", "android", "react-native", "flutter"):
            raise ValueError("This project is not an Android release target")
        a = p["android"]
        for key, value in changes.items():
            if key == "version_floor":
                integer(value, a["version_floor"], 2100000000, "Version code floor")
            else:
                if not isinstance(value, str):
                    raise ValueError("Invalid Android identity")
                if key == "package":
                    if not PACKAGE.fullmatch(value):
                        raise ValueError("Invalid Android package")
                else:
                    value = digest(value, 40 if key == "sha1" else 64)
                if a[key] and a[key] != value:
                    raise ValueError("Changing an existing signing identity requires local ADM review")
                if not a[key] and (db.execute("SELECT 1 FROM baselines WHERE project=?", (project,)).fetchone()
                                  or db.execute("SELECT 1 FROM artifacts WHERE project=? AND kind IN ('apk','aab')", (project,)).fetchone()):
                    raise ValueError("Existing release evidence requires local identity review")
            a[key] = value
        for key, value in env.items():
            match = RELEASE_ENV.fullmatch(key) if isinstance(key, str) else None
            if not match or not isinstance(value, str):
                raise ValueError("Only typed production package, version code and version name variables are supported")
            prefix, suffix = match.groups()
            if p["env"].get(prefix + "_BUILD_TARGET") != "production":
                raise ValueError("Configure the project production environment locally first")
            if suffix == "ANDROID_PACKAGE":
                if not a["package"] or value != a["package"]:
                    raise ValueError("Production package must match the pinned Android identity")
            elif suffix == "VERSION_CODE":
                if not re.fullmatch(r"[1-9][0-9]{0,9}", value):
                    raise ValueError("Invalid production version code")
                old = p["env"].get(key, "0")
                if not old.isdecimal():
                    raise ValueError("Review existing production version locally")
                integer(int(value), max(1, a["version_floor"], int(old)), 2100000000, "Production version code")
            elif not VERSION.fullmatch(value) or len(value) > 32:
                raise ValueError("Use a semantic production version name")
            p["env"][key] = value
        # Keep the existing build commands, backend configuration, local
        # credentials, distribution and OTA authorization untouched.
        for key, value in p["env"].items():
            match = RELEASE_ENV.fullmatch(key)
            if not match:
                continue
            if match.group(2) == "ANDROID_PACKAGE" and value != a["package"]:
                raise ValueError("Production environment and package differ")
            if match.group(2) == "VERSION_CODE" and (
                not value.isdecimal() or int(value) < a["version_floor"]
            ):
                raise ValueError("Production version code falls below the new floor")
        normalized = normalize(p, project)
        if p.get("legacy_path"):
            normalized["legacy_path"] = p["legacy_path"]
        new = encode(normalized)
        # A single transaction, preserving the last fetched head and history.
        db.execute("UPDATE projects SET config=? WHERE id=?", (new, project))
        put_setting(db, "remote_release_edit:" + project, {
            "before": expected_revision, "after": revision(new),
            "fields": sorted(changes), "env_names": sorted(env),
        })
        return receipt(db, project)


def queue_status(project):
    with database() as db:
        project_row(db, project)
        pending = setting(db, "self_update_pending", None)
        return {
            "paused": setting(db, "paused", False) is True,
            "update_pending": bool(pending),
            "active_jobs": [dict(row) for row in db.execute(
                "SELECT id,kind,state,sha FROM jobs WHERE project=? AND state IN " + str(ACTIVE) + " ORDER BY id LIMIT 100",
                (project,))],
        }
