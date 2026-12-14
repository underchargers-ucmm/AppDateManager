"""Pinned build and validation chains in ADM's existing job queue."""
from adm_store import ACTIVE, SHA, database, project_row, put_setting, queue, setting

STAGE_GRANTS = {"preflight": "run_preflight", "tests": "run_tests", "build": "start_build"}


def stages(values):
    if (not isinstance(values, list) or not 1 <= len(values) <= len(STAGE_GRANTS)
            or any(not isinstance(stage, str) or stage not in STAGE_GRANTS for stage in values)
            or len(set(values)) != len(values)):
        raise ValueError("Choose one or more distinct preflight, tests, or build stages")
    return values


def enqueue(db, project, sha, steps, artifact_format, submit=queue):
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise ValueError("Use the full pinned Git commit SHA for a validation chain")
    if not isinstance(artifact_format, str) or artifact_format not in {"apk", "aab", "qa-apk"}:
        raise ValueError("Choose an APK or AAB for the build stage")
    receipt = []
    for step in stages(steps):
        request = {"sha": sha}
        if step == "build" or artifact_format == "qa-apk":
            request["format"] = artifact_format
        if receipt:
            request["after_job"] = receipt[-1]["job"]
        job = submit(db, project, step, request)
        receipt.append({"job": job, "kind": step})
    batch = receipt[0]["job"]
    details = {"project": project["id"], "batch": batch, "sha": sha, "stages": receipt}
    put_setting(db, "project_batch:" + str(batch), details)
    return details


def skip_blocked(db, now):
    # Each follow-up waits for its immediate prerequisite. Repeat to propagate
    # a failure through the longest chain.
    for _ in range(len(STAGE_GRANTS) - 1):
        updated = db.execute(f"""UPDATE jobs AS followup
            SET state='skipped',finished=?,detail='Prerequisite did not succeed'
            WHERE followup.state='queued' AND EXISTS (
                SELECT 1 FROM jobs AS prerequisite
                WHERE prerequisite.id=json_extract(followup.request,'$.after_job')
                  AND prerequisite.state NOT IN {(*ACTIVE, 'success')}
            )""", (now,))
        if not updated.rowcount:
            break


def status(project, batch):
    with database() as db:
        project_row(db, project)
        receipt = setting(db, "project_batch:" + str(batch), None)
        if receipt is None or receipt["project"] != project:
            raise ValueError("Validation chain not found in this project")
        steps = []
        for step in receipt["stages"]:
            job = db.execute("SELECT state,detail,finished FROM jobs WHERE id=? AND project=?",
                             (step["job"], project)).fetchone()
            steps.append({**step, **dict(job)})
    return {**receipt, "stages": steps, "finished": all(step["state"] not in ACTIVE for step in steps)}
