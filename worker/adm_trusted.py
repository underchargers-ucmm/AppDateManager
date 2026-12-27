"""What the owner opens for Trusted Agent Mode besides its switch (adm_policy.ALL): folders where agents may clean up for good, and folders
whose projects they may register. The owner sets both in ADM. No tool can."""
import contextlib
import hashlib
import json
import os
import pathlib
import re
import shutil
import time

import adm_host as host
import adm_policy as policy
import adm_resources as resources
import adm_storage as storage
from adm_store import ROOT, database, put_setting, setting

KEY = "trusted_folders"
KINDS = ("cleanup", "projects")
CODE = (".js", ".ts", ".tsx", ".jsx", ".mjs", ".md", ".py", ".h", ".m", ".class", ".java", ".kt", ".swift")
LISTED = 300


def folders(kind):
    with database() as db:
        return [pathlib.Path(item) for item in setting(db, KEY, {}).get(kind, [])]


def status():
    with database() as db:
        saved = setting(db, KEY, {})
        return {"on": policy.all_on(db), **{kind: saved.get(kind, []) for kind in KINDS}, "always_cleanable": [str(path) for path in caches()]}


def configure(kind, chosen, confirmed):
    """Local owner only."""
    if confirmed is not True or kind not in KINDS or not isinstance(chosen, list) or len(chosen) > 20:
        raise ValueError("Confirm the folders in ADM.")
    found = []
    for item in chosen:
        path = host.resolve(item, must_exist=True)
        if not path.is_dir() or path.resolve() != path:
            raise ValueError(f"{path} is not a folder, or it is a link.")
        if path == host.HOME or path in host.HOME.parents or kind == "cleanup" and host.protected_root(path):
            raise ValueError(f"{path} is too wide. Choose a folder inside it.")
        found.append(str(path))
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        put_setting(db, KEY, {**setting(db, KEY, {}), kind: sorted(set(found))})
    host.audit("owner", "trusted_folders", kind=kind, folders=", ".join(sorted(set(found))))
    return status()


def inside(path, places):
    """Strictly inside: the folder itself stays. A folder that is now a link, or behind one, counts for nothing."""
    return next((place for place in places if place.is_dir() and place.resolve() == place and path != place and path.parent.resolve().is_relative_to(place)), None)


def permanent(project, value):
    import adm_always
    import adm_sandbox
    path = host.resolve(value, must_exist=True)
    temporary = [pathlib.Path(os.path.realpath(place)) for place in adm_sandbox.TEMPORARY]
    if inside(path, [*caches(), *folders("cleanup"), *temporary]):
        return True
    top = adm_always.folders(project, "", path if path.is_dir() else path.parent)
    return bool(top) and path not in top


# ---- cleaning up ----


def caches():
    return [path for _, group, path in resources.places() if group == "regenerable" and path.is_dir() and not host.within(path, ROOT)]


def ours():
    """Of ADM's own list: older builds and folders of ended chats. Backups and copies of ADM stay with the owner."""
    return {item["path"]: item for item in storage.surplus()["items"] if item["artifact"] or item["why"].startswith("Work folder of an ended chat")}


def listing():
    """What an agent may remove now. It removes nothing."""
    found = [{"path": item["path"], "bytes": item["bytes"], "why": item["why"]} for item in ours().values()]
    for place, why in [*((path, "Can be downloaded or built again") for path in caches()), *((path, "In a folder that the owner opened for cleaning up") for path in folders("cleanup"))]:
        with contextlib.suppress(OSError):
            found += [{"path": str(path), "bytes": None, "why": why} for path in sorted(place.iterdir()) if inside(path, [place])]
    found, more = found[:LISTED], max(0, len(found) - LISTED)
    until = time.monotonic() + 40
    for item in found:
        if item["bytes"] is None and time.monotonic() < until:
            item["bytes"] = storage.size(pathlib.Path(item["path"]))
    found.sort(key=lambda item: -(item["bytes"] or 0))
    with database() as db:
        busy = resources.occupied(db)
    projects = {}
    for item in found:
        if item["why"] == "Can be downloaded or built again" and (wait := f"{busy} is running" if busy else held(pathlib.Path(item["path"]))):
            item["wait"] = wait
        if ": older build" in item["why"]:
            name = item["why"].split(": older build")[0]
            projects[name] = projects.get(name, 0) + (item["bytes"] or 0)
    return {"older_builds_by_project": projects, "items": found, "not_shown": more, "bytes": sum(item["bytes"] or 0 for item in found), "free_bytes": shutil.disk_usage(host.HOME).free,
            "next": "Remove with the exact paths. Only what is in this list, or deeper in the same folders, can go."}


def private(path):
    """The first key or sign-in file in a folder. Those are never cleaned up."""
    if path.is_symlink() or path.is_file():
        return None  # host.resolve() has judged the name itself.
    from adm_sources import ENV_TEMPLATES
    until = time.monotonic() + 30
    for here, names, files in os.walk(path):
        names[:] = [name for name in names if name not in (".git", "node_modules")]
        if time.monotonic() > until:
            raise ValueError("it is too large to check for key files. Choose a smaller folder")
        for name in files:
            if (host.PRIVATE_FILE.search(name) or host.PRIVATE_NAMES.search("/" + name) or name.startswith(".env") and name not in ENV_TEMPLATES) and not name.endswith(CODE):
                return pathlib.Path(here) / name
    return None


# These wait for the next build with files of the cache open. Without those files that build fails, so the cache stays until they end by themselves.
HOLDERS = ((".gradle", re.compile(r"org\.gradle\.launcher\.daemon"), "a Gradle daemon still uses it, maybe of another project. It ends by itself after 3 hours without a build"),
           ("DerivedData", re.compile(r"(?:^|/)(?:Xcode|xcodebuild|XCBBuildService|SWBBuildService)\b"), "Xcode is open and uses it"))


def held(path):
    running = None
    for folder, program, why in HOLDERS:
        if folder in path.parts:
            running = running or resources.processes().splitlines()
            if any(program.search(line) for line in running):
                return why
    return None


def check(value, known, busy):
    """The path when it may go now. Otherwise the reason."""
    import adm_full
    if value in known:
        return pathlib.Path(value)
    path = host.resolve(value, must_exist=True)
    cache = inside(path, caches())
    if not cache and not inside(path, folders("cleanup")):
        raise ValueError("it is in no folder that the owner opened for cleaning up")
    if busy and cache:
        raise ValueError(f"{busy} is running and may use this cache. Try again when it is done")
    if cache and (user := held(path)):
        raise ValueError(user)
    if path.is_symlink():
        return path  # Only the link goes.
    if not cache:
        if key := private(path):
            raise ValueError(f"it holds a key or sign-in file: {key.name}")
        adm_full.loss(str(path))  # Refuses unsaved work.
    return path


def remove(project, paths, permanent, by):
    """One receipt for everything. What cannot go is left, with the reason."""
    if not isinstance(paths, list) or not 1 <= len(paths) <= 100 or any(not isinstance(item, str) for item in paths) or type(permanent) is not bool:
        raise ValueError("Give 1 to 100 exact paths from the list.")
    with database() as db:
        busy = resources.occupied(db)
    known, before = ours(), shutil.disk_usage(host.HOME).free
    removed, kept = [], []
    for value in dict.fromkeys(paths):
        try:
            path = check(value, known, busy)
            size, trash = storage.size(path) if not path.is_symlink() else 0, None
            if value in known:  # ADM's own records name these, so the Trash would not bring them back whole.
                if problems := storage.drop([known[value]], by)[1]:
                    raise ValueError(problems[0])
            elif permanent:
                storage.erase(path)
            else:
                trash = str(host.discard(path, keep=True))
            removed.append({"path": value, "bytes": size, "trash": trash, "permanent": trash is None})
        except (OSError, ValueError) as error:
            kept.append({"path": value, "why": str(error)})
    after = shutil.disk_usage(host.HOME).free
    receipt = {"at": time.time(), "by": by, "removed": removed, "kept": kept, "bytes": sum(item["bytes"] for item in removed), "free_before": before, "free_after": after}
    receipt["id"] = hashlib.sha256(json.dumps(receipt, sort_keys=True).encode()).hexdigest()[:12]
    host.audit(project, "clean_up", receipt=receipt["id"], by=by, removed=[item["path"] for item in removed], bytes=receipt["bytes"], permanent=permanent)
    if not permanent and any(item["trash"] for item in removed):
        receipt["next"] = "These are in the Trash of this Mac, so the space comes back when the Trash is emptied. Move them back from there to undo it."
    return receipt
