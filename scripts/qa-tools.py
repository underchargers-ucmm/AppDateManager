#!/usr/bin/env python3
"""Call every ADM tool the way ChatGPT does, on the real Mac, against a throwaway ADM. Writes what works, and what does not, as JSON.

Usage: ~/.adm-mcp/bin/python scripts/qa-tools.py REPORT.json [--source CHECKOUT] [--no-devices] [--no-terminal]
--source tests another version, for a before-and-after comparison. The installed ADM, its records and its projects are not touched. Real: the terminal,
files, processes, a browser, Terminal.app, the simulators and one Android emulator, which are put back as they were. Exit code 0: nothing is defective.
"""
import argparse
import asyncio
import contextlib
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import Implementation

HERE = pathlib.Path(__file__).resolve().parents[1]
HOME = pathlib.Path.home()
IPHONES = ("iPhone Air", "iPhone 17e")
AVD = "avd:Shared-Android-QA-B"
WAITS = re.compile(r"Grant this operation|Waiting for the owner|approv|only the owner|The owner (?:has|must|allows|installs|adds|opens)|needs? the owner", re.I)
# Real, but not something a check may do on its own. Where it was tested instead is said, or that it was not.
NOT_HERE = {
    "publish_ota": "Would release to real users", "rollback_release": "Would release to real users", "rollout_release": "Would release to real users",
    "reconcile_release": "Needs a real release", "distribute_artifact": "Would upload to GitHub", "request_project_release": "Needs a real release target",
    "get_project_release_approval": "Needs a real release request", "restart_adm_service": "Would restart the installed ADM; covered by worker tests",
    "start_adm_self_update": "Would update the installed ADM; covered by the updater's own tests", "open_ai_browser": "Opens the owner's ChatGPT",
    "send_ai_chat_prompt": "Writes in the owner's ChatGPT; proven live in 0.8.6", "submit_ai_decision": "Needs an answer from ChatGPT; proven live in 0.8.6",
    "answer_claude": "Needs an open question for ChatGPT; proven live in 0.8.6", "open_setup_item": "Opens System Settings in front of the owner",
    "install_ios_app": "Needs a real iPhone and a signed build", "start_iphone_monitor": "Needs a real iPhone", "read_iphone_monitor": "Needs a real iPhone",
    "run_physical_devices": "Needs a real Android phone", "recover_built_apk": "Needs a failed Android build", "capture_ota_baseline": "Needs an installed release",
    "classify_project_ota": "Needs an installed release", "get_ota_classification": "Needs an installed release", 
    "verify_retained_oauth_session": "Needs the owner's sign-in", "install_android_sdk": "Would change the shared Android SDK", "provision_emulators": "Would add emulators to this Mac",
    "install_project_node": "Downloads a Node version", "install_browser_runtime": "Downloads a browser", "install_web_lab_runtime": "Downloads a browser",
    "run_browser_lab": "Older lab, replaced by the live browser", "get_browser_lab_result": "Older lab, replaced by the live browser",
    "get_browser_lab_screenshot": "Older lab, replaced by the live browser", "run_web_lab": "Older lab, replaced by the live browser",
    "get_web_lab_result": "Older lab, replaced by the live browser", "get_web_lab_screenshot": "Older lab, replaced by the live browser",
    **{name: "Needs an assigned pair of test emulators with the app" for name in (
        "run_device_lab", "remove_test_media", "get_device_lab_result", "run_device_diagnostic", "get_diagnostic_timeline", "compare_device_network", "get_diagnostic_history",
        "stop_runtime_monitor", "get_device_video_status", "control_device_video", "get_device_live_frame", "get_device_lab_screenshot")},
    **{name: "Runs only for a task that the owner started" for name in ("job_progress", "job_blocked", "job_push", "job_finish")},
}
SETUP = """
import json, sys, time
import adm_host as host, adm_permissions as permissions, adm_policy as policy, adm_store as store
out = {}
with store.database() as db:
    for name, repo in json.loads(sys.argv[1]).items():
        second = name == "QA two"  # Android and iPhone, for the tools that need one.
        out[name] = store.save_project(db, {"name": name, "repo": repo, "adapter": "expo" if second else "custom", "branch": "main",
            "commands": {"prepare": [], "unit": ["sh", "check.sh"], "integration": [], "ui": [], "build": ["sh", "build.sh"]}, "artifacts": [] if second else ["out.txt"],
            **({"android": {"package": "com.android.settings"}} if second else {}), "workspace_paths": ["src/"], "public_inputs": {"PUBLIC_MODE": ["qa", "qa2"]}, "env": {"IOS_BUNDLE_IDENTIFIER": "com.apple.Preferences", "PUBLIC_MODE": "qa"}})["id"]
        store.put_setting(db, "development_access:" + out[name], {"profile": "full_development", "revision": 1})
    store.put_setting(db, permissions.key("work"), {"revision": 1, "projects": {value: [] for value in out.values()}})
    store.put_setting(db, host.KEY, {"enabled": True, "revision": 1})
policy.allow_all(True, True)
import adm_ai_bridge
for value in out.values():
    adm_ai_bridge.configure(value, True, False, 12, "", 0, True)  # Asking is on, but no chat is connected, so nothing is sent.
try:
    import adm_trusted
    for kind in ("cleanup", "projects"):
        adm_trusted.configure(kind, [sys.argv[2] + "/" + kind], True)
except ImportError:
    pass
print(json.dumps(out))
"""


class Tools:
    def __init__(self, session, offered, project):
        self.session, self.offered, self.project, self.rows = session, offered, project, {}

    async def __call__(self, tool, expect=None, timeout=120, **arguments):
        """The answer, or None after an error. expect: this call has to be refused, with these words."""
        if tool not in self.offered:
            self.rows.setdefault(tool, []).append({"missing": True})
            return None
        if "project" in self.offered[tool]["properties"]:
            arguments.setdefault("project", self.project)
        started = time.monotonic()
        try:
            answer = await asyncio.wait_for(self.session.call_tool(tool, arguments), timeout)
            text, failed = "\n".join(part.text for part in answer.content if part.type == "text"), answer.isError
            picture = any(part.type == "image" for part in answer.content)
        except Exception as error:  # A tool that ends the connection is a finding like any other.
            answer, text, failed, picture = None, f"{type(error).__name__}: {error}", True, False
        shown = {key: value for key, value in arguments.items() if key != "project"}
        row = {"call": json.dumps(shown)[:300], "ok": bool(failed and re.search(expect, text)) if expect else not failed, "seconds": round(time.monotonic() - started, 1)}
        if failed:
            row["said"] = text[-400:]
        elif len(text) < 3000:
            row["got"] = text[-600:]
        self.rows.setdefault(tool, []).append(row)
        if failed:
            return None
        if picture:
            return True
        structured = getattr(answer, "structuredContent", None)
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        if structured is not None:
            return structured
        with contextlib.suppress(ValueError):
            return json.loads(text)
        return text or True

    def must(self, tool, name, passed):
        """What the answer has to prove. An answer without an error is not enough."""
        self.rows.setdefault(tool, []).append({"check": name, "ok": bool(passed)})


def git(*words, cwd):
    return subprocess.run(["git", "-c", "user.name=QA", "-c", "user.email=qa@example.invalid", *words], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


async def until(read, ready, seconds):
    end = time.monotonic() + seconds
    while True:
        value = await read()
        if value is None or ready(value) or time.monotonic() > end:
            return value
        await asyncio.sleep(.5)


async def reads(c):
    """Tools that only need a project."""
    for name, schema in c.offered.items():
        if name not in NOT_HERE and name not in c.rows and set(schema.get("required", [])) <= {"project"} and name.startswith(("get_", "list_", "detect_")):
            await c(name)


async def terminal(c, place):
    ran = await c("host_run", command="echo out; echo err >&2; exit 3", cwd=str(place))
    c.must("host_run", "exit code and output", ran and "3" in str(ran.get("exit_code")) and "out" in json.dumps(ran))
    c.must("host_run", "stdin", "HELLO" in json.dumps(await c("host_run", command="tr a-z A-Z", stdin="hello", cwd=str(place))))
    job = await c("host_job_start", command="for i in 1 2 3; do echo tick $i; sleep .3; done", cwd=str(place), name="ticks")
    if job:
        done = await until(lambda: c("host_job_read", job=job["id"]), lambda v: v["state"] not in ("queued", "running", "starting"), 20)
        c.must("host_job_read", "live output to the end", done and "tick 3" in done["output"])
    job = await c("host_job_start", command="sleep 60", cwd=str(place))
    if job:
        await c("host_job_cancel", job=job["id"])
        done = await until(lambda: c("host_job_read", job=job["id"]), lambda v: v["state"] not in ("queued", "running", "starting"), 15)
        c.must("host_job_cancel", "the program ends", done and done["state"] == "cancelled")
    await c("host_job_list")
    shell = await c("host_shell", operation="open", cwd=str(place), name="QA")
    if shell:
        ident = shell["id"]
        read = lambda: c("host_shell", operation="read", session=ident)
        await c("host_shell", operation="command", session=ident, text="read name; echo hello-$name")
        await asyncio.sleep(1)
        await c("host_shell", operation="input", session=ident, text="ana\n")
        c.must("host_shell", "answers a running program", "hello-ana" in json.dumps(await until(read, lambda v: "hello-ana" in json.dumps(v), 60)))
        await c("host_shell", operation="command", session=ident, text="sleep 50; echo never")
        await asyncio.sleep(1)
        await c("host_shell", operation="interrupt", session=ident)
        await c("host_shell", operation="command", session=ident, text="echo back-$((6*7))")
        c.must("host_shell", "works after an interrupt", "back-42" in json.dumps(await until(read, lambda v: "back-42" in json.dumps(v), 60)))
        for operation, more in (("list", {}), ("rename", {"name": "QA 2"}), ("resize", {"rows": 30, "columns": 90}), ("close", {})):
            await c("host_shell", operation=operation, **({} if operation == "list" else {"session": ident}), **more)
    await c("get_dev_terminal")
    for name, arguments in (("dev_run", {"command": "echo hi"}), ("dev_job_start", {"command": "echo hi"})):
        await c(name, expect="(?i)boundar|terminal", **arguments)
    for name in ("dev_job_read", "dev_job_cancel"):
        await c(name, expect="(?i)job|terminal|boundar", job="0" * 32)


async def files(c, base):
    place = base / "cleanup/files"
    place.mkdir()
    a = str(place / "a.txt")
    await c("host_write", path=a, data="one")
    read = await c("host_read", path=a)
    c.must("host_read", "reads back what was written", read and "one" in json.dumps(read))
    await c("host_stat", path=a, sha256=True)
    await c("host_list", path=str(place))
    move = lambda operation, path, **more: c("host_file_operation", operation=operation, path=str(path), **more)
    await move("mkdir", place / "sub")
    await move("copy", a, destination=str(place / "sub/b.txt"))
    await move("move", place / "sub/b.txt", destination=str(place / "sub/c.txt"))
    await move("archive", place / "sub", destination=str(place / "sub.zip"))
    await move("extract", place / "sub.zip", destination=str(place / "back"))
    c.must("host_file_operation", "copy, move, archive and extract keep the content", any(path.read_text() == "one" for path in (place / "back").rglob("c.txt")))
    await move("delete", place / "back", permanent=True)
    c.must("host_file_operation", "a permanent delete deletes", not (place / "back").exists())
    old = base / "cleanup/old-build"
    old.mkdir()
    (old / "big.bin").write_bytes(b"x" * 3_000_000)
    kept = base / "cleanup/keys"
    kept.mkdir()
    (kept / "release.keystore").write_text("k")
    await c("clean_up", timeout=150)
    done = await c("clean_up", operation="remove", paths=[str(old), str(kept), str(base / "run")], permanent=True)
    if done:
        c.must("clean_up", "frees space, keeps keys and what no folder allows", not old.exists() and kept.exists() and (base / "run").exists() and len(done["kept"]) == 2 and done["removed"][0]["bytes"] >= 3_000_000)
    roots = await c("list_host_roots")
    c.must("list_host_roots", "answers without a folder of the owner", roots is not None)
    for name, more in (("list_host_directory", {}), ("scan_host_files", {}), ("read_host_file", {"path": "x"}), ("prepare_host_file_operation", {"operation": "move", "destination": "x"}),
                       ("execute_host_file_operation", {"plan_id": "0" * 32}), ("get_host_cleanup_history", {})):
        await c(name, expect="(?i)root|folder", root_id="0" * 32, **more)


async def work(c, base, sha):
    """Source, tests, build, artifact, evidence: the whole way, then the same for a second project."""
    job = await c("fetch_repository")
    wait = lambda number, tool: until(lambda: c("wait_for_project_job", job=number, timeout_seconds=20), lambda v: v["state"] not in ("queued", "running", "publishing"), 60)
    state = lambda value: value and value["state"]
    if job:
        c.must("fetch_repository", "the job ends well", state(await wait(job, "fetch")) == "success")
    await c("detect_changes")
    await c("list_source_revisions")
    await c("get_build_status", job=job or 1)
    jobs = {}
    for tool, more in (("run_tests", {}), ("start_build", {}), ("run_preflight", {}), ("prepare_project_workspace", {})):
        jobs[tool] = await c(tool, sha=sha, **more)
        if jobs[tool]:
            ended = await wait(jobs[tool], tool)
            c.must(tool, "the job ends well" if tool != "run_preflight" else "the job ends", state(ended) in (("success",) if tool != "run_preflight" else ("success", "failed")))
    if jobs["run_tests"]:
        logs = await c("get_build_logs", job=jobs["run_tests"])
        c.must("get_build_logs", "shows the test's own output", "checked" in json.dumps(logs))
        await c("search_build_logs", job=jobs["run_tests"], query="checked")
    batch = await c("queue_project_checks", sha=sha, steps=["tests"])
    if batch:
        await c("get_project_check_batch", batch=batch["batch"] if "batch" in batch else batch["id"])
    artifacts = await c("list_artifacts")
    if artifacts:
        await c("inspect_artifact", artifact=artifacts[0]["id"])
        await c("export_artifacts", artifacts=[artifacts[0]["id"]])
    slow = await c("run_tests", sha=sha)
    if slow:
        await c("cancel_build", job=slow)
        await until(lambda: c("get_build_status", job=slow), lambda v: v["state"] not in ("queued", "running"), 30)
        await c("retry_build", job=slow) if (await c("get_build_status", job=slow) or {}).get("state") == "cancelled" else None
    written = await c("write_project_file", path="src/notes.ts", content="hello\n")
    await c("list_project_files")
    read = await c("read_project_file", path="src/notes.ts")
    c.must("write_project_file", "is read back", written and read and "hello" in json.dumps(read))
    await c("diff_project_file", path="src/notes.ts")
    scan = await c("scan_project_cleanup", path="src")
    if scan:
        plan = await c("get_cleanup_plan", scan_id=scan["scan_id"], paths=["src/notes.ts"])
        if plan:
            gone = await c("delete_project_files", plan_id=plan["plan_id"])
            await c("get_cleanup_history")
            if gone:
                await c("restore_project_files", batch_id=gone.get("batch_id") or gone.get("id"), paths=["src/notes.ts"])
    shell = await c("open_project_shell")
    if shell:
        await c("list_project_shells")
        await c("control_project_shell", session=shell["id"], operation="command", text="echo shell-$((6*7))")
        c.must("read_project_shell", "shows the output", "shell-42" in json.dumps(await until(lambda: c("read_project_shell", session=shell["id"]), lambda v: "shell-42" in json.dumps(v), 10)))
        await c("control_project_shell", session=shell["id"], operation="close")
    await c("sync_checkout", folder=str(base / "QA-one"), source="origin", branch="main")


async def projects(c, base):
    plain = base / "projects/plain"
    plain.mkdir()
    (plain / "Makefile").write_text("all:\n")
    with zipfile.ZipFile(base / "projects/app.zip", "w") as archive:
        archive.writestr("package.json", "{}")
    git("bundle", "create", "-q", str(base / "projects/shop.bundle"), "main", cwd=base / "projects/shop")
    await c("register_project", definition={"name": "x", "source_type": "local_git"}, expect="(?s)repo.*[Rr]equired")
    await c("manage_project", operation="discover")
    for kind, repo in (("local_git", base / "projects/shop"), ("local_folder", plain), ("zip_archive", base / "projects/app.zip"), ("git_bundle", base / "projects/shop.bundle")):
        definition = {"name": "QA " + kind, "repo": str(repo), "source_type": kind}
        await c("manage_project", operation="validate", definition=definition)
        new = await c("register_project", definition=definition)
        if new:
            on = new["project"]["id"]
            await c("manage_project", operation="validate", definition=definition, expect="already enrolled")
            await c("manage_project", project=on, operation="archive")
            await c("manage_project", project=on, operation="restore")
            await c("manage_project", project=on, operation="remove")
    now = await c("get_project")
    if now:
        edited = await c("manage_project", operation="edit", changes={"timeout": 900}, revision=now["revision"])
        c.must("manage_project", "an edit is read back", bool(edited) and edited["current"]["timeout"] == 900)
    await c("manage_project", operation="remove", expect="only the owner")


async def settings(c):
    now = await c("get_adm_settings", kind="worker")
    if now:
        paused = now["current"].get("paused", False) if "paused" in now["current"] else now["current"].get("settings", {}).get("paused", False)
        done = await c("request_adm_settings_change", kind="worker", patch={"paused": not paused}, revision=now["revision"])
        if done:
            c.must("request_adm_settings_change", "applied and read back", done["state"] == "applied" and done.get("verified") is True)
        again = await c("get_adm_settings", kind="worker")
        if done and done["state"] == "applied":
            await c("request_adm_settings_change", kind="worker", patch={"paused": paused}, revision=again["revision"])
    requests = await c("get_adm_settings_requests")
    mode = await c("get_adm_settings", kind="permissions")
    if mode:
        wide = await c("request_adm_settings_change", kind="permissions", patch={"publish_ota": True}, revision=mode["revision"], scope="*")
        if wide:
            c.must("request_adm_settings_change", "more access waits for the owner", wide["state"] == "pending")
            await c("apply_reviewed_routine_settings", request_id=wide["id"], review_digest=wide["review_digest"], decision="apply", expect="(?i)owner|not eligible|routine")
            asked = await c("confirm_adm_settings_change", request_id=wide["id"], review_digest=wide["review_digest"])
            c.must("confirm_adm_settings_change", "leaves more access to the owner", asked and asked.get("confirmation") == "local_required")
    env = await c("get_project_environment")
    if env:
        await c("update_project_environment", expected_revision=str(env.get("revision")), changes={"PUBLIC_MODE": "qa2"})
    await c("validate_project_environment")
    await c("backup_project_environment")
    release = await c("get_project_release_config")
    if release:
        await c("update_project_release_config", expected_revision=release["revision"], patch={"timeout": 1200})
    await c("request_permission", operation="open_ai_browser", reason="QA")
    await c("ask_owner", reason="QA: may this check wait for you?", commands=["true"], expect="Always allow")
    await c("set_project_answers", backend="test")
    await c("free_things")


async def together(c, second):
    handoff = await c("get_project_handoff")
    if handoff:
        await c("save_project_handoff", expected_revision=handoff.get("revision", 0), summary="QA checkpoint")
    task = await c("update_project_tasks", operation="add", fields={"title": "QA", "files": ["src"], "note": "check"})
    if task:
        number = (task.get("task") or task.get("tasks", [{}])[-1]).get("id") if isinstance(task, dict) else None
        await c("update_project_tasks", operation="take", fields={"task": number})
        await c("update_project_tasks", operation="release", fields={"task": number})
    await c("ask_ai_supervisor", request_id=str(uuid.uuid4()), kind="development", question="QA: blue or green?", requires_owner=False, options=["Blue", "Green"], expect=None)
    guard = await c("get_regression_guard")
    if guard:
        await c("update_regression_feature", expected_revision=guard.get("revision", guard.get("policy", {}).get("revision", 0)),
                feature={"name": "Start", "contract": "It starts", "paths": ["check.sh"]})
    await c("coordinate_cloud_resource", operation="claim", resource="qa", expect="(?i)cloud|sign|configured|connect")
    for name, more in (("sync_cloud_metadata", {}), ("queue_cloud_project", {}), ("queue_cloud_note", {"title": "QA", "body": "x", "category": "handoff"}), ("queue_cloud_job_history", {}), ("queue_cloud_session", {"label": "QA", "status": "active"})):
        await c(name, approved=True, expect="Sign in to ADM Cloud", **more)
    await c("job_state", expect="No task is open")
    recipe = await c("get_project_terminals")
    if recipe is not None:
        started = await c("start_project_terminal", recipe="qa", expect="(?i)recipe|checkout")
        await c("read_project_terminal", job=1, expect="(?i)terminal|job")
        await c("send_project_terminal_input", job=1, answer="y", expect="(?i)terminal|job|waiting")
    await c("get_project_keys")
    await c("verify_project_signing")
    await c("standalone_qa", action="status")
    for tool in ("get_android_sdk", "refresh_android_sdk"):
        await c(tool, project=second)


async def browser(c, base):
    page = base / "site"
    page.mkdir()
    (page / "file.txt").write_text("download me")
    (page / "index.html").write_text("""<title>QA shop</title><h1>QA shop</h1><input aria-label="Name"><input type=file aria-label="Photo"><a href="/file.txt" download>Get file</a>
<button onclick="document.querySelector('h1').textContent='Saved '+document.querySelector('input').value;console.log('saved-ok')">Save</button>""")
    server = subprocess.Popen([sys.executable, "-u", "-m", "http.server", "0", "--bind", "127.0.0.1"], cwd=page, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        url = re.search(r"http://127\.0\.0\.1:\d+", await asyncio.to_thread(server.stdout.readline))[0] + "/"
        act = lambda operation, **fields: c("control_browser", operation=operation, fields=fields, timeout=90)
        await act("open", url=url)
        read = lambda: act("inspect")
        seen = await until(read, lambda v: "QA shop" in json.dumps(v), 20)
        value = json.loads(seen[0]) if isinstance(seen, list) else json.loads(seen) if isinstance(seen, str) else seen
        refs = {element.get("name") or element.get("text"): element["ref"] for element in (value or {}).get("elements", [])}
        if "Name" in refs:
            await c("qa_scenarios", target="browser", operation="record", fields={"name": "Save a name"})
            await act("fill", ref=refs["Name"], text="Ana")
            await act("click_element", ref=refs["Save"])
            c.must("control_browser", "a form works", "Saved Ana" in json.dumps(await until(read, lambda v: "Saved Ana" in json.dumps(v), 10)))
            await c("qa_scenarios", target="browser", operation="check", fields={"kind": "shows", "text": "Saved Ana"})
            await c("qa_scenarios", target="browser", operation="finish")
            status = await c("qa_scenarios", target="browser", operation="status")
            ident = ((status or {}).get("scenarios") or [{}])[0].get("id")
            await c("qa_scenarios", target="browser", operation="play", fields={"scenario": ident})
            ended = await until(lambda: c("qa_scenarios", target="browser", operation="status"), lambda v: v.get("run") is None, 60)
            c.must("qa_scenarios", "a replay passes", ended and ended["history"] and ended["history"][0]["state"] == "passed")
        c.must("control_browser", "screenshot", await act("screenshot") is True)
        c.must("control_browser", "console", "saved-ok" in json.dumps(await act("console")))
        await act("network")
        await act("new_tab", url=url + "file.txt")
        await act("downloads")
        await act("status")
        await c("use_chrome", operation="status")
    finally:
        server.kill()


async def devices(c, second, real):
    found = await c("manage_devices", operation="discover")
    if not found:
        listed = await c("get_devices")
        c.must("get_devices", "shows a device that can be assigned", bool(listed and listed.get("devices")))
        await c("control_device", device=IPHONES[0], operation="boot")
        return
    rows = {row["name"]: row for row in found["devices"]}
    ids = [rows[name]["id"] for name in IPHONES if name in rows]
    c.must("manage_devices", "finds iPhone Air and iPhone 17e", len(ids) == 2)
    if len(ids) < 2 or not real:
        return
    was_on = [name for name in IPHONES if rows[name]["booted"]]
    await c("manage_devices", operation="assign", device=ids[0])
    await c("manage_devices", project=second, operation="assign", device=ids[1])
    await c("manage_devices", project=second, operation="assign", device=ids[0], expect="belongs to")
    await c("get_devices")
    avd = next((row for row in found["devices"] if row["id"] == AVD and not row["booted"] and not row["assigned_to"]), None)
    if avd:
        await c("manage_devices", project=second, operation="assign", device=AVD)

    async def iphone(project, ident):
        act = lambda operation, **fields: c("control_device", project=project, device=ident, operation=operation, fields=fields, timeout=200)
        await act("boot")
        await act("launch")
        await asyncio.sleep(3)
        await act("open")
        ready = await until(lambda: act("status"), lambda v: '"ready"' in json.dumps(v).replace('\\\\"', '"'), 240)
        c.must("control_device", "touch is ready on the simulator", ready and "ready" in json.dumps(ready))
        c.must("control_device", "a real iPhone simulator screenshot", await act("screenshot") is True)
        await act("logs")
        await act("record", on=True)
        await act("scroll", x=200, y=500, dx=0, dy=300)
        await act("button", name="home")
        await act("record", on=False)
        await act("terminate")

    async def android():
        act = lambda operation, **fields: c("control_device", project=second, device=AVD, operation=operation, fields=fields, timeout=200)
        started = await act("boot")
        if not started:
            return
        on = await until(lambda: c("get_devices", project=second), lambda v: any(row["id"] == AVD and row["booted"] for row in v["devices"]), 120)
        c.must("control_device", "the Android emulator runs", on and any(row["id"] == AVD and row["booted"] for row in on["devices"]))
        await act("launch")
        await act("open")
        await until(lambda: act("status"), lambda v: v.get("input") == "ready", 60)
        c.must("control_device", "a real Android screenshot", await act("screenshot") is True)
        await act("shutdown")
    if avd:
        await android()  # On its own: building the control program for two iPhones takes the whole Mac, and Android then starts too slowly.
    await asyncio.gather(iphone(c.project, ids[0]), iphone(second, ids[1]))
    for project, ident, name in ((c.project, ids[0], IPHONES[0]), (second, ids[1], IPHONES[1])):
        if name not in was_on:
            await c("control_device", project=project, device=ident, operation="shutdown")
        await c("manage_devices", project=project, operation="unassign", device=ident)
    if avd:
        await c("manage_devices", project=second, operation="unassign", device=AVD)


async def native(c, place):
    await c("native_terminal", operation="status")
    first = await c("native_terminal", operation="open", name="ADM QA", cwd=str(place))
    if not first:
        return
    opened = [first["id"]]
    try:
        tab = await c("native_terminal", operation="open", name="ADM QA tab", cwd=str(place), tab=True)
        if tab:
            opened.append(tab["id"])
        ran = await c("native_terminal", operation="command", session=opened[-1], text="echo native-$((6*7)); false", wait_seconds=20)
        c.must("native_terminal", "output and exit code in a new tab", bool(tab) and "native-42" in json.dumps(ran) and '"exit_code": 1' in json.dumps(ran))
        await c("native_terminal", operation="read", session=opened[-1])
        await c("native_terminal", operation="list")
        await c("native_terminal_screenshot", session=opened[-1])
    finally:
        for ident in reversed(opened):
            await c("native_terminal", operation="close", session=ident)


async def ui(c):
    await c("get_adm_ui_status")
    await c("control_adm_ui", operation="hierarchy", expect="Open ADM")  # The window itself: scripts/qa-workspace-ui.py.
    await c("get_adm_ui_screenshot", interaction_id="0" * 32, expect="(?i)screenshot|evidence|interaction|receipt")


def stop(state):
    """End what this throwaway ADM left running, such as its browser, shells and touch helpers. They are known by its own data folder."""
    def rows(*more):
        out = subprocess.run(["ps", "axww", *more, "-o", "pid=,ppid=,command="], capture_output=True, text=True).stdout
        return [(int(pid), int(parent), text) for pid, parent, text in (line.split(None, 2) for line in out.splitlines() if len(line.split(None, 2)) == 3)]
    ours = {pid for pid, _, text in rows("-E") if str(state) in text} - {os.getpid()}
    for _ in range(9):
        ours |= {pid for pid, parent, _ in rows() if parent in ours}
    for sign in (signal.SIGTERM, signal.SIGKILL):
        for pid in ours & {row[0] for row in rows()}:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, sign)
        time.sleep(3)


def verdict(name, rows):
    if name in NOT_HERE and not rows:
        return "not tested", NOT_HERE[name]
    if not rows:
        return "not tested", "No call in this check"
    if any(row.get("missing") for row in rows):
        return "missing", ""
    bad = [row for row in rows if not row["ok"]]
    if not bad:
        return "working", ""
    said = next((row["said"] for row in bad if "said" in row), "Not proven: " + "; ".join(row["check"] for row in bad if "check" in row))
    return "permission-blocked" if any(WAITS.search(row.get("said", "")) for row in bad) else "defective", said


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=pathlib.Path)
    parser.add_argument("--source", type=pathlib.Path, default=HERE)
    parser.add_argument("--no-devices", action="store_true")
    parser.add_argument("--no-terminal", action="store_true")
    options = parser.parse_args()
    source = options.source.resolve()
    base = pathlib.Path(tempfile.mkdtemp(prefix="adm-qa-tools-", dir=HOME)).resolve()
    state, server = base / "state", base / "worker/mcp_server.py"
    for name in ("cleanup", "projects", "worker", "run"):
        (base / name).mkdir()
    shop = base / "projects/shop"
    shop.mkdir()
    git("init", "-q", "-b", "main", cwd=shop)
    for name, text in (("check.sh", "echo checked; sleep 1\n"), ("build.sh", "echo built > out.txt\n"), ("package.json", "{}")):
        (shop / name).write_text(text)
    (shop / "src").mkdir()
    (shop / "src/start.ts").write_text("start\n")
    git("add", ".", cwd=shop)
    git("commit", "-qm", "Start", cwd=shop)
    sha = git("rev-parse", "HEAD", cwd=shop)
    origins = {}
    for name in ("QA one", "QA two"):
        origins[name] = str(base / name.replace(" ", "-"))
        git("clone", "-q", str(shop), origins[name], cwd=base)
    git("remote", "add", "origin", origins["QA one"], cwd=shop)
    # macOS names the program behind a connection. ADM knows ChatGPT by the tunnel, so a shell takes that name. The wrapper only lets a throwaway ADM use Terminal.app.
    server.write_text(f"import sys, runpy\nsys.path.insert(0, {str(source / 'worker')!r})\nimport adm_store\nadm_store.DEFAULT_ROOT = adm_store.ROOT\n"
                      f"sys.argv[0] = {str(source / 'worker/mcp_server.py')!r}\nrunpy.run_path(sys.argv[0], run_name='__main__')\n")
    shutil.rmtree(source / "worker/__pycache__", ignore_errors=True)
    env = {**{key: os.environ[key] for key in ("HOME", "PATH", "USER", "LANG", "TMPDIR", "ANDROID_HOME", "JAVA_HOME") if key in os.environ}, "ADM_DATA_DIR": str(state),
           "PYTHONPATH": str(source / "worker"), "PYTHONDONTWRITEBYTECODE": "1", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow", "GIT_CONFIG_VALUE_0": "always",
           **({"ADM_NATIVE_TERMINAL": "off"} if options.no_terminal else {})}
    made = subprocess.run([sys.executable, "-c", SETUP, json.dumps(origins), str(base)], env=env, capture_output=True, text=True)
    if made.returncode:
        raise SystemExit("The throwaway ADM could not be made: " + made.stderr[-800:])
    ids = json.loads(made.stdout)
    log = open(base / "worker.log", "w")
    worker = subprocess.Popen([sys.executable, str(source / "worker/adm_worker.py"), "worker"], env=env, stdout=log, stderr=log, start_new_session=True)
    started = time.monotonic()
    try:
        shell = ["-c", "exec -a tunnel-client /bin/bash -c '\"$@\"; exit $?' tunnel \"$@\"", "tunnel", sys.executable, str(server), "--permission-profile", "work"]
        async with contextlib.AsyncExitStack() as stack:
            async def connect():
                receive, send = await stack.enter_async_context(stdio_client(StdioServerParameters(command="/bin/bash", args=shell, env=env), errlog=log))
                session = await stack.enter_async_context(ClientSession(receive, send, client_info=Implementation(name="openai-mcp", version="1")))
                await session.initialize()
                return session
            session = await connect()
            offered = {tool.name: tool.inputSchema for tool in (await session.list_tools()).tools}
            c = Tools(session, offered, ids["QA one"])
            again = await connect()  # A second connection, as after a lost tunnel.
            job = await c("host_job_start", command="sleep 2; echo survived", cwd=str(base / "run"))
            other = Tools(again, offered, ids["QA one"])
            other.rows = c.rows
            if job:
                done = await until(lambda: other("host_job_read", job=job["id"]), lambda v: v["state"] not in ("queued", "running", "starting"), 15)
                c.must("host_job_read", "another connection resumes the job", done and "survived" in done["output"])
            parts = {"terminal": terminal(c, base / "run"), "files": files(c, base), "browser": browser(other, base), "devices": devices(other, ids["QA two"], not options.no_devices),
                     "work": work(c, base, sha), "together": together(other, ids["QA two"]), "ui": ui(c)}
            if not options.no_terminal:
                parts["native"] = native(c, base / "run")
            broken = {}

            async def part(name, run):
                try:
                    await run
                except Exception as error:  # One broken part must not hide the others.
                    broken[name] = f"{type(error).__name__}: {error}"[:400]
            await asyncio.gather(*(part(name, run) for name, run in parts.items()))
            if not options.no_terminal:
                for row in await c("native_terminal", operation="list") or []:  # The window that host_run used.
                    if not row.get("closed"):
                        await c("native_terminal", operation="close", session=row["id"])
            await part("projects", projects(c, base))  # These two change what the parts above rely on.
            await part("settings", settings(c))
            await part("reads", reads(c))
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(worker.pid, signal.SIGTERM)
        stop(state)
        log.close()
    if (source / "worker/__pycache__").exists():
        broken["signature"] = "A program wrote cache files beside the sources. In the installed app that breaks its signature."
    names = sorted({*offered, *c.rows})
    table = {}
    for name in names:
        status, why = verdict(name, c.rows.get(name, []))
        table[name] = {"status": status, "why": why, "calls": c.rows.get(name, [])}
    count = {status: sum(row["status"] == status for row in table.values()) for status in ("working", "defective", "permission-blocked", "missing", "not tested")}
    options.report.write_text(json.dumps({"source": git("rev-parse", "HEAD", cwd=source) if (source / ".git").exists() else source.name, "seconds": round(time.monotonic() - started), "tools": len(offered),
                                          "count": count, "broken_parts": broken, "table": table}, indent=1))
    for name, row in table.items():
        if row["status"] in ("defective", "permission-blocked", "missing"):
            print(row["status"].upper(), name, "-", row["why"].replace("\n", " ")[:260])
    print(json.dumps({"count": count, "broken_parts": broken, "seconds": round(time.monotonic() - started)}))
    shutil.rmtree(base, ignore_errors=True)
    return 1 if count["defective"] or broken else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
