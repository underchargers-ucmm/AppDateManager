"""GitHub and Supabase logins for terminal commands, one per project.

The token is kept in Key Manager (macOS Keychain) and assigned to its project. The first account that ADM sees is the project's account.
When the token belongs to another account later, commands that use it stop until the owner accepts the change.
A job never receives a token. It asks ADM to push, and ADM pushes only adm/ branches to the project's own repository.
"""
import base64
import hashlib
import json
import os
import pathlib
import re
import tempfile
import time
import urllib.error
import urllib.request

import adm_cloud
import adm_host as host
import adm_keys as keys
import adm_profiles as profiles
from adm_store import ROOT, database, project_row, put_setting, setting

KEY = "project_logins"
FRESH = 600  # Seconds that an answer about the account is used again.
SERVICES = {"github": ("GitHub", "GITHUB_TOKEN", "https://api.github.com/user", re.compile(r"\bgh\b|\bgit\b[^;&|\n]*\b(push|pull|fetch|clone|ls-remote|submodule)\b")),
            "supabase": ("Supabase", "SUPABASE_ACCESS_TOKEN", "https://api.supabase.com/v1/organizations", re.compile(r"\bsupabase\b"))}
BRANCH = re.compile(r"adm/[A-Za-z0-9][A-Za-z0-9._-]*(/[A-Za-z0-9][A-Za-z0-9._-]*)*")
REPOSITORY = re.compile(r"https://github\.com/[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
_seen = {}


def token(project, service):
    name = SERVICES[service][1]
    with database() as db:
        if not any(row["name"] == name for row in keys.assigned(db, project)):
            return None
    return keys.resolve(project, name)


def account(service, value):
    """The name of the account behind a token, from the service itself."""
    title, _, address, _ = SERVICES[service]
    request = urllib.request.Request(address, headers={"Authorization": "Bearer " + value, "Accept": "application/json", "User-Agent": "AppDateManager"})
    try:
        with urllib.request.build_opener(adm_cloud.NoRedirect()).open(request, timeout=15) as reply:
            answer = json.loads(reply.read(200_000))
    except urllib.error.HTTPError as error:
        if service == "supabase" and error.code == 403:  # Tokens made in Supabase's dashboard only do what was ticked there.
            raise ValueError("Supabase knows this token, but it may not do enough (403). Give it Organizations and Project settings, both at least Read only, then add it again.") from None
        raise ValueError(f"{title} refused this login ({error.code}). " + ("The token is wrong, incomplete or expired. Copy the whole token again, or make a new one." if error.code == 401 else "Try again later.")) from None
    except (OSError, ValueError):
        raise ValueError(f"{title} did not answer, so ADM cannot check the account. Nothing was started.") from None
    found = answer.get("login") if service == "github" else ", ".join(sorted(item["name"] for item in answer)) if isinstance(answer, list) else None
    if not isinstance(found, str) or not found:
        raise ValueError(f"{title} did not say which account this is.")
    return found[:300]


def expected(db, project, service):
    saved = setting(db, KEY, {}).get(project, {}).get(service)
    wanted = profiles.row(db, project)["expected"].get(service) if service == "github" else None  # Supabase shows an e-mail in the browser, but organizations to a token.
    return wanted or saved


def check(project, service, value):
    """Raises when the token is not the project's own account."""
    title, mark = SERVICES[service][0], (project, service, hash(value))
    found, at = _seen.get(mark, (None, -FRESH))
    if time.monotonic() - at > FRESH:
        found = account(service, value)
        _seen[mark] = found, time.monotonic()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        wanted = expected(db, project, service)
        if not wanted:
            every = setting(db, KEY, {})
            every.setdefault(project, {})[service] = wanted = found
            put_setting(db, KEY, every)
    if wanted.casefold() != found.casefold():
        raise ValueError(f"Wrong {title} account: this project uses {wanted}, but the login is {found}. Nothing was started. The owner can change it in Autopilot, Setup.")
    return found


def accept(project, service):
    """Local only: the account behind the present token is the right one from now on."""
    value = token(project, service) if service in SERVICES else None
    if not value:
        raise ValueError("Add this project's token in Key Manager first.")
    found = account(service, value)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        every = setting(db, KEY, {})
        every.setdefault(project, {})[service] = found
        put_setting(db, KEY, every)
        accounts = setting(db, keys.ACCOUNTS[service], {})  # A new Supabase organization changes the account's name.
        put_setting(db, keys.ACCOUNTS[service], {**accounts, **{row["id"]: found for row in keys.assigned(db, project)
                                                                if row["name"] == SERVICES[service][1] and row["id"] in accounts}})
    host.audit(project, "login_accepted", service=service, account=found)


def status(project, service):
    """(ok, what to show). Asks the service."""
    name = SERVICES[service][1]
    try:
        value = token(project, service)
    except (OSError, ValueError) as error:
        return False, str(error)
    if not value:
        return False, f"No login. Choose an account on the Accounts page, {SERVICES[service][0]} accounts."
    mark = hashlib.sha256(value.encode()).hexdigest()[:16]
    with database() as db:  # The setup page asks every few seconds.
        last = setting(db, KEY + "_seen", {}).get(project + service, {})
        if last.get("mark") == mark and last.get("wanted") == expected(db, project, service) and time.time() - last["at"] < FRESH:
            return last["ok"], last["text"]
    try:
        ok, text = True, f"Signed in as {check(project, service, value)}."
    except ValueError as error:
        ok, text = False, str(error)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        put_setting(db, KEY + "_seen", {**setting(db, KEY + "_seen", {}), project + service: {"ok": ok, "text": text, "at": time.time(), "mark": mark,
                                                                                         "wanted": expected(db, project, service)}})
    return ok, text


def header(value):
    return "Authorization: Basic " + base64.b64encode(f"x-access-token:{value}".encode()).decode()


def github(value):
    """For gh, and for git also where a repository's address is an SSH one: that would use the Mac's key, whoever's it is."""
    config = [("http.https://github.com/.extraheader", header(value)), *(("url.https://github.com/.insteadOf", address) for address in ("git@github.com:", "ssh://git@github.com/"))]
    return {"GH_TOKEN": value, "GIT_CONFIG_COUNT": str(len(config)),
            **{f"GIT_CONFIG_{kind}_{n}": pair[part] for n, pair in enumerate(config) for part, kind in enumerate(("KEY", "VALUE"))}}


def environment(project, command):
    """For the owner's and Claude's own terminal commands: the logins of this project, when the command uses that service."""
    result = {}
    for service, (_, name, _, pattern) in SERVICES.items():
        value = token(project, service) if pattern.search(command) else None
        if not value:
            continue
        check(project, service, value)
        result.update(github(value) if service == "github" else {name: value})
    return result


def push(project, place, branch):
    """Push one adm/ branch to the project's own repository. The token stays in a private file, and the job's Git settings are not used."""
    import adm_full
    if not isinstance(branch, str) or not BRANCH.fullmatch(branch) or branch.endswith(".lock") or ".." in branch:
        raise ValueError("A job pushes only branches named adm/<name>.")
    with database() as db:
        address = project_row(db, project)["repo"].removesuffix(".git")
        places = [*adm_full.folders(db, project), *adm_full.own(project)]
    if not REPOSITORY.fullmatch(address):
        raise ValueError("This project has no GitHub repository. The branch stays on this Mac, and the owner finds it there.")
    path = pathlib.Path(place).expanduser().resolve()
    import adm_autopilot as autopilot
    job = autopilot.working()
    if not any(host.within(path, item) for item in [*places, *([pathlib.Path(job["folder"]).resolve()] if job else [])]):
        raise ValueError("Push from this project's checkout or from the job's folder.")
    value = token(project, "github")
    if not value:
        raise ValueError("This project has no GitHub login. The owner can choose one on the Accounts page, GitHub accounts.")
    name = check(project, "github", value)
    commit = adm_full.git(path, "rev-parse", "--verify", f"refs/heads/{branch}^{{commit}}")
    common = adm_full.git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if commit.returncode or common.returncode:
        raise ValueError(f"There is no branch {branch} in {path}.")
    commit = commit.stdout.decode().strip()
    (ROOT / "tmp").mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp") as folder:
        clean, settings = pathlib.Path(folder) / "clean.git", pathlib.Path(folder) / "settings"
        settings.touch(mode=0o600)
        settings.write_text(f'[http "https://github.com/"]\n\textraheader = "{header(value)}"\n')
        env = {**{key: item for key, item in host.environment().items() if not key.startswith("GIT_")}, "GIT_CONFIG_GLOBAL": str(settings), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_TERMINAL_PROMPT": "0", "HOME": folder}
        run = lambda *words: adm_full.subprocess.run(["git", *words], env=env, cwd=folder, stdin=adm_full.subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=600)
        run("init", "-q", "--bare", str(clean))
        (clean / "objects/info/alternates").write_text(common.stdout.decode().strip() + "/objects\n", newline="\n")  # Git takes the \\r of Windows as part of the name.
        done = run("-C", str(clean), "push", address + ".git", f"{commit}:refs/heads/{branch}")
    host.audit(project, "job_push", branch=branch, commit=commit, account=name, exit=done.returncode)
    if done.returncode:
        raise ValueError("GitHub did not accept the push: " + host.redact(done.stderr.replace(value, "[REDACTED]"))[-400:])
    return {"pushed": branch, "commit": commit, "repository": address, "account": name}
