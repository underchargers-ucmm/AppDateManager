"""Named browser profiles. Each is its own Chrome profile: sign-ins, cookies, extensions and downloads never mix.

Every project starts with one profile, under the project's own number, so a browser from before this module stays as it was.
The owner adds any number of others, links them to a project, says who may use them and which GitHub and Supabase account belongs there.
"""
import re
import shutil
import time
import uuid

import adm_host as host
from adm_store import ROOT, database, project_row, put_setting, setting

KEY = "browser_profiles"
WHO = ("owner", "claude", "agents")  # Only the owner, Claude too, or every connected AI. The owner still hands over each time.
SERVICES = {"github": "GitHub", "supabase": "Supabase"}
NAME = re.compile(r"[^\x00-\x1f/\\:]{1,40}")


def load(db):
    return {"revision": 0, "items": {}, "chosen": {}, **setting(db, KEY, {})}


def row(db, ident):
    saved = load(db)["items"].get(ident)
    if saved is None:
        try:
            project = project_row(db, ident)
        except ValueError:
            raise ValueError("This browser profile no longer exists") from None
        saved = {"name": project["name"], "project": ident, "who": "agents", "expected": {}, "seen": {}}
    return {"id": ident, **saved}


def get(ident):
    with database() as db:
        return row(db, ident)


def brief(ident):
    item = get(ident)
    return {**{k: item[k] for k in ("id", "name", "project", "who")}, "accounts": accounts(item)}


def chosen(project):
    """The profile this project uses. Its own first one, unless the owner chose another."""
    with database() as db:
        project_row(db, project)
        ident = load(db)["chosen"].get(project, project)
        try:
            return ident if row(db, ident)["project"] == project else project
        except ValueError:
            return project


def every():
    with database() as db:
        saved = load(db)
        projects = [found["id"] for found in db.execute("SELECT id FROM projects")]
        idents = [*projects, *(ident for ident in saved["items"] if ident not in projects)]
        rows = [row(db, ident) for ident in idents]
    now = {project: chosen(project) for project in projects}
    return {"revision": saved["revision"], "profiles": sorted([{**item, "first": item["id"] in projects, "in_use": now.get(item["project"]) == item["id"],
                                                               "downloads": str(downloads(item, False)), "accounts": accounts(item)} for item in rows], key=lambda item: item["name"].lower())}


def for_agent(project, app, name=None):
    """The profile an AI may use for this project. Never a personal one, or one of another project."""
    with database() as db:
        project_row(db, project)
        rows = [row(db, ident) for ident in {project, *load(db)["items"]}]
    open_ = [item for item in rows if item["project"] == project and (item["who"] == "agents" or item["who"] == "claude" and app == "claude")]
    if name is None:
        ident = chosen(project)
        found = next((item for item in open_ if item["id"] == ident), None)
    else:
        found = next((item for item in open_ if item["name"].casefold() == str(name).casefold()), None)
    if found is None:
        names = ", ".join(sorted(item["name"] for item in open_)) or "none"
        raise ValueError(f"The owner did not open this browser profile to you. Profiles you can name for this project: {names}.")
    return found["id"]


def change(revision, work):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        value = load(db)
        if revision is not None and value["revision"] != revision:
            raise ValueError("The browser profiles changed. Reload them before saving.")
        result = work(db, value)
        put_setting(db, KEY, {**value, "revision": value["revision"] + (revision is not None)})
    return result


def save(ident, fields, revision):
    """Add a profile (ident None) or change one."""
    if not isinstance(fields, dict) or set(fields) != {"name", "project", "who", "expected"} or type(revision) is not int:
        raise ValueError("Fill in the browser profile")
    name = " ".join(str(fields["name"]).split())
    expected = {service: str(value).strip() for service, value in dict(fields["expected"]).items() if str(value).strip()}
    if not NAME.fullmatch(name) or name.startswith("."):
        raise ValueError("Name the profile in up to 40 characters, without / \\ or :")
    if fields["who"] not in WHO or not set(expected) <= set(SERVICES) or any(len(value) > 120 or re.search(r"\s", value) for value in expected.values()):
        raise ValueError("Choose who may use this profile, and name accounts without spaces")
    if fields["project"] is None and fields["who"] != "owner":
        raise ValueError("Link the profile to a project before an AI may use it")

    def work(db, value):
        if fields["project"] is not None:
            project_row(db, fields["project"])
        now = row(db, ident) if ident else {"id": uuid.uuid4().hex, "seen": {}, "created": time.time()}
        projects = {found["id"] for found in db.execute("SELECT id FROM projects")}
        if ident in projects and fields["project"] != ident:
            raise ValueError("A project's first profile stays with its project")
        if any(row(db, other)["name"].casefold() == name.casefold() for other in {*value["items"], *projects} - {now["id"]}):
            raise ValueError("Another profile has this name")
        now["folder"] = now.get("folder") or place(value, now["id"], name)
        value["items"][now["id"]] = {k: v for k, v in {**now, "name": name, "project": fields["project"], "who": fields["who"], "expected": expected}.items() if k != "id"}
        return now["id"]
    saved = change(revision, work)
    host.audit(fields["project"] or "owner", "browser_profile", profile=name, who=fields["who"], accounts=", ".join(f"{k}: {v}" for k, v in expected.items()))
    return {**every(), "saved": saved}


def choose(project, ident, revision):
    def work(db, value):
        if row(db, ident)["project"] != project:
            raise ValueError("Link this profile to the project first")
        value["chosen"][project] = ident
    change(revision, work)
    return every()


def remove(ident, revision, confirmed):
    """Deletes the sign-ins too, so the browser must be closed. A project's first profile stays."""
    if confirmed is not True:
        raise ValueError("Confirm deleting this browser profile")
    path = ROOT / "browser-workspace" / ident

    def work(db, value):
        if ident not in value["items"] or any(found["id"] == ident for found in db.execute("SELECT id FROM projects")):
            raise ValueError("Only a profile you added can be deleted")
        del value["items"][ident]
        value["chosen"] = {project: item for project, item in value["chosen"].items() if item != ident}
        if path.resolve() == path and path.exists():
            path.rename(path.with_name(ident + ".deleted"))
    change(revision, work)
    shutil.rmtree(path.with_name(ident + ".deleted"), ignore_errors=True)
    host.audit("owner", "browser_profile_deleted", profile=ident)
    return every()


# ---- downloads ----


def place(value, ident, name):
    """One folder per profile, fixed when the profile is made, so a new name does not split the downloads."""
    plain = re.sub(r"[^\w .()-]", "", name).strip(" .") or "Profile"
    used = {str(item.get("folder", "")).casefold() for other, item in value["items"].items() if other != ident}
    return plain if plain.casefold() not in used else f"{plain} {ident[:4]}"


def downloads(item, make=True):
    """In the home folder itself: macOS asks for a permission before a program may use Downloads."""
    if make and not item.get("folder"):
        def work(db, value):
            now = row(db, item["id"])
            now["folder"] = now.get("folder") or place(value, now["id"], now["name"])
            value["items"][now["id"]] = {k: v for k, v in now.items() if k != "id"}
            return now["folder"]
        item = {**item, "folder": change(None, work)}
    path = host.HOME / "ADM Downloads" / (item.get("folder") or place({"items": {}}, item["id"], item["name"]))
    if make:
        path.mkdir(parents=True, exist_ok=True)
        if path.resolve() != path:
            raise ValueError("The download folder is a link")
    return path


# ---- accounts ----


def saw(ident, service, account):
    """What the browser is signed in to now. None means signed out."""
    def work(db, value):
        now = row(db, ident)
        now["seen"] = {**now["seen"], service: {"account": account, "at": time.time()}}
        value["items"][ident] = {k: v for k, v in now.items() if k != "id"}
    change(None, work)


def accounts(item):
    """For each service: the account in use, the one the owner chose, and whether they differ."""
    found = {}
    for service, title in SERVICES.items():
        seen, wanted = item["seen"].get(service, {}), item["expected"].get(service)
        active = seen.get("account")
        found[service] = {"title": title, "active": active, "at": seen.get("at"), "expected": wanted,
                          "wrong": bool(active and wanted and active.casefold() != wanted.casefold())}
    return found
