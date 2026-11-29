"""Local-only dedicated Google test account vault.

Passwords are separate Keychain entries, never build credentials, job inputs,
SQLite values or MCP results. The operator performs Google authentication.
"""
import re
import subprocess
import time
import uuid

import adm_keychain as keychain
from adm_store import database, project_row, setting, put_setting

ROLES = ("client", "tasker")
ID = re.compile(r"[a-f0-9]{32}")
EMAIL = re.compile(r"[^\s@\x00-\x1f]{1,128}@[^\s@\x00-\x1f]{1,125}\.[^\s@\x00-\x1f]{1,63}")

def store_key(project):
    return "test_accounts:" + project

def scope(project):
    # Distinct from the build credential namespace and absent from credentials table.
    return "test-account:" + project

def state(db, project):
    project_row(db, project)
    return setting(db, store_key(project), {"accounts": {}, "assignments": {}})

def public(value):
    return {"accounts": list(value["accounts"].values()), "assignments": value["assignments"]}

def require_idle(db, project):
    if setting(db, "self_update_pending", None) or db.execute(
        "SELECT 1 FROM jobs WHERE project=? AND kind='device_lab' AND state IN ('queued','running')", (project,)
    ).fetchone():
        raise ValueError("Finish the active Device Lab run or ADM update first.")

def reset_identity(db, project, roles):
    identities = setting(db, "device_lab_identities:" + project, {})
    for role in roles:
        identities.pop(role, None)
    put_setting(db, "device_lab_identities:" + project, identities)

def find(value, account):
    if not isinstance(account, str) or not ID.fullmatch(account) or account not in value["accounts"]:
        raise ValueError("Test account not found in this project.")
    return value["accounts"][account]

def field(value, limit):
    return isinstance(value, str) and 1 <= len(value) <= limit and not any(ord(c) < 32 or ord(c) == 127 for c in value)

def run(project, operation, data):
    with database() as db:
        if operation != "list":
            db.execute("BEGIN IMMEDIATE")
        value = state(db, project)
        if operation == "list":
            return public(value)
        require_idle(db, project)
        account = data.get("account")
        if operation == "save":
            label, email, password = data.get("label"), data.get("email"), data.get("password")
            if not field(label, 80) or not label.strip() or not isinstance(email, str) or len(email) > 254 or not EMAIL.fullmatch(email):
                raise ValueError("Enter a short label and a valid test email.")
            email = email.strip()
            if password is not None and not field(password, 1024):
                raise ValueError("Enter a valid password, or leave it unchanged when editing.")
            old = find(value, account) if account is not None else None
            if old is None and (password is None or len(value["accounts"]) >= 100):
                raise ValueError("A password is required for new accounts; maximum 100 test accounts per project.")
            if any(row["email"].casefold() == email.casefold() and row["id"] != account for row in value["accounts"].values()):
                raise ValueError("That test email is already saved.")
            if old and old["email"].casefold() != email.casefold() and password is None:
                raise ValueError("Provide the password when changing the email.")
            account = account or uuid.uuid4().hex
            if password is not None:
                keychain.change(scope(project), account, password)
            value["accounts"][account] = {"id": account, "label": label.strip(), "email": email,
                                          "updated": time.time()}
            if old and (old["email"] != email or password is not None):
                reset_identity(db, project, [r for r,a in value["assignments"].items() if a == account])
        elif operation == "delete":
            find(value, account)
            keychain.change(scope(project), account, None)
            del value["accounts"][account]
            affected = [r for r,a in value["assignments"].items() if a == account]
            for role in affected:
                del value["assignments"][role]
            reset_identity(db, project, affected)
        elif operation == "assign":
            role = data.get("role")
            if role not in ROLES:
                raise ValueError("Choose Client or Tasker.")
            if account is not None:
                find(value, account)
                pair = setting(db, "device_lab:" + project, None)
                if not pair or role not in pair:
                    raise ValueError("Save the device pair first.")
                if any(r != role and a == account for r,a in value["assignments"].items()):
                    raise ValueError("Use a different test account for each device.")
            if value["assignments"].get(role) != account:
                reset_identity(db, project, [role])
                if account is None:
                    value["assignments"].pop(role, None)
                else:
                    value["assignments"][role] = account
        elif operation == "copy":
            row = find(value, account)
            if data.get("approved") is not True:
                raise ValueError("Explicit local clipboard approval is required.")
            if data.get("field") == "email":
                secret = row["email"]
            elif data.get("field") == "password":
                secret = keychain.get(scope(project), account)
            else:
                raise ValueError("Select email or password.")
            # Send to stdin, never argv, shell, environment, logs, or webview.
            try:
                result = subprocess.run(["/usr/bin/pbcopy"], input=secret.encode("utf-8"),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                raise ValueError("Local macOS clipboard unavailable.")
            if result.returncode:
                raise ValueError("Could not copy to the local clipboard.")
            return True
        else:
            raise ValueError("Unknown test account operation.")
        put_setting(db, store_key(project), value)
        return public(value)
