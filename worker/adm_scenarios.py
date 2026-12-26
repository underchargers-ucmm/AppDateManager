"""QA scenarios: record what the owner or an agent does in the live browser or on a device, replay it, and keep the evidence.

A replay uses the same operate() as an agent, so the hand-over, held changes and private pages apply to it unchanged.
Private pages and typed secrets are never recorded; the replay waits there for the owner.
"""
import contextlib
import json
import os
import re
import shutil
import threading
import time
import uuid

import adm_host as host
import adm_live
import adm_profiles as profiles
from adm_store import ROOT, database, project_row

OPERATIONS = {"status": (), "record": ("name", "target"), "undo": (), "check": ("kind", "text"), "finish": (), "discard": (), "steps": ("scenario",),
              "delete": ("scenario",), "play": ("scenario", "device"), "stop": (), "evidence": ("run",), "picture": ("run", "name")}
ID, RUN, PICTURE = re.compile(r"[0-9a-f]{12}"), re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}"), re.compile(r"(step-\d{3}|failure)\.png")
STEPS, RUNS = 300, 20
PATIENCE = 10  # Seconds an element or text may take to appear.
OWNER = 300  # Seconds a replay waits for the owner on a private page or a held change.
MISSING = "is not on the screen"


class Stopped(Exception):
    pass


def save(path, value):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fresh = path.with_suffix(".new")
    fresh.write_text(json.dumps(value, indent=1))
    os.replace(fresh, path)


def same_target(project, target, operation, fields, status):
    """An agent's grant is for the browser or for devices, so what it names must be what the scenario really uses."""
    if operation in ("play", "steps"):
        real = Runner.load(project, fields.get("scenario", ""))["target"]
        real = target if operation == "play" and "browser" not in (real, target) else real
    elif operation in ("evidence", "picture"):
        real = json.loads((Runner.run_folder(project, fields.get("run", "")) / "run.json").read_text())["target"]
    else:
        state = status()
        real = (state["run"] or state["recording"] or {"target": target})["target"]
    if real != target:
        raise ValueError(f"This scenario uses {'the browser' if real == 'browser' else 'a device'}. Name it as the target.")


def secret(text):
    return host.redact(text) != text or bool(adm_live.NAMED_SECRET.search(text))


class Runner:
    def __init__(self, managers):
        self.managers, self.recordings, self.runs, self.guard = managers, {}, {}, threading.RLock()
        for manager in managers.values():
            manager.recorder = self.before

    @staticmethod
    def key(project, fields):
        return project

    @staticmethod
    def frames(key):
        return None

    def busy(self):
        return bool(self.runs or self.recordings)

    def close(self):
        for run in list(self.runs.values()):
            run["stop"].set()
            run["thread"].join(timeout=10)

    # Files. One folder per project; names come from ADM, and are checked again when they come back.

    @staticmethod
    def folder(project):
        with database() as db:
            project_row(db, project)
        path = ROOT / "scenarios" / project
        if path.resolve() != path:
            raise ValueError("The scenario folder is linked or outside ADM")
        return path

    @classmethod
    def load(cls, project, identifier):
        path = cls.folder(project) / f"{identifier}.json"
        if not ID.fullmatch(identifier) or not path.is_file():
            raise ValueError("This scenario no longer exists")
        return json.loads(path.read_text())

    @classmethod
    def run_folder(cls, project, identifier):
        path = cls.folder(project) / "runs" / identifier
        if not RUN.fullmatch(identifier) or not (path / "run.json").is_file():
            raise ValueError("This run no longer exists")
        return path

    def history(self, project):
        rows = []
        for path in sorted((self.folder(project) / "runs").glob("*/run.json"), reverse=True):
            row = json.loads(path.read_text())
            if row["state"] in ("running", "waiting") and row["id"] != self.runs.get(project, {}).get("row", {}).get("id"):
                row.update(state="interrupted", problem="ADM closed during this run.")
            rows.append({k: v for k, v in row.items() if k not in ("screen", "address", "messages", "requests", "logs")})
        return rows

    # Who may do what.

    def may(self, project, target, agent):
        """Agents need the owner's hand-over of the same browser or device, also to read what a run saw."""
        if target == "browser":
            import adm_web
            if agent and not adm_web.given(profiles.chosen(project), agent)["sites"]:
                raise ValueError(adm_web.CONTROL)
        else:
            import adm_devices
            adm_devices.allowed(project, target, agent, None)

    def call(self, project, target, operation, agent=False, **fields):
        kind, extra = ("browser", {}) if target == "browser" else ("device", {"device": target})
        return self.managers[kind].operate(profiles.chosen(project) if kind == "browser" else project, operation, {**fields, **extra}, agent=agent)

    def operate(self, project, operation, fields, agent=True):
        if operation not in OPERATIONS or not isinstance(fields, dict) or set(fields) != set(OPERATIONS[operation]) \
                or not all(isinstance(value, str) and len(value) <= 1000 for value in fields.values()):
            raise ValueError("Choose a supported scenario action with exact fields")
        if agent and operation == "delete":
            raise ValueError("Only the owner can use delete.")
        self.folder(project)
        return getattr(self, operation)(project, agent, **fields) or self.status(project, agent)

    def status(self, project, agent):
        recording, run, history = self.recordings.get(project), self.runs.get(project), self.history(project)
        last = {}
        for row in reversed(history):
            last[row["scenario"]] = row["state"]
        found = [json.loads(path.read_text()) for path in self.folder(project).glob("*.json")]
        return {"recording": {k: v for k, v in recording.items() if k != "checked"} if recording else None, "run": dict(run["row"]) if run else None,
                "scenarios": [{"id": s["id"], "name": s["name"], "target": s["target"], "steps": len(s["steps"]), "last": last.get(s["id"])}
                              for s in sorted(found, key=lambda s: s["name"].lower())], "history": [row for row in history if not run or row["id"] != run["row"]["id"]]}

    # Recording.

    def mine(self, project, agent):
        recording = self.recordings.get(project)
        if not recording:
            raise ValueError("Nothing is being recorded")
        if recording["by"] != ("agent" if agent else "owner") and agent:
            raise ValueError("The owner is recording. Wait until the recording is finished.")
        return recording

    def record(self, project, agent, name, target):
        name = " ".join(name.split())
        if not 1 <= len(name) <= 80 or secret(name):
            raise ValueError("Name the scenario in up to 80 characters")
        self.may(project, target, agent)
        state = self.call(project, target, "status", agent)
        if state["state"] != "open":
            raise ValueError("Open the browser or the device screen first")
        with self.guard:
            if project in self.recordings or project in self.runs:
                raise ValueError("Finish or discard the current recording or run first")
            first = {"do": "launch"}
            if target == "browser":
                url = next((tab["url"] for tab in self.call(project, target, "status")["tabs"] if tab["active"]), "")
                first = {"do": "open", "url": url} if url.startswith("http") else None
            self.recordings[project] = {"id": uuid.uuid4().hex[:12], "name": name, "target": target, "by": "agent" if agent else "owner",
                                        "steps": [first] if first else [], "checked": 0}

    def before(self, project, target, operation, fields, agent, view):
        """Called by the browser and device managers before each action. Returns what to call once the action worked."""
        if target == "browser" and self.recordings:  # The browser goes by its profile. A scenario belongs to the project that uses it.
            ident, project = project, profiles.get(project)["project"]
            if project is None or profiles.chosen(project) != ident:
                return None
        recording = self.recordings.get(project)
        if not recording or recording["target"] != target or recording["by"] != ("agent" if agent else "owner"):
            return None
        steps, step = recording["steps"], {"do": operation, **{k: v for k, v in fields.items() if k != "device"}}
        if operation in ("open", "navigate", "new_tab"):
            step = {"do": "open", "url": fields["url"]}
            return lambda: self.add(recording, {"do": "owner"} if secret(fields["url"]) else step)
        if operation not in ("click", "click_element", "fill", "type", "key", "scroll", "drag", "back", "forward", "reload", "button", "rotate"):
            return None
        follows = operation == "type" and steps and steps[-1]["do"] == "type"
        if not (follows and target != "browser" and time.monotonic() - recording["checked"] < 3):  # Reading a device screen takes a second or two.
            recording["checked"] = time.monotonic()
            if view.private():
                return lambda: steps and steps[-1]["do"] == "owner" or self.add(recording, {"do": "owner"})
        if "x" in step or "ref" in step:
            element = view.describe(fields)
            if element and operation in ("click", "click_element", "fill"):
                step = {"do": "fill" if operation == "fill" else "click", "element": element, **({"text": fields["text"]} if operation == "fill" else {})}
            elif "ref" in step:
                raise ValueError("This element is gone. Inspect the page again.")
            else:  # Nothing with a name here, so remember the place, also for a screen of another size.
                width, height = view.size
                step = {"do": operation, "at": [round(fields[k] / (width if "x" in k else height), 4) for k in ("x", "y", "x2", "y2", "dx", "dy") if k in fields]}

        def done():
            if "text" in step and secret((steps[-1]["text"] if follows else "") + step["text"]):
                if follows:
                    steps.pop()
                self.add(recording, {"do": "owner"})
            elif follows:
                steps[-1] = {"do": "type", "text": steps[-1]["text"] + step["text"]}
            else:
                self.add(recording, step)
        return done

    @staticmethod
    def add(recording, step):
        if len(recording["steps"]) >= STEPS:
            raise ValueError(f"A scenario has up to {STEPS} steps. Finish this one.")
        recording["steps"].append(step)

    def undo(self, project, agent):
        steps = self.mine(project, agent)["steps"]
        if steps:
            steps.pop()

    def check(self, project, agent, kind, text):
        recording, text = self.mine(project, agent), " ".join(text.split())
        if kind not in ("shows", "hides", "address") or kind == "address" and recording["target"] != "browser" or not text or secret(text):
            raise ValueError("Check a text or, in the browser, an address")
        if not self.holds(project, recording["target"], kind, text, agent):
            raise ValueError("This is not there now, so the scenario could never pass" if kind != "hides" else "This text is on the screen now")
        self.add(recording, {"do": "check", "kind": kind, "text": text})

    def finish(self, project, agent):
        recording = self.mine(project, agent)
        if not recording["steps"]:
            raise ValueError("Record at least one step")
        save(self.folder(project) / f"{recording['id']}.json", {**{k: recording[k] for k in ("id", "name", "target", "by", "steps")}, "created": time.time()})
        host.audit(project, "scenario_saved", by=recording["by"], name=recording["name"], steps=len(recording["steps"]))
        del self.recordings[project]

    def discard(self, project, agent):
        self.mine(project, agent)
        del self.recordings[project]

    def steps(self, project, agent, scenario):
        return self.load(project, scenario)

    def delete(self, project, agent, scenario):
        found = self.load(project, scenario)
        (self.folder(project) / f"{found['id']}.json").unlink()
        host.audit(project, "scenario_deleted", by="owner", name=found["name"])

    # Replay.

    def play(self, project, agent, scenario, device):
        found = self.load(project, scenario)
        target = found["target"] if found["target"] == "browser" else device or found["target"]
        self.may(project, target, agent)
        with self.guard:
            if project in self.recordings or project in self.runs:
                raise ValueError("Finish or discard the current recording or run first")
            row = {"id": time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6], "scenario": found["id"], "name": found["name"], "target": target, "state": "running",
                   "done": 0, "steps": len(found["steps"]), "by": "agent" if agent else "owner", "started": time.time(), "seconds": None, "problem": None}
            run = self.runs[project] = {"row": row, "stop": threading.Event(), "agent": agent}
            run["thread"] = threading.Thread(target=self.replay, args=(project, found["steps"], run), daemon=True)
            run["path"] = self.folder(project) / "runs" / row["id"]
            save(run["path"] / "run.json", row)
            host.audit(project, "scenario_run", by=row["by"], name=found["name"], run=row["id"])
            run["thread"].start()

    def stop(self, project, agent):
        run = self.runs.get(project)
        if not run:
            raise ValueError("No scenario is running")
        if agent and not run["agent"]:
            raise ValueError("The owner started this run.")
        run["stop"].set()

    def replay(self, project, steps, run):
        row, target, extra = run["row"], run["row"]["target"], {}
        try:
            if target != "browser":
                self.call(project, target, "open", run["agent"])
                self.until(run, lambda: self.call(project, target, "status")["input"] != "starting", OWNER, "The device did not get ready for touch.")
            for number, step in enumerate(steps, 1):
                if step["do"] != "launch":  # Before it, another app is in front.
                    self.ready(project, run)
                self.step(project, run, step)
                time.sleep(.3)  # Lets a page or app start what this step causes.
                self.ready(project, run)
                row["done"] = number
                if step["do"] == "check" or number == len(steps):
                    self.capture(project, run, f"step-{number:03}.png")
            row["state"] = "passed"
        except Stopped:
            row["state"] = "stopped"
        except Exception as error:  # A replay that cannot go on is a failed run with evidence, never a lost thread.
            row.update(state="failed", problem=(str(error) if type(error) is ValueError else "ADM could not finish this step.")[:400])
            with contextlib.suppress(Exception):
                extra = self.scene(project, run)
        row["seconds"] = round(time.time() - row["started"], 1)
        save(run["path"] / "run.json", {**row, **extra})
        self.runs.pop(project, None)
        for old in sorted((self.folder(project) / "runs").glob("*/run.json"), reverse=True)[RUNS:]:
            shutil.rmtree(old.parent, ignore_errors=True)

    @staticmethod
    def until(run, ready, seconds, problem):
        deadline = time.monotonic() + seconds
        while not (found := ready()):
            if run["stop"].wait(.2):
                raise Stopped
            if time.monotonic() > deadline:
                raise ValueError(problem)
        return found

    def private(self, project, target):
        manager = self.managers["browser" if target == "browser" else "device"]
        view = manager.items.get(profiles.chosen(project) if target == "browser" else manager.key(project, {"device": target}))
        if not view or not view.running():
            return False
        return (view if target == "browser" else view.driver).private()

    def ready(self, project, run):
        """Wait while the owner has something to do: a private page, or a change ADM holds."""
        target, row = run["row"]["target"], run["row"]
        busy = lambda: self.private(project, target) or target == "browser" and self.call(project, target, "status").get("held")
        if run["stop"].is_set():
            raise Stopped
        if busy():
            row["state"] = "waiting"
            self.until(run, lambda: not busy(), OWNER, "The owner did not finish the sign-in, or did not decide about a change, in time.")
            row["state"] = "running"

    def holds(self, project, target, kind, text, agent):
        found = self.call(project, target, "check", agent, kind=kind, text=text)["holds"]
        return found

    def step(self, project, run, step):
        target, agent, do = run["row"]["target"], run["agent"], step["do"]
        call = lambda operation, **fields: self.call(project, target, operation, agent, **fields)
        if do == "owner":
            return
        if do == "check":
            problem = {"shows": f"“{step['text']}” {MISSING}", "hides": f"“{step['text']}” is still on the screen", "address": f"The address does not contain “{step['text']}”"}[step["kind"]]
            self.until(run, lambda: self.holds(project, target, step["kind"], step["text"], agent), PATIENCE, problem + ".")
        elif do in ("click", "fill") and "element" in step:
            name = step["element"].get("name") or step["element"].get("text") or step["element"].get("id") or step["element"].get("tag")
            self.until(run, lambda: self.tap(call, step["element"]), PATIENCE, f"“{name}” {MISSING}, so ADM could not use it.")
            if do == "fill":
                call("key", key="SelectAll")
                call("type", text=step["text"])
        elif "at" in step:
            width, height = self.call(project, target, "status")["size"]
            values = [round(value * (height if number % 2 else width)) for number, value in enumerate(step["at"])]
            call(do, **dict(zip({"click": ("x", "y"), "click_element": ("x", "y"), "drag": ("x", "y", "x2", "y2"), "scroll": ("x", "y", "dx", "dy")}[do], values)))
        elif do == "launch":
            import adm_devices
            from adm_worker import configured_env
            adm_devices.operate(project, "launch", target, {}, configured_env(), agent=agent)
        elif do == "type" and target != "browser":
            call("enter", text=step["text"])
        else:
            call(do, **{k: v for k, v in step.items() if k != "do"})

    @staticmethod
    def tap(call, element):
        return call("click_on", element=element).get("found")

    # Evidence.

    def capture(self, project, run, name):
        """Never a picture of a private page, also when it became private meanwhile."""
        target = run["row"]["target"]
        if self.private(project, target):
            return
        shot = self.call(project, target, "screenshot", run["agent"])
        if not self.private(project, target):
            (run["path"] / name).write_bytes(adm_live.base64.b64decode(shot["png"]))

    def scene(self, project, run):
        target, agent = run["row"]["target"], run["agent"]
        if self.private(project, target):
            return {}
        self.capture(project, run, "failure.png")
        if target != "browser":
            found = {"screen": self.call(project, target, "texts", agent)["text"]}
            with contextlib.suppress(ValueError):
                found["logs"] = self.call(project, target, "logs", agent)["lines"][-100:]
            return found
        page = self.call(project, target, "inspect", agent)
        return {"screen": page["text"][:3000], "address": page["url"], "messages": self.call(project, target, "console", agent)["messages"][-30:],
                "requests": self.call(project, target, "network", agent)["requests"][-50:]}

    def evidence(self, project, agent, run):
        path = self.run_folder(project, run)
        row = json.loads((path / "run.json").read_text())
        self.may(project, row["target"], agent)
        return {**row, "pictures": sorted((p.name for p in path.glob("*.png")), key=lambda n: (n == "failure.png", n))}

    def picture(self, project, agent, run, name):
        path = self.run_folder(project, run)
        self.may(project, json.loads((path / "run.json").read_text())["target"], agent)
        if not PICTURE.fullmatch(name) or not (path / name).is_file():
            raise ValueError("This picture no longer exists")
        return {"png": adm_live.base64.b64encode((path / name).read_bytes()).decode()}
