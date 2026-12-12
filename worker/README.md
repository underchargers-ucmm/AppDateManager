# Local worker and MCP

ADM can enroll and build from Remote Git, Local Git, Git Bundle, Local Folder, and ZIP Archive sources. See [Independent sources](../docs/SOURCE_MANAGEMENT.md) and the [0.5.6 release notes](../docs/RELEASE_0_5_6.md).

The desktop invokes the same worker control API used by the local stdio MCP server. This API writes jobs and reads status. Only the worker does builds and publishing. The worker owns an exclusive lock and SQLite stores job state, configuration, logs, artifacts, and receipts. The macOS data directory is `~/Library/Application Support/com.underchargers.appdatemanager`.

The old desktop's `projects.json` is imported with automation disabled into the new database. Old experimental worker receipts are retained in the SQLite `legacy_jobs` table. Stop an experimental worker started manually. If you installed its old launch agent, unload it before starting the desktop worker.

```sh
launchctl bootout "gui/$(id -u)/com.underchargers.adm.worker"
```

Use a stable installation location such as `/Applications/AppDateManager.app` before enabling the new login agent. Use **Settings** to pause, resume, restart, or enable/disable login startup. Pause holds pending work and the active job can finish. A shutdown during an Expo publish produces an uncertain receipt. Reconcile it before another update. Use the in-app menu bar icon to reopen the window.

For source development, the control protocol reads one JSON request from stdin and replies on stdout. The worker CLI uses the same SQLite path on macOS.

```sh
printf '%s\n' '{"action":"overview"}' | python3 worker/adm_worker.py call
python3 worker/adm_worker.py worker
```

## Database and worker compatibility

Schema 3 uses the existing `jobs.sqlite`. SQLite serializes schema changes and ADM holds the worker lock during the backup and transaction. A private, integrity-checked backup is created under `database-backups`. The migrator repairs the specific 0.4.x downgrade where the canonical jobs were renamed, the replacement table is empty, and the child foreign keys reference the archived table. An ambiguous repair leaves both sets of records intact and names the backup in the diagnostic. Keychain metadata migration reuses the legacy account identity and does not read or rewrite credential values.

Use the [v0.5.1 release procedure](../docs/RELEASE_0_5_1.md) to stop old worker, broker and tunnel processes before installing. See [Desktop updates](../docs/DESKTOP_UPDATES.md) for the update state machine and recovery.

## MCP

Use Python 3.11+ and a virtual environment. Point the MCP client to the absolute paths of the environment's Python and `worker/mcp_server.py`. In an installed app, the script is under `/Applications/AppDateManager.app/Contents/Resources/worker/`.

```sh
python3 -m venv .venv
.venv/bin/pip install -r worker/requirements-mcp.txt
.venv/bin/python worker/mcp_server.py
```

Read tools expose metadata, queue state, redacted logs, and receipts for granted projects. `detect_changes` compares the last fetched commit to the last accepted build or update. Grant writes per tool and per project to a trusted MCP client.

```sh
.venv/bin/python worker/mcp_server.py --project PROJECT_ID --allow fetch_repository --allow run_tests --allow start_build --allow cancel_build
```

`publish_ota` and `rollback_release` require their own grants and an approval for the exact SHA and channel. The server exposes stdio only. It has no shell or credential access tools.


## v0.4.0 scoped control

On the Mac, connect **Settings → MCP permissions** to the existing Homebrew tunnel once. The profile stores operation grants per project in the same worker database. Standalone stdio clients may use the flags above or point `--permission-profile` at a locally saved policy. `get_adm_capabilities` reports protocol, grants and project scopes. Release submission, rollback, distribution, and signing configuration retain explicit approval.

- `run_preflight(project, sha)` checks the pinned build input and toolchain. `get_build_status(job)` returns a failure class and scheduled recovery when applicable.
- `search_build_logs(project, job, query, after, limit)` queries persisted redacted lines. `inspect_artifact` checks identity and checksum. `export_artifacts` stores a local archive and manifest from explicit artifact IDs.
- `provision_emulators(project, image, camera)` queues a new dedicated AVD pair using a locally installed image. `run_device_lab` applies typed steps to a locally authorized pair. Its result contains evidence IDs, while the screenshot tool returns the captured image.
- `control_adm_ui` queues scoped actions on the visible AppDateManager window. Select the project and enable **Remote UI** locally. Use `get_adm_ui_status` to confirm an interaction, and `get_adm_ui_screenshot` to render the corresponding verified PNG before issuing the next operation.

See [the 0.4.0 release procedure](../docs/RELEASE_0_4_0.md) for installation and TSKR production inputs.
