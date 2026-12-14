"""Retain compiler outputs before verification and recover them without recompiling."""
import contextlib
import os
import json
import pathlib
import shutil
import time

import adm_android as android
from adm_store import ROOT, SHA, database, digest_file, integer, project_row, put_setting, setting


@contextlib.contextmanager
def stage_receipt(runner, job, name, command=None):
    def record(status, **fields):
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            key = "build_stages:" + str(job["id"])
            rows = setting(db, key, [])
            receipt.update(status=status, **fields)
            put_setting(db, key, [row for row in rows if (row["attempt"], row["stage"]) !=
                                  (receipt["attempt"], name)][-49:] + [receipt])

    receipt = {"attempt": job["attempt"], "stage": name, "started": time.time()}
    if command:
        receipt["executable"] = runner.redact(pathlib.Path(command[0]).name)
    record("running")
    try:
        yield
    except Exception as error:
        from adm_process import Cancelled, Failed
        detail = runner.redact(str(error))[:500] if isinstance(error, (ValueError, Failed, Cancelled)) else type(error).__name__
        record("cancelled" if isinstance(error, Cancelled) else "failed", finished=time.time(), detail=detail)
        raise
    else:
        record("passed", finished=time.time())


def retain(job, project, apks, work):
    """Register one complete receipt after every artifact copy is committed."""
    folder = work / "compiled" / str(job["attempt"])
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    files = []
    for index, apk in enumerate(apks, 1):
        target = folder / f"{index}.apk"
        temporary = target.with_suffix(".tmp")
        with apk.open("rb") as source, temporary.open("wb") as destination:
            shutil.copyfileobj(source, destination)
            destination.flush()
            os.fsync(destination.fileno())
        temporary.replace(target)
        files.append({"path": str(target), "sha256": digest_file(target), "name": apk.name})
    with database() as db:
        put_setting(db, "compiled_apks:" + str(job["id"]),
                    {"attempt": job["attempt"], "sha": job["sha"], "revision": project.get("revision"), "files": files})
    return [pathlib.Path(item["path"]) for item in files]


def stage(job, project, apk, work):
    return retain(job, project, [apk], work)[0]


def retained(db, job):
    evidence = setting(db, "compiled_apks:" + str(job["id"]))
    if evidence and evidence["attempt"] == job["attempt"] and evidence["sha"] == job["sha"]:
        return evidence["files"]
    return []


def checkout(project):
    from adm_sources import checkout as source_checkout
    return source_checkout(ROOT, project)


def candidates(db, project, job):
    evidence = retained(db, job)
    if evidence:
        return [{**item, "source": "compile_receipt"} for item in evidence]
    if not job["started"] or not job["finished"]:
        return []
    # Old workers had no compiled receipt. Require a successful Gradle marker,
    # no later job on this checkout, and validate the live checkout and file time again.
    if not db.execute("SELECT 1 FROM logs WHERE job=? AND ltrim(message) LIKE 'BUILD SUCCESSFUL%' LIMIT 1", (job["id"],)).fetchone():
        return []
    if db.execute("SELECT 1 FROM jobs WHERE project=? AND started>? AND kind IN ('auto','build','tests','preflight','publish','rollback','rollout','reconcile','classify_ota','device_lab')",
                  (project["id"], job["started"])).fetchone():
        return []
    outputs = project["artifacts"]
    if not outputs and project["adapter"] in {"android", "expo", "react-native"}:
        native = pathlib.Path(project["directory"]) / ("." if project["adapter"] == "android" else "android")
        outputs = [str(native / "app/build/outputs/apk/release/app-release.apk")]
    root = checkout(json.loads(job["snapshot"]))
    items = []
    for output in outputs:
        path = root / output
        if (path.suffix == ".apk" and path.is_file() and path.resolve() == path
                and job["started"] <= path.stat().st_mtime <= job["finished"]):
            items.append({"path": str(path), "name": path.name, "source": "legacy_gradle_output"})
    return items


def source(db, project, job_id):
    integer(job_id, 1, 2**53 - 1, "Build job")
    job = db.execute("""SELECT * FROM jobs WHERE id=? AND project=? AND state='failed'
                      AND kind IN ('build','auto') AND sha IS NOT NULL""", (job_id, project["id"])).fetchone()
    if not job or not SHA.fullmatch(job["sha"]):
        raise ValueError("Select a failed Android build with a recorded source commit")
    previous = json.loads(job["snapshot"])
    if any(previous[key] != project[key] for key in ("repo", "directory", "adapter", "android", "ota", "artifacts")):
        raise ValueError("The configured artifact path or release identity changed after compilation")
    return job


def inventory(project):
    with database() as db:
        current = project_row(db, project)
        rows = db.execute("""SELECT id FROM jobs WHERE project=? AND state='failed'
                           AND kind IN ('build','auto') AND sha IS NOT NULL ORDER BY id DESC LIMIT 30""", (project,)).fetchall()
        result = []
        for row in rows:
            try:
                job = source(db, current, row["id"])
                outputs = candidates(db, current, job)
            except (ValueError, OSError):
                continue
            if outputs:
                result.append({"job": job["id"], "sha": job["sha"], "files": [item["name"] for item in outputs],
                               "source": outputs[0]["source"]})
        history = [dict(row) for row in db.execute("""SELECT id,sha,state,detail,finished,json_extract(request,'$.source_job') AS source_job
                    FROM jobs WHERE project=? AND kind='recover_apk' ORDER BY id DESC LIMIT 30""", (project,))]
    return {"candidates": result, "history": history}


def run(runner, project, job, request, work, clean, version_guard, record):
    with database() as db:
        current = project_row(db, project["id"])
        old = source(db, current, request["source_job"])
        options = candidates(db, current, old)
    if old["sha"] != request["sha"] or not options:
        raise ValueError("No compiled APK is recoverable for that failed attempt")
    records = []
    for index, item in enumerate(options, 1):
        runner.check()
        path = pathlib.Path(item["path"])
        root = checkout(json.loads(old["snapshot"])) if item["source"] == "legacy_gradle_output" else ROOT / "artifacts" / str(old["id"])
        if (not path.is_file() or path.resolve() != path or not path.is_relative_to(root)
                or (item["source"] == "compile_receipt" and "compiled" not in path.relative_to(root).parts[:-1])):
            raise ValueError("Compiled APK path is missing or linked")
        if item["source"] == "legacy_gradle_output":
            clean(runner, root, old["sha"])
        dest = work / f"recovered-{index}.apk"
        shutil.copyfile(path, dest)
        digest = digest_file(dest)
        if digest != (item.get("sha256") or digest_file(path)):
            raise ValueError("Compiled APK no longer matches its source checksum")
        if current["adapter"] == "expo" and current["ota"]["project"]:
            info = android.expo_apk(runner, work, dest, current)
        else:
            info, _ = android.inspect(runner, work, dest, current["android"])
        if not info["version_name"]:
            raise ValueError("The signed APK does not contain a supported Android version name")
        if digest_file(dest) != digest:
            raise ValueError("APK changed during verification")
        records.append((dest, {**info, "recovered_from": old["id"], "compiled_source": item["source"],
                               "verification": {"package_signature": True, "checksum": digest,
                                                "expo_runtime": info.get("runtime"), "at": time.time()}}))
    runner.check()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if (db.execute("SELECT cancel FROM jobs WHERE id=?", (job["id"],)).fetchone()["cancel"]
                or project_row(db, project["id"])["revision"] != current["revision"]):
            raise ValueError("Recovery authorization or project settings changed")
        version_guard(db, current, old["sha"], [info for _, info in records])
        for path, info in records:
            record(db, job, path, "apk", info)
        detail = f"Verified {len(records)} recovered APK(s) from job #{old['id']} without recompiling. Review the original test receipt."
        db.execute("UPDATE jobs SET state='success',detail=?,finished=? WHERE id=?", (detail, time.time(), job["id"]))
    return detail
