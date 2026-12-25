"""How several AIs share one project: a lead the owner names, one list of tasks, and files only one of them changes at a time.

Claude and ChatGPT can use the same ADM connection profile, so they are told apart by the name their program gives. That is enough
to keep them out of each other's way. It is not a permission: grants, approvals and terminal boundaries stay as they are.
"""
import posixpath
import re
import time
import uuid

from adm_files import PRIVATE_TEXT
from adm_store import database, project_row, put_setting, setting

OPERATIONS = {"add": {"title", "files", "note"}, "take": {"task"}, "update": {"task", "state", "note"}, "hand_over": {"task", "to", "note"},
              "release": {"task"}, "assign": {"task", "to"}}
STATES = ("doing", "blocked", "done")
HELD = ("doing", "blocked")
STALE = 4 * 3600  # A holder that has not been seen this long no longer blocks anyone.
TASKS, LOG = 60, 50
WRITES = {"write_project_file", "delete_project_files", "restore_project_files"}
TERMINALS = {"dev_run", "dev_job_start", "open_project_shell", "control_project_shell", "start_project_terminal", "send_project_terminal_input"}


def name(client):
    text = (client or "").lower()
    if re.search(r"openai|chatgpt|codex", text):
        return "chatgpt"
    if re.search(r"claude|local-agent-mode|anthropic", text):
        return "claude"
    return re.sub(r"[^a-z0-9 ._-]", "", text)[:40].strip() or "unknown"


def path(value):
    """One spelling per file: macOS does not tell upper from lower case."""
    clean = posixpath.normpath(value) if isinstance(value, str) and value and len(value) <= 300 and "\0" not in value else ".."
    if clean.startswith(("..", "/")) or clean == ".":
        raise ValueError("Name files and folders inside the project")
    return clean


def overlap(one, two):
    one, two = one.lower(), two.lower()
    return one == two or one.startswith(two + "/") or two.startswith(one + "/")


def load(db, project):
    project_row(db, project)
    return setting(db, "team:" + project, None) or {"lead": None, "tasks": [], "log": []}


def held(task):
    return task["state"] in HELD and time.time() - task["seen"] < STALE


def closed(board, me, files):
    """The first task of someone else that already covers one of these files. No files means the whole project."""
    for task in board["tasks"]:
        if task["agent"] != me and held(task):
            found = next((mine for mine in files or [""] for theirs in task["files"] or [""] if not mine or not theirs or overlap(mine, theirs)), None)
            if found is not None:
                return task, found or "This project"
    return None


def view(board, me):
    return {"you": me, "lead": board["lead"], "tasks": [{**task, "abandoned": task["state"] in HELD and not held(task)} for task in board["tasks"]],
            "for_you": [task for task in board["tasks"] if task["to"] == me and task["state"] == "open"], "log": board["log"][-10:]}


def change(project, me, work, what=None):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        board = load(db, project)
        work(board)
        if what:
            board["log"] = [*board["log"], {"at": time.time(), "agent": me, "what": what}][-LOG:]
        for task in board["tasks"]:
            if task["agent"] == me:
                task["seen"] = time.time()
        done = [task for task in board["tasks"] if task["state"] == "done"]
        for task in done[:max(0, len(board["tasks"]) - TASKS)]:
            board["tasks"].remove(task)
        if len(board["tasks"]) > TASKS:
            raise ValueError(f"This project has {TASKS} unfinished tasks. Finish or release some first.")
        put_setting(db, "team:" + project, board)
    return view(board, me)


def read(project, client):
    with database() as db:
        return view(load(db, project), name(client))


def operate(project, client, operation, fields):
    me = name(client)
    if operation not in OPERATIONS or not isinstance(fields, dict) or set(fields) != OPERATIONS[operation]:
        raise ValueError("Choose a supported task action with exact fields: " + "; ".join(f"{k}({', '.join(sorted(v))})" for k, v in OPERATIONS.items()))
    texts = [fields.get(key, "") for key in ("title", "note", "to")]
    if any(not isinstance(text, str) or len(text) > 1000 for text in texts) or PRIVATE_TEXT.search("\n".join(texts)):
        raise ValueError("Use up to 1000 characters and remove credentials")
    if operation == "add":
        title, files = " ".join(fields["title"].split()), fields["files"]
        if not 1 <= len(title) <= 120 or not isinstance(files, list) or len(files) > 40:
            raise ValueError("Use a title of up to 120 characters and up to 40 files or folders. No files means the whole project.")
        task = {"id": uuid.uuid4().hex[:8], "title": title, "files": [path(item) for item in files], "note": fields["note"], "state": "open", "agent": None,
                "to": None, "by": me, "at": time.time(), "seen": time.time()}
        return change(project, me, lambda board: board["tasks"].append(task), f"added “{title}”")

    def work(board):
        task = next((task for task in board["tasks"] if task["id"] == fields["task"]), None)
        if task is None:
            raise ValueError("This task no longer exists. Read the tasks again.")
        if operation == "take":
            if task["state"] == "done" or held(task) and task["agent"] != me:
                raise ValueError(f"{task['agent']} has “{task['title']}”. Work on something else or ask for a handover." if held(task) else "This task is done")
            if task["to"] not in (None, me):
                raise ValueError(f"This task is for {task['to']}")
            if board["lead"] not in (None, me) and task["to"] != me:
                raise ValueError(f"{board['lead']} leads this project. Ask {board['lead']} to assign this task to you.")
            if found := closed(board, me, task["files"]):
                raise ValueError(f"{found[1]} is taken by {found[0]['agent']} for “{found[0]['title']}”. Wait, or ask for a handover.")
            task.update(state="doing", agent=me, to=None)
        elif operation == "assign":
            if board["lead"] != me:
                raise ValueError("Only the lead or the owner assigns tasks")
            if held(task):
                raise ValueError(f"{task['agent']} is working on this task")
            task.update(state="open", agent=None, to=name(fields["to"]))
        else:
            if task["agent"] != me or task["state"] not in HELD:
                raise ValueError(f"You do not have this task; only {task['agent'] or 'who takes it'} can change it")
            if operation == "update":
                if fields["state"] not in STATES:
                    raise ValueError("Choose doing, blocked or done")
                task.update(state=fields["state"], note=fields["note"] or task["note"])
            else:
                if operation == "hand_over" and not fields["note"].strip():
                    raise ValueError("Write what is done and what is left")
                task.update(state="open", agent=None, to=name(fields["to"]) if operation == "hand_over" else None, note=fields.get("note") or task["note"])
        task["at"] = time.time()
        board["log"] = [*board["log"], {"at": time.time(), "agent": me, "what": f"{operation.replace('_', ' ')}: “{task['title']}”" + (f" to {name(fields['to'])}" if "to" in fields else "")}][-LOG:]
    return change(project, me, work)


def lead(project, agent):
    """Only from the owner's window."""
    if agent not in ("", "claude", "chatgpt"):
        raise ValueError("Choose Claude, ChatGPT or no lead")
    return change(project, "owner", lambda board: board.update(lead=agent or None), f"made {agent} the lead" if agent else "removed the lead")


def free(project, identifier):
    """Only from the owner's window."""
    def work(board):
        for task in board["tasks"]:
            if task["id"] == identifier and task["state"] != "done":
                task.update(state="open", agent=None, to=None)
    return change(project, "owner", work, "freed a task")


def guard(project, client, tool, arguments):
    """Stop a change to files another AI is working on. A terminal command does not say which files it changes, so only a task
    for the whole project closes the terminal."""
    if tool not in WRITES and tool not in TERMINALS:
        return
    me = name(client)
    with database() as db:
        board = load(db, project)
    if not board["tasks"] and not board["lead"]:
        return
    given = [arguments["path"]] if isinstance(arguments.get("path"), str) else arguments.get("paths") or []
    files = [path(item) for item in given] if tool in WRITES else []
    mine = [task for task in board["tasks"] if task["agent"] == me and held(task)]
    if board["lead"] not in (None, me) and not (mine and all(any(not t["files"] or any(overlap(f, own) for own in t["files"]) for t in mine) for f in files)):
        raise ValueError(f"{board['lead']} leads this project. Take a task that covers this first, or ask {board['lead']} to assign one to you.")
    # An empty path means the whole project, so a terminal meets only tasks without files.
    found = next(((t, None) for t in board["tasks"] if t["agent"] != me and held(t) and not t["files"]), None) or files and closed(board, me, files)
    if found:
        raise ValueError(f"{found[0]['agent']} is working on “{found[0]['title']}”" + (f", which covers {found[1]}" if found[1] else "") + ". Wait, or ask for a handover.")
    if mine:
        change(project, me, lambda board: None)
