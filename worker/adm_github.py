"""Several GitHub accounts side by side, and the one each project uses.

The owner signs in on GitHub's own page through GitHub's own gh command. ADM keeps the login in Key Manager (macOS Keychain) and assigns it to
projects. From there adm_logins and the worker use it like any other GITHUB_TOKEN. The Mac's own gh login is never touched.
"""
import concurrent.futures
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid

import adm_cloud
import adm_host as host
import adm_keys as keys
import adm_logins as logins
import adm_profiles as profiles
from adm_store import ROOT, database, project_row, put_setting, setting

ACCOUNTS, SIGN_IN, NAME = "github_accounts", "github_sign_in", "GITHUB_TOKEN"
CODE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b")
LIMIT = 16 * 60  # GitHub's code works for 15 minutes.
# Signing in with gh would also sign the Mac's present account out of the Keychain, unless gh cannot reach it.
NO_KEYCHAIN = '(version 1)(allow default)(deny process-exec* (literal "/usr/bin/security"))'


def saved(db):
    """{key: account} of the logins that still exist."""
    known = {row["id"] for row in db.execute("SELECT id FROM key_entries").fetchall()}
    return {ident: name for ident, name in setting(db, ACCOUNTS, {}).items() if ident in known}


def repository(project):
    """owner/name on GitHub, for a local repository from its origin."""
    address = project["repo"]
    if address.startswith("/"):
        address = subprocess.run(["git", "-C", address, "config", "--get", "remote.origin.url"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10).stdout.strip()
    match = re.fullmatch(r"(?:https://(?:[^/@]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?", address)
    return match and match[1]


def status():
    with database() as db:
        accounts, sign_in = saved(db), setting(db, SIGN_IN, {})
        projects = []
        for entry in db.execute("SELECT id FROM projects ORDER BY rowid").fetchall():
            row = project_row(db, entry["id"])
            key = next((item["id"] for item in keys.assigned(db, row["id"]) if item["name"] == NAME), False)
            projects.append({"id": row["id"], "name": row["name"], "repository": repository(row), "account": key if key in accounts else None,
                             "own_token": key is not False and key not in accounts})
    if sign_in.get("state") == "waiting" and time.time() - sign_in["at"] > LIMIT:
        sign_in = {"state": "failed", "error": "The code expired. Start again."}
    return {"accounts": [{"id": ident, "name": name} for ident, name in sorted(accounts.items(), key=lambda item: item[1].casefold())],
            "projects": projects, "sign_in": {name: sign_in.get(name) for name in ("state", "code", "error", "account")}}


def access(token, name):
    """What this login can do in a repository: write, read or none."""
    request = urllib.request.Request("https://api.github.com/repos/" + name, headers={
        "Authorization": "Bearer " + token, "Accept": "application/vnd.github+json", "User-Agent": "AppDateManager"})
    try:
        with urllib.request.build_opener(adm_cloud.NoRedirect()).open(request, timeout=15) as reply:
            return "write" if json.loads(reply.read(1_000_000)).get("permissions", {}).get("push") else "read"
    except urllib.error.HTTPError as error:
        if error.code in (401, 403, 404, 451):
            return "none"
        raise ValueError(f"GitHub answered {error.code}. Try again later.") from None
    except (OSError, ValueError):
        raise ValueError("GitHub did not answer. Nothing was changed.") from None


def token(ident):
    with database() as db:
        return keys.secret(keys.get_entry(db, ident))


def overview():
    """{project: {account: access}}, so the owner sees which account fits. An account that cannot be asked is left out."""
    now = status()
    pairs = [(row, account["id"]) for row in now["projects"] if row["repository"] for account in now["accounts"]]

    def ask(pair):
        try:
            return access(tokens[pair[1]], pair[0]["repository"])
        except (KeyError, ValueError):
            return None
    tokens = {}
    for account in now["accounts"]:
        try:
            tokens[account["id"]] = token(account["id"])
        except (OSError, ValueError):
            pass
    result = {}
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for (row, ident), found in zip(pairs, pool.map(ask, pairs)):
            if found:
                result.setdefault(row["id"], {})[ident] = found
    return result


def choose(project, ident):
    """Local owner only. None gives the project back to the Mac's own login."""
    with database() as db:
        row, name = project_row(db, project), saved(db).get(ident)
        wanted = profiles.row(db, project)["expected"].get("github")
    if ident is not None:
        if not name:
            raise ValueError("Choose an account from the list.")
        if wanted and wanted.casefold() != name.casefold():
            raise ValueError(f"This project's browser profile is set to the GitHub account {wanted}. Change it there first, under Browser.")
        if repository(row) and access(token(ident), repository(row)) == "none":
            raise ValueError(f"{name} cannot open {repository(row)}. Nothing was changed.")

    def change(db, staged):
        project_row(db, project)
        for old in db.execute("SELECT credential FROM key_assignments WHERE project=? AND env_name=?", (project, NAME)).fetchall():
            db.execute("DELETE FROM key_assignments WHERE credential=? AND project=?", (old["credential"], project))
            keys.event(db, old["credential"], "unassigned", project)
        if ident is not None:
            keys.assignment(db, keys.get_entry(db, ident), project, NAME, "legacy")  # In every environment.
        every = setting(db, logins.KEY, {})
        every.setdefault(project, {})["github"] = name
        put_setting(db, logins.KEY, every)
    keys.transaction(change)
    host.audit(project, "github_account", account=name)
    return status()


def remove(ident, confirmed):
    def change(db, staged):
        if confirmed is not True or ident not in saved(db):
            raise ValueError("Confirm it in ADM.")
        used = [project_row(db, row["project"])["name"] for row in db.execute("SELECT DISTINCT project FROM key_assignments WHERE credential=?", (ident,)).fetchall()]
        if used:  # Otherwise they would go on with the Mac's own login, which may be somebody else's.
            raise ValueError("First choose another login for " + ", ".join(used) + ".")
        row = keys.get_entry(db, ident)
        db.execute("DELETE FROM key_entries WHERE id=?", (ident,))
        keys.retire(db, row)
        put_setting(db, ACCOUNTS, saved(db))
    keys.transaction(change)
    host.audit("owner", "github_account_removed", key=ident)
    return status()


def keep(value):
    """Save a login. The same account again replaces its login, and its projects stay with it."""
    name = logins.account("github", value)

    def change(db, staged):
        accounts = saved(db)
        ident = next((key for key, known in accounts.items() if known.casefold() == name.casefold()), None)
        if ident:
            old, slot = keys.get_entry(db, ident), uuid.uuid4().hex
            keys.keychain.change(keys.NAMESPACE, slot, value)
            staged.append(slot)
            db.execute("UPDATE key_entries SET slot=?,updated=?,validation='unchecked',validated=NULL WHERE id=?", (slot, time.time(), ident))
            keys.retire(db, old)
            keys.event(db, ident, "replaced")
        else:
            fields = keys.metadata({"label": "GitHub: " + name, "provider": "GitHub", "kind": "access_token", "env_name": NAME, "environment": "development",
                                    "description": "Signed in under GitHub accounts."})
            ident = keys.create(db, fields, value, staged)["id"]
        put_setting(db, ACCOUNTS, {**accounts, ident: name})
    keys.transaction(change)
    return name


# ---- signing in ----

def note(mark, first=False, **fields):
    """Write the state of this sign-in. False when the owner cancelled it or started another one."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        now = setting(db, SIGN_IN, {})
        if not first and (now.get("id") != mark or now.get("state") != "waiting"):
            return False
        put_setting(db, SIGN_IN, {**({"id": mark, "at": time.time()} if first else now), **fields})
    return True


def start():
    if not shutil.which("gh", path=host.environment()["PATH"]):
        raise ValueError("Install GitHub's own command first: brew install gh")
    mark = uuid.uuid4().hex
    note(mark, True, state="waiting")
    # Its own process: every call from the app ends at once, and the owner may close the page.
    subprocess.Popen([sys.executable, str(pathlib.Path(__file__).resolve()), mark], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True, env={**os.environ, "ADM_DATA_DIR": str(ROOT)})
    return status()


def cancel():
    with database() as db:
        put_setting(db, SIGN_IN, {})  # The process sees this and ends.
    return status()


def gh(folder, *words):
    env = {key: value for key, value in host.environment().items() if key not in ("GH_TOKEN", NAME)}
    env.update(GH_CONFIG_DIR=str(folder), GH_NO_UPDATE_NOTIFIER="1", GH_PROMPT_DISABLED="1", GIT_CONFIG_GLOBAL="/dev/null")
    words = [shutil.which("gh", path=env["PATH"]), *words]
    return (["/usr/bin/sandbox-exec", "-p", NO_KEYCHAIN, *words] if sys.platform == "darwin" else words), env


def sign_in(mark):
    (ROOT / "tmp").mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as folder:  # Private, and gone at the end: gh keeps the login in here for a moment.
        said = pathlib.Path(folder) / "said"
        argv, env = gh(folder, "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web", "--skip-ssh-key",
                       "--insecure-storage", "--scopes", "workflow")
        with said.open("wb") as output:
            process = subprocess.Popen(argv, env=env, cwd=folder, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)
        try:
            shown, end = None, time.monotonic() + LIMIT
            while process.poll() is None:
                if not shown and (shown := CODE.search(said.read_text(errors="replace"))):
                    shown = shown[0]
                if time.monotonic() > end or not note(mark, **({"code": shown} if shown else {})):
                    return
                time.sleep(1)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        if process.returncode:
            raise ValueError("GitHub did not finish the sign-in. Start again.")
        argv, env = gh(folder, "auth", "token", "--hostname", "github.com")
        value = subprocess.run(argv, env=env, cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30).stdout.strip()
    if not value:
        raise ValueError("gh did not hand over the login. Start again.")
    if note(mark, code=None):
        name = keep(value)
        note(mark, state="done", account=name)
        host.audit("owner", "github_account_added", account=name)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sign_in(sys.argv[1])
    except Exception as error:
        note(sys.argv[1], state="failed", code=None, error=str(error) if isinstance(error, ValueError) else "The sign-in stopped. Start again.")
