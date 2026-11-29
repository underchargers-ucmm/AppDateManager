#!/usr/bin/env python3
"""Build a signed macOS update and stage assets locally; never publish automatically."""
import argparse
import base64
import json
import os
import pathlib
import platform
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO = "underchargers-ucmm/AppDateManager"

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
        subprocess.run(["npm", "run", "typecheck"], cwd=ROOT, check=True)
        subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "worker/tests"], cwd=ROOT, check=True)
        subprocess.run(["npm", "run", "tauri", "build", "--", "--bundles", "app,dmg", "--config", str(overlay)], cwd=ROOT, env=env, check=True)
    macos = ROOT / "src-tauri/target/release/bundle/macos"
    artifact = macos / "AppDateManager.app.tar.gz"
    signature = artifact.with_name(artifact.name + ".sig").read_text().strip()
    if not artifact.is_file() or not signature:
        raise SystemExit("Signed updater artifact missing.")
    decoded = base64.b64decode(signature, validate=True).decode()
    if not any(line.startswith("trusted comment:") and ("version:" + version) in line for line in decoded.splitlines()):
        raise SystemExit("Verify the CLI generated a version-bound signature before publication.")
    output = ROOT / "dist/desktop-release" / version
    output.mkdir(parents=True, exist_ok=True)
    import shutil
    name = f"AppDateManager-{arch}.app.tar.gz"
    shutil.copy2(artifact, output / name)
    (output / (name + ".sig")).write_text(signature)
    manifest = {"version": version, "notes": args.notes.read_text(), "platforms": {
        "darwin-" + arch: {"url": f"https://github.com/{REPO}/releases/download/v{version}/{name}", "signature": signature}
    }}
    (output / "latest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print("Staged only:", output)

if __name__ == "__main__":
    main()
