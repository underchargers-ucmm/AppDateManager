"""Owner decisions through ADM Cloud. Off until the owner turns it on, on an account with a second factor.

The Mac publishes a request and reads the answer. The server accepts an answer only from a session that passed MFA,
and this Mac's session never has, so an agent that reached the cloud token still could not decide.
"""
import re
import time

import adm_cloud as cloud
import adm_owner_channel as owner
import adm_policy as policy
import adm_settings_review as review
from adm_store import database, put_setting, setting

KEY = "remote_approvals"
CHANNEL = "adm_cloud"
PAGE = re.compile(r"https://[A-Za-z0-9.-]+(?:/[A-Za-z0-9._~/-]*)?")


def rpc(name, payload=None):
    with database() as db:
        account = cloud.active(db)
    return cloud.request("/rest/v1/rpc/adm_approval_" + name, payload or {}, cloud.token(account))


def status():
    with database() as db:
        saved = setting(db, KEY, None) or {}
        signed_in = bool(setting(db, "cloud_owner", None))
    return {"enabled": saved.get("enabled", False), "page": saved.get("page"), "signed_in": signed_in, "last_error": saved.get("error")}


def configure(enabled, page, confirmed):
    """Local owner only."""
    if confirmed is not True or type(enabled) is not bool or page not in (None, "") and not PAGE.fullmatch(str(page)):
        raise ValueError("Confirm remote approvals locally and use the https address of your approval page.")
    if enabled and rpc("ready") is not True:
        raise ValueError("Add a second factor to your ADM Cloud account first. Decisions need it.")
    with database() as db:
        with_account = cloud.active(db) if enabled else None
        put_setting(db, KEY, {"enabled": enabled, "page": page or None, "account": with_account, "published": {}, "error": None})
    return status()


def page():
    with database() as db:
        saved = setting(db, KEY, None) or {}
    return saved.get("page") if saved.get("enabled") else None


def decide(kind, ident, digest, choice):
    if kind == "settings":
        return review.decide(ident, digest, {"apply": True, "reject": False}[choice], channel=CHANNEL)
    return policy.decide(ident, digest, choice, CHANNEL)


def tick():
    """Publish what waits, apply decisions, close what is settled. No request unless something is open."""
    with database() as db:
        saved = setting(db, KEY, None)
        if not saved or not saved["enabled"] or setting(db, "cloud_owner", None) != saved["account"]:
            return False
    published = saved["published"]
    waiting = {ident: (kind, text, choices) for kind, ident, text, choices, _ in owner.pending(CHANNEL)}
    if not published and not waiting:
        return False
    for ident, (kind, text, choices) in waiting.items():
        if ident in published or not choices:
            continue
        row = (review.listing(ident=ident) if kind == "settings" else policy.requests(ident))[0]
        rpc("publish", {"p_id": ident, "p_digest": row["review_digest"], "p_body": text, "p_choices": choices,
                        "p_expires": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(row["expires"]))})
        published[ident] = {"kind": kind, "digest": row["review_digest"]}
        remember(saved, published)
    if published:
        for answer in rpc("decisions"):
            item = published.get(answer["id"])
            if not item or answer["digest"] != item["digest"]:
                continue
            try:
                decide(item["kind"], answer["id"], item["digest"], answer["choice"])
            except (ValueError, KeyError) as error:  # Stale or already decided on the Mac: report it, change nothing.
                item["note"] = str(error) if isinstance(error, ValueError) else "Unsupported decision."
    for ident, item in list(published.items()):
        result = owner.outcome(item["kind"], ident) or item.get("note")
        if result:
            rpc("close", {"p_id": ident, "p_outcome": result[:300]})
            del published[ident]
            remember(saved, published)
    return True


def remember(saved, published, error=None):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        now = setting(db, KEY, None)
        if now and now["enabled"] and now["account"] == saved["account"]:
            put_setting(db, KEY, {**now, "published": published, "error": error})


def loop(stop):
    delay = 4
    while not stop.wait(delay):
        error = None
        try:
            tick()
            delay = 4
        except Exception as problem:  # The local queue and local approvals continue without the cloud.
            delay = min(300, delay * 2)
            error = str(problem) if type(problem) is ValueError else "Remote approvals stopped unexpectedly."
        try:
            with database() as db:
                saved = setting(db, KEY, None)
            if saved and saved.get("error") != error:
                remember(saved, saved["published"], error)
        except Exception:
            continue
