"""Project-scoped artifact evidence and export bundles."""
import json
import pathlib
import shutil
import zipfile

from adm_store import ROOT, database, digest_file, encode, integer, project_row, setting

IDENTITY = ("package", "version_code", "version_name", "sha1", "sha256")
PROVENANCE = ("project_id", "source_type", "source_revision", "build_configuration",
              "application_version", "signing_status", "checksum_sha256", "build_timestamp")


def select(db, project, number):
    integer(number, 1, 2**53 - 1, "Artifact ID")
    row = db.execute("""SELECT a.id,a.job,a.project,a.kind,a.path,a.sha256,a.metadata,j.state,j.sha
                        FROM artifacts a JOIN jobs j ON j.id=a.job WHERE a.project=? AND a.id=?""",
                     (project, number)).fetchone()
    if row is None or row["state"] in ("queued", "running", "publishing"):
        raise ValueError("Artifact not found in a completed project job")
    if row["kind"].startswith("lab-") and setting(db, "device_lab_enabled:" + project, False) is not True:
        raise ValueError("Enable local evidence sharing for the device pair")
    if row["kind"].startswith("web-lab-"):
        import adm_web_lab
        if not adm_web_lab.config(db,project).get("enabled"):
            raise ValueError("Enable local Web Lab evidence sharing")
    if row["kind"].startswith("browser-"):
        import adm_browser
        if not adm_browser.config(db, project).get("enabled"):
            raise ValueError("Enable local Browser Lab evidence sharing")
    return row


def checked_path(row):
    path = pathlib.Path(row["path"])
    if not path.is_file() or path.resolve() != path or not any(path.is_relative_to(ROOT / folder) for folder in ("artifacts", "reports")):
        raise ValueError("Artifact is missing from ADM storage")
    if digest_file(path) != row["sha256"]:
        raise ValueError("The artifact checksum differs from its recorded receipt")
    return path


def describe(row):
    path = checked_path(row)
    metadata = json.loads(row["metadata"])
    return {"id": row["id"], "job": row["job"], "kind": row["kind"], "name": path.name,
            "bytes": path.stat().st_size, "sha": row["sha"], "sha256": row["sha256"],
            "android": {key: metadata.get(key) for key in IDENTITY} if row["kind"] in ("apk", "aab") else None,
            **({"provenance": {key: metadata.get(key) for key in PROVENANCE}} if "source_type" in metadata else {}),
            **({"ios": {key: metadata.get(key) for key in ("bundle_identifier", "team", "version", "build")}} if row["kind"] == "ios-app" else {})}


def inspect(project, number):
    with database() as db:
        project_row(db, project)
        row = select(db, project, number)
    return describe(row)


def request(db, project, numbers):
    if not isinstance(numbers, list) or not 1 <= len(numbers) <= 30 or any(type(n) is not int for n in numbers):
        raise ValueError("Choose 1–30 recorded artifact IDs")
    return {"ids": list(dict.fromkeys(select(db, project, number)["id"] for number in numbers))}


def export(runner, project, job, selection, work, record):
    with database() as db:
        rows = [select(db, project, number) for number in selection["ids"]]
    result = work / "adm-artifacts.zip"
    entries = []
    for row in rows:
        runner.check()
        entry = describe(row)
        entries.append({**entry, "file": f"{row['id']}/{entry['name']}"})
    if shutil.disk_usage(work).free < sum(entry["bytes"] for entry in entries) + 1_048_576:
        raise ValueError("Free enough storage for the selected artifact export")
    try:
        with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_STORED) as archive:
            for row, entry in zip(rows, entries):
                runner.check()
                archive.write(row["path"], entry["file"])
            archive.writestr("manifest.json", encode({"project": project, "job": job, "artifacts": entries}))
        runner.check()
        record(result, "artifact-export", {"count": len(entries)})
    except BaseException:
        result.unlink(missing_ok=True)
        raise
    return f"Exported {len(entries)} project artifact(s)"
