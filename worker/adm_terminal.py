"""Supervised PTY sessions for project-owner-approved development recipes."""
import errno
import json
import os
import pathlib
import re
import selectors
import shutil
import struct
import subprocess
import sys
import time

import adm_platform  # First: on Windows it makes what follows.
import fcntl
import pty
import termios
import adm_files as files
import adm_toolchain as toolchain
from adm_process import Failed, terminate
from adm_sandbox import guarded
from adm_store import ROOT, contained, database, integer, project_row, put_setting, setting

MAX_OUTPUT = 1024**2
ANSWERS = {"enter": b"\n", "yes": b"y\n", "no": b"n\n"}
PROMPT = re.compile(rb"(?:\[(?:y/n|y/N|Y/n|Y/N)\]|(?:press|hit) enter)\s*:?\s*$", re.I)


def request(project, data):
    if data.get("approved") is not True:
        raise ValueError("Approve the selected terminal recipe")
    name = data.get("recipe")
    if not isinstance(name, str) or name not in project.get("terminal_recipes", {}):
        raise ValueError("Select a terminal recipe saved by the local project owner")
    return {"recipe": name}


def inventory(project):
    with database() as db:
        current = project_row(db, project)
        jobs = db.execute("""SELECT id,state,detail,sha,request FROM jobs WHERE project=? AND kind='terminal'
                            ORDER BY id DESC LIMIT 30""", (project,)).fetchall()
    return {"workspace_ready": files.status(project)["ready"], "recipes": sorted(current.get("terminal_recipes", {})),
            "sessions": [{**{key: row[key] for key in ("id", "state", "detail", "sha")},
                          "recipe": json.loads(row["request"])["recipe"]} for row in jobs]}


def job_row(db, project, job):
    row = db.execute("SELECT * FROM jobs WHERE id=? AND project=? AND kind='terminal'", (job, project)).fetchone()
    if row is None:
        raise ValueError("Terminal session unavailable for this project")
    return row


def prompt_choices(row):
    name = json.loads(row["request"])["recipe"]
    return json.loads(row["snapshot"])["terminal_recipes"][name]["prompts"]


def read(project, job, after=0, limit=100):
    after = integer(after, 0, 2**53 - 1, "Terminal cursor")
    limit = integer(limit, 1, 200, "Terminal page size")
    with database() as db:
        row = job_row(db, project, job)
        result = setting(db, "terminal_result:" + str(job), {})
        page = [dict(log) for log in db.execute(
            "SELECT id,message FROM logs WHERE job=? AND id>? ORDER BY id LIMIT ?", (job, after, limit))]
    return {"state": row["state"], "detail": row["detail"], "exit_code": result.get("exit_code"),
            "prompts": prompt_choices(row) if row["state"] == "running" else [], "output": page,
            "cursor": page[-1]["id"] if page else after}


def send(project, job, answer):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = job_row(db, project, job)
        current = project_row(db, project)
        name = json.loads(row["request"])["recipe"]
        if (row["state"] != "running" or row["cancel"] or answer not in prompt_choices(row)
                or answer not in current.get("terminal_recipes", {}).get(name, {}).get("prompts", [])):
            raise ValueError("Use an approved prompt control for a running terminal session.")
        key = "terminal_input:" + str(job)
        pending = setting(db, key, [])
        if len(pending) >= 8:
            raise ValueError("Wait for queued terminal input to be consumed.")
        put_setting(db, key, [*pending, answer])
    return True


def input_bytes(job, prompts):
    key = "terminal_input:" + str(job)
    with database() as db:
        if not setting(db, key, []):
            return b""
        db.execute("BEGIN IMMEDIATE")
        pending = setting(db, key, [])
        put_setting(db, key, [])
    return b"".join(ANSWERS[item] for item in pending if item in prompts)


def log_line(runner, raw):
    line = runner.redact(raw.decode("utf-8", errors="replace"))
    line = "".join(char for char in line if char.isprintable() or char in "\t ")
    if line:
        runner.log("[Possible credential omitted]" if files.PRIVATE_TEXT.search(line) else line)


def started(runner, cwd, argv, slave, latch):
    attributes = termios.tcgetattr(slave)
    attributes[3] &= ~(termios.ECHO | termios.ECHONL)
    termios.tcsetattr(slave, termios.TCSANOW, attributes)
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
    guard = pathlib.Path(__file__).with_name("adm_process.py")
    return subprocess.Popen([sys.executable, str(guard), str(latch), "--adm-pty", *guarded(argv)],
                            cwd=cwd, env=runner.env, start_new_session=True,
                            stdin=slave, stdout=slave, stderr=slave,
                            pass_fds=(latch, runner.lock_fd))


def interact(runner, cwd, argv, prompts):
    if adm_platform.WINDOWS:
        process = adm_platform.adm_windows.Console(guarded(argv), cwd, runner.env, 24, 100)
        master, slave = process.master, None
    else:
        master, slave = pty.openpty()
        process = None
    latch_read, latch_write = os.pipe()
    output = bytearray()
    try:
        if not adm_platform.WINDOWS:
            process = started(runner, cwd, argv, slave, latch_read)
            os.close(slave)
            slave = None
            os.set_blocking(master, False)
        pending = bytearray()
        produced = 0
        line_count = 0
        last_check = 0.0
        with selectors.DefaultSelector() as selector:
            selector.register(master, selectors.EVENT_READ)
            while selector.get_map() or process.poll() is None:
                now = time.monotonic()
                if now - last_check >= .2:
                    runner.check()
                    if prompts and len(pending) < 64 and selector.get_map():
                        pending.extend(input_bytes(runner.id, prompts))
                    last_check = now
                if pending and selector.get_map():
                    try:
                        del pending[:os.write(master, pending)]
                    except BlockingIOError:
                        pass
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        pending.clear()
                events = selector.select(.1)
                if not events:
                    if process.poll() is not None:
                        break
                    continue
                try:
                    chunk = os.read(master, 16_384)
                except BlockingIOError:
                    continue
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    chunk = b""
                if not chunk:
                    selector.unregister(master)
                    continue
                produced += len(chunk)
                if produced > MAX_OUTPUT:
                    raise Failed("Terminal exceeded its 1 MiB output limit.")
                output.extend(chunk)
                if b"\n" in chunk:
                    lines = output.split(b"\n")
                    output = lines.pop()
                    line_count += len(lines)
                    if line_count > 5000:
                        raise Failed("Terminal exceeded its 5,000-line limit.")
                    for line in lines:
                        log_line(runner, line)
                if len(output) > 16_384:
                    raise Failed("Terminal produced an oversized line.")
                if prompts and PROMPT.search(output):
                    log_line(runner, output)
                    output.clear()
        return process.wait()
    finally:
        os.close(latch_write)
        os.close(latch_read)
        os.close(master)
        if slave is not None:
            os.close(slave)
        if process:
            terminate(process)
            process.wait()
        if output:
            log_line(runner, output)


def run(runner, project, job, options, git):
    name = options["recipe"]
    recipe = project["terminal_recipes"][name]
    root, _ = files.verified_workspace(project["id"])
    with database() as db:
        current = project_row(db, project["id"])
    if current.get("terminal_recipes", {}).get(name) != recipe or current["directory"] != project["directory"]:
        raise ValueError("The approved terminal recipe changed. Queue the current version.")
    cwd = contained(root, project["directory"])
    if not cwd.is_dir():
        raise ValueError("The project application directory is unavailable")
    home = ROOT / "terminal-home" / project["id"]
    if home.resolve() != home:
        raise ValueError("The terminal configuration directory is outside ADM storage")
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    runner.env = toolchain.environment({
        "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "TERM": "dumb",
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        "PYTHONUNBUFFERED": "1", "LANG": "en_US.UTF-8",
    }, project)
    runner.deadline = min(runner.deadline, time.monotonic() + recipe["timeout"])
    toolchain.require_selected(runner, cwd, project)
    executable = shutil.which(recipe["argv"][0], path=runner.env["PATH"])
    if not executable:
        raise ValueError("The approved terminal executable is missing from the toolchain")
    with files.workspace_lock(root, project["id"]):
        from adm_regression import require_terminal_unlocked
        require_terminal_unlocked(project["id"])
        from adm_cloud import require_terminal_coordination_disabled
        require_terminal_coordination_disabled(project["id"])
        sha = git(runner, root, ["rev-parse", "HEAD"], "Identify development checkout")
        with database() as db:
            db.execute("UPDATE jobs SET sha=? WHERE id=?", (sha, job["id"]))
        runner.log("Start terminal recipe " + name)
        runner.check()
        exit_code = interact(runner, cwd, [executable, *recipe["argv"][1:]], recipe["prompts"])
        with database() as db:
            put_setting(db, "terminal_result:" + str(job["id"]), {"exit_code": exit_code})
    if exit_code:
        raise Failed(f"Terminal recipe exited with code {exit_code}.")
    return "Terminal recipe exited with code 0."
