# AppDateManager 0.5.1

## Build one signed app and DMG

Use the release Mac with Xcode Command Line Tools, Rust, Node, Python 3.11 or newer, and the existing ADM updater key. The same release script runs the worker suite, builds the native app and DMG, runs the bundled-worker smoke check, and stages the signed update archive and manifest locally.

```zsh
cd /absolute/path/to/AppDateManager
git switch main
git pull --ff-only origin main
git rev-parse HEAD
python3.12 -m venv "$HOME/.venvs/adm-release-0.5.1"
source "$HOME/.venvs/adm-release-0.5.1/bin/activate"
python -m pip install -r worker/requirements-mcp.txt
export TAURI_SIGNING_PRIVATE_KEY="$HOME/.adm-updater.key"
read -rs 'TAURI_SIGNING_PRIVATE_KEY_PASSWORD?ADM updater key password: '
export TAURI_SIGNING_PRIVATE_KEY_PASSWORD
python scripts/build-desktop-release.py --public-key "$HOME/.adm-updater.key.pub" --notes docs/RELEASE_0_5_1.md
unset TAURI_SIGNING_PRIVATE_KEY_PASSWORD TAURI_SIGNING_PRIVATE_KEY
```

Run the build from a clean worktree. The app is under `src-tauri/target/release/bundle/macos/`. The DMG is staged at `dist/desktop-release/0.5.1/AppDateManager-aarch64.dmg` or `AppDateManager-x86_64.dmg`. The script does not publish assets. Developer ID signing and notarization depend on the release Mac's configuration.

## Replace ADM 0.5.0 safely

1. In the old ADM, finish or cancel queued work, wait for running and publishing work, pause the queue, and turn off **Start worker at login** if enabled. Quit ADM from its menu bar. If the ADM Homebrew tunnel is running, stop it locally. The commands below also check the current and historical login agent labels. A label that is absent or unloaded can report that the service was not found.
2. Review the process list. If a worker, PTY broker, or hand-started ADM MCP server remains, stop the verified PID with `kill -TERM PID`, then recheck. Repeat only for a process whose command belongs to ADM. Preserve the state directory and its WAL.
3. Snapshot the stopped database. Both database checks below must succeed and the foreign-key check must print zero. Keep this snapshot and the previous app bundle until acceptance.
4. Open the signed DMG and replace the app at **/Applications/AppDateManager.app**. Launch it. In **Settings → AppDateManager updates**, check the migration receipt and confirm the worker is running. Restore optional login startup, then start the same tunnel if you stopped it. Check **Settings → MCP permissions** and call `get_adm_capabilities` to verify bundle 0.5.1 and protocol 6.
5. Open **Projects → Access** for each explicitly authorized project. Choose **Full Development Access**, review the listed permissions, and save. Check the resulting grants in MCP. The profile is stored in SQLite and takes effect on the next request. A reconnect may be necessary if the caller caches the tool catalog.
6. Compare project, job, artifact, release, and credential metadata against the backup, then validate Android signing and inspect **APK recovery** before starting a new build. Resume the queue after verification.

```zsh
# Run the Homebrew command only if this is the active ADM tunnel.
brew services stop openai/tools/tunnel-client
launchctl bootout "gui/$(id -u)/com.underchargers.appdatemanager.worker"
launchctl bootout "gui/$(id -u)/com.underchargers.adm.worker"
ps -axo pid,command | grep -E '[a]dm_worker\.py worker|[a]dm_shell\.py serve|[m]cp_server\.py'
```

After the process check, back up the standard installed state path.

```zsh
adm_state="$HOME/Library/Application Support/com.underchargers.appdatemanager"
(
  umask 077
  cd "$adm_state" || exit 1
  mkdir -p database-backups
  adm_backup="database-backups/pre-0.5.1-$(date +%Y%m%d-%H%M%S).sqlite"
  /usr/bin/sqlite3 -bail jobs.sqlite ".backup $adm_backup" || exit 1
  /usr/bin/sqlite3 -bail "$adm_backup" 'PRAGMA integrity_check; SELECT count(*) FROM pragma_foreign_key_check;'
)
open /Applications/AppDateManager.app
# Run this only if the existing ADM Homebrew tunnel was stopped for the upgrade.
brew services start openai/tools/tunnel-client
```

Keep every credential value in Keychain. The snapshot captures SQLite records and Keychain references. If the old app must be investigated, point it to an isolated copy of the matching pre-upgrade state and keep its automation paused.

## Acceptance on the Mac

| Area | Evidence to collect |
| --- | --- |
| Migration | Schema 3, SQLite integrity check `ok`, zero foreign-key violations, and matching record counts against the pre-install snapshot. Review the job restoration receipt if present. |
| Permissions and keys | MCP protocol 6 and six development operations on the approved projects. Local signing preflight should return `verified` and `key_password: passed`. |
| APK recovery | In TSKR, select job #43 if listed. Confirm source `0d712a2c228f44144ed29277a8d35f21b5c6520d`, artifact checksum, signed package, certificate pins, version code/name, and non-debuggable manifest. The recovery job validates the existing bytes and keeps the old job receipt. |
| Terminal | Open a project shell, run `git status --short` and an interactive prompt, inspect exit status, and verify scope against a disposable sibling checkout. |
| Devices | Install the verified APK on assigned test devices. Run the Client/Tasker scenario on the dedicated emulator pair and on two authorized physical phones. Verify reconnect, evidence and emulator-only capability checks. |
| Regression Guard | Select a fixture project with a protected dependency and required tests. Confirm the exact reviewed commit is required both for validation and for pinning. |
| Releases | Classify a disposable project against a verified installed baseline. Exercise publication and rollback only on an approved disposable target with exact local approval. |

For further signed upgrades and interrupted update recovery, see [Desktop updates](DESKTOP_UPDATES.md).
