#!/usr/bin/env python3
"""Build a signed macOS update and stage assets locally; never publish automatically."""
import argparse
import base64
import hashlib
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO = "underchargers-ucmm/AppDateManager"

def smoke_bundle(app):
    worker = app / "Contents/Resources/worker/adm_worker.py"
    if not worker.is_file():
        raise SystemExit("Signed bundle is missing its Python worker.")
    with tempfile.TemporaryDirectory(prefix="adm-release-smoke-") as state:
        env = {**os.environ, "ADM_DATA_DIR": state, "PYTHONDONTWRITEBYTECODE": "1"}
        for name in ("PYTHONPATH", "PYTHONHOME", "TAURI_SIGNING_PRIVATE_KEY", "TAURI_SIGNING_PRIVATE_KEY_PASSWORD"):
            env.pop(name, None)
        def call(action, data=None):
            result = subprocess.run([sys.executable, str(worker), "call"], env=env, text=True,
                                    input=json.dumps({"action": action, "data": data or {}}),
                                    capture_output=True, check=True, timeout=30)
            response = json.loads(result.stdout)
            if "ok" not in response:
                raise SystemExit("Bundled-worker smoke failed: " + action)
            return response["ok"]
        overview = call("overview")
        update = call("self_update_status")
        if update["pending"] is not None or update["migration"]["to"] != 3:
            raise SystemExit("Bundled worker database migration smoke failed.")
        if not overview or overview["projects"] or overview["jobs"]:
            raise SystemExit("Isolated bundled-worker overview failed.")
        project = call("save", {"project": {"name": "Release smoke fixture", "repo": state}})
        project_id = project["id"]
        if call("regression_status", {"project": project_id})["revision"] != 0:
            raise SystemExit("Bundled regression registry smoke failed.")
        if call("cloud_status")["signed_in"]:
            raise SystemExit("Cloud must be signed out in a fresh isolated bundle.")
        browser = call("browser_status", {"project": project_id})
        if browser["enabled"] or any(x["state"]!="empty" for x in browser["profiles"].values()):
            raise SystemExit("Browser automation and retained profiles must be disabled/empty by default.")
        if call("device_lab_preview_status", {"project": project_id})["enabled"]:
            raise SystemExit("Live video sharing must be disabled by default.")
        access = call("save_project_access", {"project": project_id, "profile": "full_development",
                                              "revision": 0, "confirmed": True})
        expected = {"classify_ota", "interactive_terminal", "read_project_keys", "recover_artifact",
                    "run_assigned_device", "validate_project_keys"}
        if not expected <= set(access["automatic"]) or "publish_ota" in access["automatic"]:
            raise SystemExit("Bundled Full Development Access policy failed.")
        permissions = call("mcp_permissions_status", {"profile": "release-smoke"})
        if ("read_regression_guard" not in permissions["routine"]
                or not {"run_browser_lab","manage_device_video","verify_retained_oauth_session"}<=set(permissions["approval"])):
            raise SystemExit("Bundled permission catalog is incomplete.")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-key", required=True, type=pathlib.Path)
    parser.add_argument("--notes", required=True, type=pathlib.Path)
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        raise SystemExit("Run this release script with Python 3.11 or newer.")
    if platform.system() != "Darwin":
        raise SystemExit("Build on the release Mac.")
    if not os.environ.get("TAURI_SIGNING_PRIVATE_KEY"):
        raise SystemExit("Set TAURI_SIGNING_PRIVATE_KEY locally, never in Git or chat.")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip():
        raise SystemExit("Use a clean committed source tree, including Cargo.lock.")
    key = args.public_key.read_text().strip()
    if not key:
        raise SystemExit("Missing public key.")
    config = json.loads((ROOT / "src-tauri/tauri.conf.json").read_text())
    version = config["version"]
    package = json.loads((ROOT / "package.json").read_text())
    package_lock = json.loads((ROOT / "package-lock.json").read_text())
    cargo = (ROOT / "src-tauri/Cargo.toml").read_text()
    lock = (ROOT / "src-tauri/Cargo.lock").read_text()
    if (package["version"] != version or package_lock["version"] != version
            or package_lock["packages"][""]["version"] != version
            or f'name = "appdatemanager"\nversion = "{version}"' not in cargo
            or f'name = "appdatemanager"\nversion = "{version}"' not in lock):
        raise SystemExit("Synchronize ADM version across npm, Tauri and Cargo manifests.")
    resources = config["bundle"]["resources"]
    missing = [path.name for path in (ROOT / "worker").glob("*.py")
               if resources.get("../worker/" + path.name) != "worker/" + path.name]
    if missing:
        raise SystemExit("Missing bundled worker resources: " + ", ".join(missing))
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise SystemExit("Use a stable version.")
    arch = {"arm64": "aarch64", "x86_64": "x86_64"}.get(platform.machine())
    if not arch:
        raise SystemExit("Unsupported Mac architecture.")
    env = {**os.environ, "ADM_UPDATER_PUBLIC_KEY": key}
    with tempfile.TemporaryDirectory() as temp:
        overlay = pathlib.Path(temp) / "tauri-release.json"
        overlay.write_text(json.dumps({"bundle": {"createUpdaterArtifacts": True}, "plugins": {"updater": {"pubkey": key}}}))
        subprocess.run(["npm", "ci"], cwd=ROOT, check=True)
        subprocess.run(["cargo", "metadata", "--locked", "--manifest-path", "src-tauri/Cargo.toml", "--format-version", "1"], cwd=ROOT, check=True, stdout=subprocess.DEVNULL)
        test_env = {key: value for key, value in os.environ.items()
                    if key not in ("TAURI_SIGNING_PRIVATE_KEY", "TAURI_SIGNING_PRIVATE_KEY_PASSWORD")}
        test_env["PYTHONPATH"] = str(ROOT / "worker")
        subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "worker/tests"],
                       cwd=ROOT, env=test_env, check=True)
        subprocess.run(["npm", "run", "tauri", "build", "--", "--bundles", "app,dmg", "--config", str(overlay)], cwd=ROOT, env=env, check=True)
    macos = ROOT / "src-tauri/target/release/bundle/macos"
    smoke_bundle(macos / "AppDateManager.app")
    artifact = macos / "AppDateManager.app.tar.gz"
    signature_path = artifact.with_name(artifact.name + ".sig")
    if not artifact.is_file() or not signature_path.is_file():
        raise SystemExit("Signed updater artifact missing.")
    signature = signature_path.read_text().strip()
    if not signature:
        raise SystemExit("Signed updater signature is empty.")
    decoded = base64.b64decode(signature, validate=True).decode()
    comment = next((line.removeprefix("trusted comment: ") for line in decoded.splitlines()
                    if line.startswith("trusted comment: ")), "")
    if "version:" + version not in comment.split("\t"):
        raise SystemExit("Verify the CLI generated a version-bound signature before publication.")
    output = ROOT / "dist/desktop-release" / version
    output.mkdir(parents=True, exist_ok=True)
    name = f"AppDateManager-{arch}.app.tar.gz"
    shutil.copy2(artifact, output / name)
    (output / (name + ".sig")).write_text(signature)
    manifest = {"version": version, "notes": args.notes.read_text(), "platforms": {
        "darwin-" + arch: {"url": f"https://github.com/{REPO}/releases/download/v{version}/{name}", "signature": signature}
    }}
    (output / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    images = list((macos.parent / "dmg").glob(f"AppDateManager_{version}_*.dmg"))
    if len(images) != 1:
        raise SystemExit("Expected exactly one DMG for the signed release version.")
    image_name = f"AppDateManager-{arch}.dmg"
    shutil.copy2(images[0], output / image_name)
    if sha256(artifact) != sha256(output / name) or sha256(images[0]) != sha256(output / image_name):
        raise SystemExit("Staged artifact checksum differs from the native build.")
    entries = [f"{sha256(output / file)}  {file}" for file in (name, name + ".sig", "latest.json", image_name)]
    (output / "SHA256SUMS").write_text("\n".join(entries) + "\n")
    print("Commit:", subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip())
    print("Staged only:", output)

if __name__ == "__main__":
    main()
