"""SQLite state and validated configuration shared by desktop, worker and MCP."""
import configparser
import contextlib
import hashlib
import json
import os
import pathlib
import re
import sqlite3
import time
import uuid

APP_ID = "com.underchargers.appdatemanager"
# Canonicalize the trusted state root once (Darwin /var -> /private/var).
# Keep strict symlink checks for repository-controlled artifact paths.
ROOT = pathlib.Path(os.environ.get("ADM_DATA_DIR", pathlib.Path.home() / "Library/Application Support" / APP_ID)).expanduser().resolve()
SHA = re.compile(r"[a-f0-9]{40}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
ENV = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
SECRET_KEY = re.compile(r"PASS(WD|WORD)?$|TOKEN$|SECRET|PRIVATE_KEY|API_KEY$|CREDENTIAL|AUTHORIZATION|SERVICE_ROLE", re.I)
INPUT_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,99}")
INPUT_CHOICE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9_./-]{0,199}|https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?[A-Za-z0-9_./-]*)")
RUNTIME_PREFIXES = ("ADM_", "ANDROID_", "BASH_", "DYLD_", "GIT_", "JAVA_", "LD_", "NODE_", "NPM_", "PATH",
                    "PIP_", "PYTHON", "SSH_", "SSL_", "XDG_", "RUST", "CARGO_", "GRADLE_", "HOMEBREW_")
PRIVATE_FILE = re.compile(r"dotenv|credential|secret|keystore|service[-_.]?account|google-services\.json|google-serviceinfo\.plist|\.(?:pem|key|p12|pfx|jks|mobileprovision)$", re.I)
TERMINAL_SHELLS = {"ash", "bash", "csh", "dash", "fish", "ksh", "sh", "tcsh", "zsh", "env", "sudo", "su", "doas"}
ACTIVE = ("queued", "running", "publishing")
COMMANDS = ("prepare", "unit", "integration", "ui", "build")
ADAPTERS = ("expo", "react-native", "android", "ios", "flutter", "web", "rust", "electron", "custom")
SCHEMA = """
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, config TEXT NOT NULL, next_poll REAL NOT NULL DEFAULT 0, poll_error TEXT, remote_sha TEXT);
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), kind TEXT NOT NULL,
 sha TEXT, state TEXT NOT NULL DEFAULT 'queued', detail TEXT NOT NULL DEFAULT '', snapshot TEXT NOT NULL,
 request TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0, cancel INTEGER NOT NULL DEFAULT 0,
 queued REAL NOT NULL, available REAL NOT NULL, started REAL, finished REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS pending_discovery ON jobs(project,kind)
 WHERE sha IS NULL AND state IN ('queued','running','publishing') AND kind IN ('auto','fetch');
CREATE UNIQUE INDEX IF NOT EXISTS automatic_commit ON jobs(project,sha)
 WHERE kind='auto' AND sha IS NOT NULL AND state<>'skipped';
CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY, job INTEGER NOT NULL REFERENCES jobs(id), message TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS logs_job ON logs(job,id);
CREATE TABLE IF NOT EXISTS artifacts(
 id INTEGER PRIMARY KEY, job INTEGER NOT NULL REFERENCES jobs(id), project TEXT NOT NULL REFERENCES projects(id),
 kind TEXT NOT NULL, path TEXT UNIQUE NOT NULL, sha256 TEXT NOT NULL, metadata TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS baselines(project TEXT PRIMARY KEY REFERENCES projects(id), metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS releases(
 id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), job INTEGER NOT NULL REFERENCES jobs(id),
 project_uuid TEXT NOT NULL, channel TEXT NOT NULL, branch TEXT NOT NULL, runtime TEXT NOT NULL, sha TEXT NOT NULL,
 operation TEXT NOT NULL, marker TEXT NOT NULL UNIQUE, state TEXT NOT NULL, remote_group TEXT, created REAL NOT NULL,
 UNIQUE(project_uuid,channel,runtime,sha,operation)
);
CREATE UNIQUE INDEX IF NOT EXISTS unresolved_release ON releases(project_uuid,channel)
 WHERE state IN ('submitting','uncertain');
CREATE TABLE IF NOT EXISTS credentials(project TEXT NOT NULL REFERENCES projects(id), name TEXT NOT NULL,
 updated REAL NOT NULL, PRIMARY KEY(project,name));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

DEVELOPMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS key_entries(
 id TEXT PRIMARY KEY, slot TEXT NOT NULL, legacy_project TEXT, legacy_name TEXT,
 label TEXT NOT NULL, provider TEXT NOT NULL, kind TEXT NOT NULL, env_name TEXT NOT NULL,
 environment TEXT NOT NULL, description TEXT NOT NULL, expires REAL,
 created REAL NOT NULL, updated REAL NOT NULL, validation TEXT NOT NULL DEFAULT 'unchecked',
 validated REAL, last_used REAL
);
CREATE TABLE IF NOT EXISTS key_assignments(
 credential TEXT NOT NULL REFERENCES key_entries(id) ON DELETE CASCADE,
 project TEXT NOT NULL REFERENCES projects(id), env_name TEXT NOT NULL, environment TEXT NOT NULL,
 terminal INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(credential,project), UNIQUE(project,environment,env_name)
);
CREATE TABLE IF NOT EXISTS key_history(
 id INTEGER PRIMARY KEY, credential TEXT NOT NULL, project TEXT, operation TEXT NOT NULL,
 related TEXT, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS key_history_entry ON key_history(credential,id);
CREATE TABLE IF NOT EXISTS key_cleanup(project TEXT NOT NULL, slot TEXT NOT NULL, PRIMARY KEY(project,slot));
CREATE TABLE IF NOT EXISTS development_approvals(
 id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), kind TEXT NOT NULL,
 request TEXT NOT NULL, revision TEXT NOT NULL, created REAL NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', job INTEGER REFERENCES jobs(id)
);
"""

def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)

@contextlib.contextmanager
def database():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(ROOT / "jobs.sqlite", os.O_CREAT | os.O_RDONLY, 0o600)
    os.close(fd)
    with contextlib.closing(sqlite3.connect(ROOT / "jobs.sqlite", timeout=15)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA user_version").fetchone()[0] < 2:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='jobs'").fetchone():
                    db.execute("ALTER TABLE jobs RENAME TO legacy_jobs")
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                migrate_desktop(db)
                db.execute("PRAGMA user_version=1")
            if db.execute("PRAGMA user_version").fetchone()[0] == 1:
                for statement in DEVELOPMENT_SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                # Point metadata at existing Keychain items. Migration never reads or changes a value.
                for row in db.execute("SELECT * FROM credentials").fetchall():
                    ident = uuid.uuid4().hex
                    name = row["name"]
                    provider, kind = {
                        "EXPO_TOKEN": ("Expo", "access_token"),
                        "GITHUB_TOKEN": ("GitHub", "access_token"),
                        "ADM_STORE_PASSWORD": ("Android", "signing_password"),
                        "ADM_KEY_PASSWORD": ("Android", "signing_password"),
                    }.get(name, ("Custom", "environment_variable"))
                    db.execute("""INSERT INTO key_entries
                        (id,slot,legacy_project,legacy_name,label,provider,kind,env_name,environment,description,created,updated)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (ident, name, row["project"], name, name, provider, kind, name, "legacy", "", row["updated"], row["updated"]))
                    db.execute("INSERT INTO key_assignments VALUES(?,?,?,?,0)", (ident, row["project"], name, "legacy"))
                    db.execute("INSERT INTO key_history(credential,project,operation,created) VALUES(?,?,?,?)",
                               (ident, row["project"], "migrated", time.time()))
                db.execute("PRAGMA user_version=2")
            db.commit()
        with db:
            yield db

def migrate_desktop(db):
    try:
        projects = json.loads((ROOT / "projects.json").read_text())
    except (OSError, ValueError):
        return
    if not isinstance(projects, list):
        return
    for old in projects:
        try:
            path = pathlib.Path(old["path"]).resolve()
            if not path.is_dir():
                continue
            project = normalize({
                "name": old["name"], "repo": str(path), "branch": old["branch"],
                "commands": {"unit": old["test"], "build": old["build"]},
            })
            # The local checkout is a fallback until origin is independently confirmed.
            origin = path / ".git/config"
            if origin.is_file():
                config = configparser.ConfigParser(interpolation=None)
                config.read(origin)
                remote = config.get('remote "origin"', "url", fallback="")
                if re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+(?:\.git)?", remote):
                    project["repo"] = remote
            project["legacy_path"] = str(path)
            db.execute("INSERT INTO projects(id,config) VALUES(?,?)", (project["id"], encode(project)))
        except (ValueError, KeyError, TypeError, OSError, configparser.Error):
            continue

def setting(db, key, default=None):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row["value"]) if row else default

def put_setting(db, key, value):
    db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, encode(value)))

def revision(config):
    return hashlib.sha256(config.encode()).hexdigest()

def project_row(db, project_id):
    row = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    if row is None:
        raise ValueError("Project not found")
    return {**json.loads(row["config"]), "revision": revision(row["config"]),
            "remote_sha": row["remote_sha"], "poll_error": row["poll_error"]}

def contained(base, relative):
    path = (base / relative).resolve()
    if not path.is_relative_to(base.resolve()):
        raise ValueError("Configured path escapes its project directory")
    return path

def relative_path(value):
    path = pathlib.PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or ".git" in path.parts:
        raise ValueError("Use a project-relative path")
    return str(path)

def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return value

def digest(value, length):
    result = value.replace(":", "").lower()
    if not re.fullmatch(f"[a-f0-9]{{{length}}}", result):
        raise ValueError(f"Expected a {length}-digit certificate fingerprint")
    return result

def public_input_choices(choices):
    if not isinstance(choices, dict) or len(choices) > 32:
        raise ValueError("Provide approved public project inputs as a JSON object with up to 32 entries")
    for name, values in choices.items():
        if (not isinstance(name, str) or not INPUT_NAME.fullmatch(name) or SECRET_KEY.search(name)
                or name.startswith(RUNTIME_PREFIXES)
                or name in {"HOME", "USER", "LOGNAME", "SHELL", "ENV", "IFS", "CI", "PWD", "LANG", "TMPDIR"}
                or name.endswith(("_KEY", "_COOKIE", "_PASSWORD", "_BUILD_TARGET", "_ANDROID_PACKAGE", "_VERSION_CODE"))
                or not isinstance(values, list) or not 1 <= len(values) <= 12):
            raise ValueError("Choose public integration inputs with a short list of approved values")
        for value in values:
            if (not isinstance(value, str) or len(value) > 240 or not INPUT_CHOICE.fullmatch(value)
                    or re.search(r"(?i)(?:gh[pousr]_|github_pat_|sb_secret_|sb_publishable_|sk_(?:live|test)_|eyJ[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{30,})", value)):
                raise ValueError("Use public literals for approved choices and register secrets in Credentials")
        if len(set(values)) != len(values):
            raise ValueError("Approved choices must be distinct")
    return choices

def workspace_path(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 350 or re.search(r"[\\\x00-\x1f\x7f]", value):
        raise ValueError("Use a valid relative development file path")
    parts = value.split("/")
    if any(not part or part.startswith(".") or len(part.encode()) > 255 or PRIVATE_FILE.search(part) for part in parts):
        raise ValueError("Hidden and credential-related paths are outside the file scope")
    return tuple(parts)

def workspace_paths(values):
    if not isinstance(values, list) or len(values) > 100:
        raise ValueError("List up to 100 approved workspace files or folders")
    for path in values:
        if not isinstance(path, str):
            raise ValueError("Use relative workspace paths")
        workspace_path(path.removesuffix("/"))
    return sorted(set(values))

def terminal_recipes(recipes):
    if not isinstance(recipes, dict) or len(recipes) > 24:
        raise ValueError("Configure up to 24 named terminal recipes")
    result = {}
    for name, recipe in recipes.items():
        if (not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(recipe, dict)
                or set(recipe) - {"argv", "timeout", "prompts"}):
            raise ValueError("Use a name, command arguments, timeout and optional prompt controls")
        args = recipe.get("argv")
        if not isinstance(args, list) or not 1 <= len(args) <= 32 or any(
                not isinstance(arg, str) or not 1 <= len(arg) <= 1024 or re.search(r"[\x00-\x1f\x7f]", arg)
                or re.search(r"(?i)(gh[pousr]_|github_pat_|sb_secret_|://[^/\s]+:[^/\s]+@|(?:password|token|secret)=)", arg)
                for arg in args):
            raise ValueError("Set fixed command arguments and keep credentials outside terminal recipes")
        if not NAME.fullmatch(args[0]) or args[0].lower() in TERMINAL_SHELLS:
            raise ValueError("Select a named development executable for this terminal recipe")
        prompts = recipe.get("prompts", [])
        if not isinstance(prompts, list) or len(prompts) > 3 or any(item not in ("enter", "yes", "no") for item in prompts):
            raise ValueError("Choose Enter, Yes, or No as permitted prompt answers")
        result[name] = {"argv": args, "timeout": integer(recipe.get("timeout", 600), 5, 7200, "Terminal timeout"),
                        "prompts": sorted(set(prompts))}
    return result

def normalize(data, project_id=None):
    repo = data["repo"].strip()
    if not (re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+(?:\.git)?", repo)
            or (pathlib.Path(repo).is_absolute() and pathlib.Path(repo).is_dir())):
        raise ValueError("Use a GitHub HTTPS repository URL or an absolute local Git repository")
    branch = data.get("branch", "main").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,199}", branch) or ".." in branch or "@{" in branch:
        raise ValueError("Invalid branch")
    name = data["name"].strip()
    if not name or len(name) > 120:
        raise ValueError("Enter a project name up to 120 characters")
    adapter = data.get("adapter", "custom")
    if adapter not in ADAPTERS:
        raise ValueError("Unknown build adapter")
    env = data.get("env", {})
    if not isinstance(env, dict):
        raise ValueError("Environment variables must be a JSON object")
    for key, value in env.items():
        if (not ENV.fullmatch(key) or key.startswith(("LD_", "DYLD_", "GIT_CONFIG_", "ADM_"))
                or key in {"GIT_DIR", "GIT_WORK_TREE", "GIT_SSH_COMMAND", "NODE_OPTIONS", "PYTHONPATH", "PYTHONHOME"}
                or SECRET_KEY.search(key) or not isinstance(value, str) or "\0" in value):
            raise ValueError("Use Credentials for sensitive environment variables")
        if re.search(r"(?i)(gh[pousr]_|github_pat_|sb_secret_|sk_(live|test)_|://[^/\s]+:[^/\s]+@)", value):
            raise ValueError("Use Credentials for sensitive environment variables")
    required_env = data.get("required_env", [])
    if not isinstance(required_env, list) or len(required_env) > 100 or any(
            not isinstance(key, str) or len(key) > 120 or not ENV.fullmatch(key) for key in required_env):
        raise ValueError("Use a list of required environment variable names")
    build_env_file = data.get("build_env_file", "")
    if not isinstance(build_env_file, str) or "\0" in build_env_file or (build_env_file and not pathlib.Path(build_env_file).is_absolute()):
        raise ValueError("Select an absolute local environment file path")
    unsafe_file_names = {"PATH", "HOME", "PYTHONPATH", "PYTHONHOME", "NODE_OPTIONS", "BASH_ENV", "ENV",
                         "GITHUB_TOKEN", "EXPO_TOKEN", "GIT_DIR", "GIT_WORK_TREE", "GIT_SSH_COMMAND"}
    if build_env_file and (not required_env or any(key in unsafe_file_names or key.startswith(
            ("LD_", "DYLD_", "GIT_", "ADM_")) for key in required_env)):
        raise ValueError("The environment file requires explicit safe input names")
    commands = {}
    for key in COMMANDS:
        argv = data.get("commands", {}).get(key, [])
        if not isinstance(argv, list) or not all(isinstance(arg, str) and arg.strip() and "\0" not in arg for arg in argv):
            raise ValueError(f"{key} must be an array of command arguments")
        if any(re.search(r"(?i)(gh[pousr]_|github_pat_|sb_secret_|://[^/\s]+:[^/\s]+@|(?:password|token|secret)=)", arg)
               for arg in argv):
            raise ValueError("Supply secrets through Credentials, outside command arguments")
        commands[key] = argv
    artifacts = [relative_path(value) for value in data.get("artifacts", [])]
    if "." in artifacts or len(set(artifacts)) != len(artifacts):
        raise ValueError("Artifact paths must be distinct files or directories beneath the repository")
    auto = data.get("auto", False) is True
    android = data.get("android", {})
    package = android.get("package", "").strip()
    if package and not re.fullmatch(r"[A-Za-z][\w]*(?:\.[A-Za-z][\w]*)+", package, re.ASCII):
        raise ValueError("Invalid Android package identifier")
    android = {
        "package": package,
        "sha1": digest(android["sha1"], 40) if android.get("sha1") else "",
        "sha256": digest(android["sha256"], 64) if android.get("sha256") else "",
        "version_floor": integer(android.get("version_floor", 0), 0, 2100000000, "Version code floor"),
        "java_major": integer(android.get("java_major", 0), 0, 99, "JDK major"),
        "sdk_platform": integer(android.get("sdk_platform", 0), 0, 999, "Android SDK platform"),
        "build_tools": android.get("build_tools", ""),
        "ndk": android.get("ndk", ""),
        **{key: android.get(key, "").strip() for key in ("keystore", "alias", "bundletool", "avd", "serial")},
        "maestro": relative_path(android["maestro"]) if android.get("maestro") else "",
    }
    for key in ("build_tools", "ndk"):
        value = android[key]
        if not isinstance(value, str) or (value and not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,3}", value)):
            raise ValueError("Set a numeric Android build tools or NDK version")
    if any(android[key] and not pathlib.Path(android[key]).is_absolute() for key in ("keystore", "bundletool")):
        raise ValueError("Keystore and bundletool paths must be absolute")
    if (android["avd"] and not NAME.fullmatch(android["avd"])) or (android["serial"] and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", android["serial"])):
        raise ValueError("Invalid emulator name or ADB serial")
    release = data.get("ota", {})
    ota = {key: release.get(key, "").strip() for key in ("project", "channel", "environment", "profile")}
    if ota["project"]:
        ota["project"] = str(uuid.UUID(ota["project"]))
    if any(ota[key] and not NAME.fullmatch(ota[key]) for key in ("channel", "environment", "profile")):
        raise ValueError("Invalid Expo channel, environment or profile")
    ota["rollout"] = integer(release.get("rollout", 100), 1, 100, "Rollout percentage")
    ota["auto"] = release.get("auto", False) is True
    if ota["auto"] and not (adapter == "expo" and all(ota[key] for key in ("project", "channel", "environment", "profile"))):
        raise ValueError("Automatic OTA requires an Expo project, profile, environment and channel")
    distribution = data.get("distribution", "local")
    if distribution not in ("local", "github-release"):
        raise ValueError("Invalid artifact distribution target")
    node_version = data.get("node_version", "")
    if not isinstance(node_version, str) or (node_version and not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,5}){2}", node_version)):
        raise ValueError("Use a numeric managed Node version or the system default")
    return {
        "id": project_id or uuid.uuid4().hex, "name": name, "repo": repo, "branch": branch,
        "adapter": adapter, "directory": relative_path(data.get("directory", ".")),
        "auto": auto, "poll_seconds": integer(data.get("poll_seconds", 60), 15, 86400, "Poll interval"),
        "timeout": integer(data.get("timeout", 3600), 5, 21600, "Job timeout"),
        "required_env": sorted(set(required_env)), "build_env_file": build_env_file,
        "public_inputs": public_input_choices(data.get("public_inputs", {})),
        "workspace_paths": workspace_paths(data.get("workspace_paths", [])),
        "terminal_recipes": terminal_recipes(data.get("terminal_recipes", {})),
        "min_free_gib": integer(data.get("min_free_gib", 4 if adapter in ("expo", "react-native", "android", "flutter") else 1), 1, 500, "Minimum free GiB"),
        "retries": integer(data.get("retries", 1), 0, 5, "Automatic retry count"),
        "commands": commands, "env": env, "artifacts": artifacts, "android": android, "ota": ota, "node_version": node_version,
        "distribution": distribution, "cache_prepare": data.get("cache_prepare", False) is True,
    }

def save_project(db, data):
    previous = project_row(db, data["id"]) if data.get("id") else None
    if previous and "revision" in data and data["revision"] != previous["revision"]:
        raise ValueError("Project settings changed. Reopen the editor before saving.")
    project = normalize(data, previous["id"] if previous else None)
    if previous and previous.get("legacy_path"):
        project["legacy_path"] = previous["legacy_path"]
    db.execute("""INSERT INTO projects(id,config) VALUES(?,?)
                  ON CONFLICT(id) DO UPDATE SET config=excluded.config,next_poll=0,poll_error=NULL,remote_sha=NULL""",
               (project["id"], encode(project)))
    return project

def queue(db, project, kind, request=None):
    request = {"credential_environment": setting(db, "environment_profile:" + project["id"], "development"), **(request or {})}
    sha = request.get("sha")
    if sha is not None and not SHA.fullmatch(sha):
        raise ValueError("Use the full Git commit SHA")
    now = time.time()
    return db.execute(
        "INSERT INTO jobs(project,kind,sha,snapshot,request,queued,available) VALUES(?,?,?,?,?,?,?)",
        (project["id"], kind, sha, encode(project), encode(request), now, now),
    ).lastrowid

def digest_file(path):
    import hashlib
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()
