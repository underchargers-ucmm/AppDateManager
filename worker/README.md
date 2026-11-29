# Local worker and MCP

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

## MCP

Use Python 3.11+ and a virtual environment. Point the MCP client to the absolute paths of the environment's Python and `worker/mcp_server.py`. In an installed app, the script is under `/Applications/AppDateManager.app/Contents/Resources/worker/`.

```sh
python3 -m venv .venv
.venv/bin/pip install -r worker/requirements-mcp.txt
.venv/bin/python worker/mcp_server.py
```

Default tools read local project metadata, queue state, redacted logs, and receipts. `detect_changes` compares the last fetched commit to the last accepted build or update. Grant writes per tool and per project to a trusted MCP client.

```sh
.venv/bin/python worker/mcp_server.py --project PROJECT_ID --allow fetch_repository --allow run_tests --allow start_build --allow cancel_build
```

`publish_ota` and `rollback_release` require their own grants and an approval for the exact SHA and channel. The server exposes stdio only. It has no shell or credential access tools.


## Remote desktop control (next release, initial implementation)

The desktop and MCP continue to share the existing worker database. The project-scoped UI
mailbox is not an OS-wide input driver. For a future installed bundle containing protocol
revision 3, retain the existing explicit project and operation grants, add
`--allow control_adm_ui`, restart the existing tunnel, and refresh its tool discovery.
On the actual desktop, select the authorized project and turn on **Remote UI** in the header.
Uncheck it to stop accepting new remote desktop commands. The app must be open on a supported
page; credentials, release approvals, settings and active dialogs are not remote-controlled.

- `get_adm_ui_status(project)`: enabled/connected status, safe page and command receipt.
- `control_adm_ui(project, "navigate", "Live Logs")`: navigate the actual desktop.
- `control_adm_ui(project, "log_filter", "error")`: open Live Logs and update its real input.
- `search_build_logs(project, job, query, after=0, limit=100)`: search persisted redacted logs
  independently of the desktop's last 5,000 loaded lines.

Only one command can be in flight per project. Commands expire after 15 seconds, require
a live desktop heartbeat, and are not replayed after dispatch. "Applied" means the desktop
accepted the state change, not screenshot-confirmed visual success. Do not submit secrets
as log search terms. The first implementation does not expose arbitrary clicks, pointer
coordinates, screenshots, system-wide Accessibility control, or file/gallery operations.

Expo builds using the built-in adapter now resolve the actual Expo application config
before running configured tests and native generation, and stop on invalid configuration
or package mismatch without repeatedly retrying. No resolved config values are emitted.
Custom build commands are unchanged. Fix the required project inputs before retrying.

Focused regression tests: `cd worker && python3 -m unittest test_remote_ui_preflight.py`.
A signed desktop release and real macOS UI/MCP smoke test are required before declaring
these capabilities available on an installed app.
