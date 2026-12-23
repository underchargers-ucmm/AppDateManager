"""Owner decisions from a private Telegram chat paired on the Mac. Off until the owner links a bot.

The worker calls out to Telegram, so nothing listens for incoming connections. Telegram identifies the sender;
ADM accepts only the paired account, in the paired private chat, on the exact message it sent for one request.
Requests that must be decided on the Mac are announced here without details or buttons.
"""
import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.request

import adm_keychain as keychain
import adm_policy as policy
import adm_settings_review as review
from adm_cloud import NoRedirect
from adm_store import database, put_setting, setting

API = "https://api.telegram.org"
KEY = "owner_channel"
ACCOUNT = ("adm-owner-channel", "telegram")
TOKEN = re.compile(r"[0-9]{6,12}:[A-Za-z0-9_-]{30,64}")
PAIR_WITHIN, TEXT_LIMIT, KEEP = 600, 3900, 100
LABELS = {"once": "Allow once", "session": "Allow this session", "project": "Always allow in project", "window": "Allow for 1 hour", "reject": "Reject",
          "apply": "Apply"}


def api(token, method, payload, wait=0):
    request = urllib.request.Request(f"{API}/bot{token}/{method}", json.dumps(payload).encode(),
                                     {"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=wait + 10) as reply:
            body = json.loads(reply.read(4 * 1024 * 1024))
        if body.get("ok") is not True:
            raise ValueError
        return body["result"]
    except urllib.error.HTTPError as error:  # Never surface the URL: it contains the token.
        raise ValueError(f"Telegram refused the request (HTTP {error.code}). Check the bot token.") from None
    except (OSError, ValueError, KeyError):
        raise ValueError("Telegram is unavailable. Requests stay pending and can be decided on the Mac.") from None


def update(link, change):
    """Apply a change only while the same link is active, so a poll in flight cannot undo a relink or unlink."""
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = setting(db, KEY, None)
        if not saved or saved["link"] != link:
            return False
        change(saved)
        put_setting(db, KEY, saved)
        return True


def status():
    with database() as db:
        saved = setting(db, KEY, None)
    if not saved:
        return {"state": "off"}
    state = "connected" if saved["owner"] else "waiting_for_owner" if saved["pair_by"] > time.time() else "pairing_expired"
    return {"state": state, "bot": saved["bot"], "linked": saved["linked"], "last_error": saved["error"]}


def link(token, confirmed):
    """Local owner only. Returns the one-time pairing code, which is stored only as a hash."""
    if confirmed is not True or not isinstance(token, str) or not TOKEN.fullmatch(token):
        raise ValueError("Paste the bot token from BotFather and confirm it locally.")
    bot = api(token, "getMe", {})
    if not bot.get("is_bot") or not re.fullmatch(r"[A-Za-z0-9_]{3,64}", str(bot.get("username"))):
        raise ValueError("Telegram did not return a bot for this token.")
    code = secrets.token_hex(16)
    keychain.change(*ACCOUNT, token)
    with database() as db:
        put_setting(db, KEY, {"link": secrets.token_hex(8), "bot": bot["username"], "code": hashlib.sha256(code.encode()).hexdigest(),
                              "pair_by": time.time() + PAIR_WITHIN, "owner": None, "linked": None, "offset": 0, "sent": {}, "error": None})
    return {"code": code, "bot": bot["username"], "url": f"https://t.me/{bot['username']}?start={code}", "expires": time.time() + PAIR_WITHIN}


def unlink(confirmed):
    if confirmed is not True:
        raise ValueError("Confirm disconnecting the owner channel locally.")
    with database() as db:
        put_setting(db, KEY, None)
    keychain.change(*ACCOUNT)
    return status()


# ---- what the owner sees ----

def pending(channel="telegram"):
    """Open requests as (kind, id, text, choices). Text without choices means: decide on the Mac."""
    for row in policy.requests():
        if row["state"] == "pending":
            offered = policy.choices(row, channel)
            yield "call", row["id"], describe(row) if offered else None, offered, f"{row['project_name']}: {policy.named(row['operation'])}"
    for row in review.listing():
        if row["state"] == "pending":
            text = None
            if row["chat_eligible"]:
                try:
                    text = review.chat_prompt(row)
                except ValueError:
                    pass
            text = text if text and len(text) <= TEXT_LIMIT else None
            yield "settings", row["id"], text, ["apply", "reject"] if text else [], "ADM settings: " + policy.named(row["kind"])


def plain(value):
    """One line per value, so text an agent chose cannot imitate the lines ADM writes."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if text.isprintable() else json.dumps(text, ensure_ascii=False)


def describe(row):
    lines = [f"{row['project_name']}: {policy.named(row['operation'])}", "", row["proposed"]]
    if row["arguments"]:
        lines += [f"Tool: {row['tool']}", *(f"{plain(name)}: {plain(value)}" for name, value in row["arguments"].items())]
    if row["reason"]:
        lines.append(f"Agent's reason: {plain(row['reason'])}")
    lines += ["", f"Agent: {row['agent']} (client calls itself {plain(row['client'])})", f"Now: {row['current']}", f"Effect: {row['consequence']}",
              f"Risk: {row['risk']}. Suggested: {LABELS[row['recommendation']]}.", f"Undo: {row['recovery']}",
              f"Expires {time.strftime('%d %b %H:%M', time.localtime(row['expires']))} · Request {row['id'][:8]}"]
    return "\n".join(lines)


def outcome(kind, ident):
    if kind == "settings":
        row = next(iter(review.listing(ident=ident)), None)
        return {None: "No longer available.", "pending": None, "applied": "Applied.", "rejected": "Rejected. Nothing changed."}.get(
            row and row["state"], "Expired. Nothing changed.")
    row = next(iter(policy.requests(ident)), None)
    if row is None:
        return "No longer available."
    if row["state"] == "pending":
        return None
    if row["state"] == "rejected":
        return "Rejected. Nothing ran."
    if row["state"] in ("expired", "void"):
        return "Expired. Nothing ran."
    return {"once": "Allowed once.", "session": "Allowed for this session.", "window": "Allowed for 1 hour.", "project": "Always allowed in this project."}[row["choice"]]


# ---- polling ----

def pair(saved, message):
    sender, chat, text = message.get("from") or {}, message.get("chat") or {}, message.get("text")
    if (saved["owner"] is None and saved["pair_by"] > time.time() and isinstance(text, str) and text.startswith("/start ")
            and not sender.get("is_bot") and chat.get("type") == "private" and chat.get("id") == sender.get("id")
            and type(sender.get("id")) is int
            and secrets.compare_digest(hashlib.sha256(text[7:].strip().encode()).hexdigest(), saved["code"])):
        return update(saved["link"], lambda now: now.update(owner=sender["id"], linked=time.time(), code="")) and sender["id"]


def press(saved, query):
    """Return the reply to show, or None for anything that is not the owner pressing a live ADM button."""
    message = query.get("message") or {}
    nonce, _, choice = str(query.get("data")).partition(":")
    item = saved["sent"].get(nonce)
    if (not item or item["closed"] or (query.get("from") or {}).get("id") != saved["owner"]
            or (message.get("chat") or {}).get("id") != saved["owner"] or message.get("message_id") != item["message"]
            or choice not in item["choices"]):
        return None
    try:
        if item["kind"] == "settings":
            review.decide(item["request"], item["digest"], choice == "apply", channel="telegram")
        else:
            policy.decide(item["request"], item["digest"], choice, "telegram")
    except ValueError as error:
        return str(error)
    return outcome(item["kind"], item["request"])


def announce(token, saved):
    known = {item["request"] for item in saved["sent"].values()}
    for kind, ident, text, offered, title in pending():
        if ident in known:
            continue
        rows = review.listing(ident=ident) if kind == "settings" else policy.requests(ident)
        nonce = secrets.token_hex(16)
        body = {"chat_id": saved["owner"], "text": text if offered and len(text) <= TEXT_LIMIT else f"{title}\n\nReview this request on the Mac."}
        if offered and len(text) <= TEXT_LIMIT:
            body["reply_markup"] = {"inline_keyboard": [[{"text": LABELS[c], "callback_data": f"{nonce}:{c}"}] for c in offered]}
        else:
            offered = []
        sent = api(token, "sendMessage", body)
        item = {"request": ident, "kind": kind, "digest": rows[0]["review_digest"], "message": sent["message_id"],
                "choices": offered, "text": body["text"], "closed": False}
        if not update(saved["link"], lambda now: now["sent"].update({nonce: item})):
            return


def close(token, saved):
    for nonce, item in saved["sent"].items():
        if item["closed"] or (result := outcome(item["kind"], item["request"])) is None:
            continue
        # Mark first: a message the owner deleted must not be retried forever.
        update(saved["link"], lambda now: now["sent"][nonce].update(closed=True, text=""))
        api(token, "editMessageText", {"chat_id": saved["owner"], "message_id": item["message"], "text": f"{item['text']}\n\n{result}"[:4096]})
    def trim(now):
        closed = [nonce for nonce, item in now["sent"].items() if item["closed"]]
        for nonce in closed[:max(0, len(closed) - KEEP)]:
            del now["sent"][nonce]
    update(saved["link"], trim)


def load():
    with database() as db:
        return setting(db, KEY, None)


def tick(wait=10):
    """One unit of work. Makes no network request unless pairing is open or something needs the owner."""
    saved = load()
    if not saved or (saved["owner"] is None and saved["pair_by"] <= time.time()):
        return False
    if saved["owner"] and not any(not item["closed"] for item in saved["sent"].values()) and next(pending(), None) is None:
        return False
    token = keychain.get(*ACCOUNT)
    if saved["owner"] is None or any(item["choices"] and not item["closed"] for item in saved["sent"].values()):
        for event in api(token, "getUpdates", {"offset": saved["offset"], "timeout": wait, "limit": 50,
                                               "allowed_updates": ["message", "callback_query"]}, wait):
            if not update(saved["link"], lambda now: now.update(offset=event["update_id"] + 1)):
                return False
            saved = load()
            if "message" in event:
                if owner := pair(saved, event["message"]):
                    api(token, "sendMessage", {"chat_id": owner, "text": "Paired with ADM. Requests that need you will appear here."})
            elif "callback_query" in event:
                reply = press(saved, event["callback_query"])
                api(token, "answerCallbackQuery", {"callback_query_id": event["callback_query"]["id"], "text": (reply or "Not available.")[:200]})
        saved = load()
    if saved and saved["owner"]:
        announce(token, saved)
        if saved := load():
            close(token, saved)
    return True


def loop(stop):
    delay = 2
    while not stop.wait(delay):
        error = None
        try:
            tick()
            delay = 2
        except Exception as problem:  # A channel failure must never stop the queue.
            delay = min(300, delay * 2)
            error = str(problem) if type(problem) is ValueError else "The owner channel stopped unexpectedly."
        try:
            saved = load()
            if saved and saved["error"] != error:
                update(saved["link"], lambda now: now.update(error=error))
        except Exception:
            continue
