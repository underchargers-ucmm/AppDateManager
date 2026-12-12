# AppDateManager 0.5.6

## Changes

- Projects can enroll Remote Git, Local Git, Git Bundle, Local Folder, and ZIP Archive sources. They use the existing ADM pipeline with a pinned commit or managed snapshot.
- Local source intake uses explicit path consent. Projects shows verification, saved enrollment, independent workspace preparation, source history, and exact-revision execution approval.
- Projects and the enrollment form support scoped Desktop UI Bridge evidence. The capture masks local paths, project names, configuration values, revision identifiers, and detailed errors. Enrollment submission remains a local action.
- Artifact records include the project, source type and revision, build configuration, application version when available, signing status, SHA-256, and timestamp.
- SQLite stays on schema 3 and the MCP protocol stays on revision 6. Existing project records and queued job snapshots still load. Source receipts, pending imports, and execution approvals use the existing settings table. Managed source objects live under the ADM state directory in sources/. No cloud migration is required.

See [Independent sources](SOURCE_MANAGEMENT.md) for enrollment, handoffs, and TRIF.

## Build and verify on the ARM64 release Mac

Use a clean checkout at the approved 0.5.6 commit on main, with Python 3.11 or newer, Xcode, Rust, Node, and the original updater signing key. Review the existing [desktop release prerequisites](RELEASE_0_5_1.md). Use the established signing key and public key files. The commands below assume their existing names from that procedure.

~~~zsh
git switch main
git pull --ff-only origin main
git status --short
git rev-parse HEAD
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r worker/requirements-mcp.txt
npm ci
npm run build
cargo check --locked --manifest-path src-tauri/Cargo.toml
export TAURI_SIGNING_PRIVATE_KEY="$HOME/.adm-updater.key"
read -rs 'TAURI_SIGNING_PRIVATE_KEY_PASSWORD?ADM updater key password: '
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD
python scripts/build-desktop-release.py --public-key "$HOME/.adm-updater.key.pub" --notes docs/RELEASE_0_5_6.md
unset TAURI_SIGNING_PRIVATE_KEY_PASSWORD TAURI_SIGNING_PRIVATE_KEY
~~~

The release script runs the worker tests and the isolated bundled-worker smoke, then stages the signed .app.tar.gz, its .sig, latest.json, and the DMG in dist/desktop-release/0.5.6/. Compare the reported commit with the approved main SHA.

~~~zsh
release_dir=dist/desktop-release/0.5.6
hdiutil verify "$release_dir/AppDateManager-aarch64.dmg"
(cd "$release_dir" && shasum -a 256 -c SHA256SUMS)
~~~

For independent signature verification with an existing Minisign installation, decode the Tauri public key and signature to temporary files and verify the archive against the trusted key. Confirm latest.json declares 0.5.6 and darwin-aarch64 and contains the archived asset's signature. Store the staged files and checksum manifest locally for review.

~~~zsh
release_dir=dist/desktop-release/0.5.6
verify_dir=$(mktemp -d)
python - "$HOME/.adm-updater.key.pub" "$release_dir/AppDateManager-aarch64.app.tar.gz.sig" "$verify_dir" <<'PY'
import base64
from pathlib import Path
import sys
pubkey, signature, folder = map(Path, sys.argv[1:])
for source, name in ((pubkey, "updater.pub"), (signature, "updater.sig")):
    (folder / name).write_bytes(base64.b64decode(source.read_bytes().strip(), validate=True))
PY
minisign -Vm "$release_dir/AppDateManager-aarch64.app.tar.gz" -p "$verify_dir/updater.pub" -x "$verify_dir/updater.sig"
~~~

## Install and restart MCP after Owner approval

1. Verify the DMG and its SHA-256. Finish active ADM jobs, pause the queue, and record the running ADM worker and Homebrew/Work tunnel services.
2. Quit ADM, stop its active worker and configured MCP tunnel services, and back up the SQLite database. Follow the service identification and database backup steps in the [signed installation procedure](RELEASE_0_5_1.md). Keep the previous app and matching backup together.
3. Open the verified DMG and replace /Applications/AppDateManager.app. Launch ADM, verify the existing projects and queue, and restore the previously enabled worker login setting and tunnel services.
4. For the existing Homebrew tunnel, use brew services start openai/tools/tunnel-client if it was stopped. For the existing Work launch agent, if installed and previously running, use launchctl bootstrap "gui/$(id -u)" "$HOME/Library/LaunchAgents/com.adm.tunnel-work.plist" after bootout. If it stayed loaded, use launchctl kickstart -k "gui/$(id -u)/com.adm.tunnel-work". Reconnect clients to refresh tool discovery.
5. Check get_adm_capabilities for installed and bundled version 0.5.6 and protocol 6. Verify the same four existing projects and their original grants. Resume the queue after checking worker health.

Before real handoffs, exercise all five source forms on disposable source and use the actual Projects bridge to inspect the form, idle and submitting states, and redacted screenshot. On assigned test devices, exercise signed Android APK/AAB verification, stream install, emulator QA, and development-signed iOS installation where applicable. Keep release publication and production device acceptance under their existing approval procedures.
