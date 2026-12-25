"""What the next AI session needs to continue: a reviewed note, plus live facts ADM already knows."""
import time

import adm_policy as policy
from adm_files import PRIVATE_TEXT
from adm_store import ACTIVE, SHA, database, project_row, put_setting, setting

LISTS = ("done", "remaining", "defects", "decisions", "deferred")
KEEP, RECENT = 10, 15 * 60
_noted = {}


def note_activity(project, actor, session, client, tool):
    """Remember who is working where. One write per connection and project every 20 seconds is enough."""
    now, key = time.time(), (project, session)
    if now - _noted.get(key, 0) < 20:
        return
    _noted[key] = now
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        active = {name: row for name, row in setting(db, "agent_activity:" + project, {}).items() if now - row["at"] < RECENT}
        active[session] = {"at": now, "agent": policy.agent_of(actor), "client": client, "tool": tool}
        put_setting(db, "agent_activity:" + project, active)


def save(project, actor, client, expected, sha, summary, lists):
    text = [summary, *(item for name in LISTS for item in lists[name])]
    if any(not isinstance(item, str) for item in text) or len(summary) > 4000 or any(len(item) > 500 for item in text[1:]):
        raise ValueError("Use a summary of up to 4000 characters and items of up to 500.")
    if any(len(lists[name]) > 40 for name in LISTS) or not summary.strip():
        raise ValueError("Write a summary and up to 40 items per list.")
    if any(PRIVATE_TEXT.search(item) for item in text):
        raise ValueError("Remove credentials from the handoff.")
    if sha is not None and not (isinstance(sha, str) and SHA.fullmatch(sha)):
        raise ValueError("Use the full source commit SHA.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        project_row(db, project)
        history = setting(db, "handoff:" + project, [])
        current = history[-1]["revision"] if history else 0
        if expected != current:
            raise ValueError(f"Another session saved handoff revision {current}. Read it, merge your changes and save again.")
        entry = {"revision": current + 1, "at": time.time(), "agent": policy.agent_of(actor), "client": client,
                 "sha": sha, "summary": summary, **lists}
        put_setting(db, "handoff:" + project, [*history, entry][-KEEP:])
    return entry


def read(project, actor, session, client=None):
    """Safe to call first after any disconnect. Everything here survives a restart of the client, tunnel or Mac."""
    import adm_ai_bridge as bridge
    import adm_host
    import adm_team
    with database() as db:
        row = project_row(db, project)
        history = setting(db, "handoff:" + project, [])
        asked = setting(db, "ai_bridge:" + project, None)
        activity = setting(db, "agent_activity:" + project, {})
        jobs = [dict(job) for job in db.execute(f"SELECT id,kind,state,sha,detail FROM jobs WHERE project=? AND state IN {ACTIVE} ORDER BY id", (project,))]
    now = time.time()
    others = [{key: other[key] for key in ("agent", "client", "tool", "at")} for name, other in activity.items()
              if name != session and now - other["at"] < RECENT]
    commands = [{key: job.get(key) for key in ("id", "name", "command", "started", "scoped", "state", "detail")}
                for job in adm_host.jobs(50) if job["project"] == project and job["state"] in adm_host.LIVE]
    mine = [{key: item[key] for key in ("id", "operation", "tool", "state", "expires")} for item in policy.requests(None, actor, project)
            if item["state"] in ("pending", "approved")]
    questions = [{"id": item["request_id"], "state": item["state"]} for item in bridge.status(project)["requests"]
                 if item["state"] in bridge.PENDING] if asked else []
    head = row["remote_sha"]
    latest = history[-1] if history else None
    return {"handoff": latest, "revision": latest["revision"] if latest else 0, "source_head": head,
            "handoff_is_for_older_source": bool(latest and latest["sha"] and head and latest["sha"] != head),
            "team": adm_team.read(project, client), "jobs": jobs, "commands": commands, "your_open_requests": mine, "open_ai_questions": questions, "others_active": others,
            "advice": "Another session is working in this project. Agree on files first: take a task with update_project_tasks before you change them." if others else None}
