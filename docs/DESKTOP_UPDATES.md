# ADM desktop updates

For the first v0.5.1 upgrade from v0.5.0, use the [signed install procedure](RELEASE_0_5_1.md). Later releases can use **Settings → AppDateManager updates**. Tauri checks the version-bound updater signature and the exact approved version before extracting the new bundle.

## Update sequence

1. Download and verify the approved signed release. Reserve the queue transactionally once all queued, running, and publishing jobs have finished. Record the prior pause state and the exact bundle version expected after install.
2. Identify the configured login worker and Homebrew tunnel. Quiesce the login agent, then stop the matching worker and wait for its lock to clear. ADM checks PID, owner and command before sending a stop signal. The lock also accounts for supervised job processes.
3. Write a private SQLite backup from the committed state and check its integrity and foreign keys. Keep the queue paused while Tauri installs and restarts.
4. The target bundle migrates the database, repeats health checks, reconciles the launch agent's configured program, and starts the worker from the bundled resources. The installed version, schema, PID and lock must match before the queue can resume.
5. Refresh the configured Homebrew service if it was running at preparation. MCP reports the loaded version and live per-project grants. **Settings → MCP permissions** distinguishes a restarted service from a verified response. Resume the prior queue state only after local health checks pass.

The SQLite schema protects upgrades made by this version and later compatible versions. Binaries released before this protection can still open SQLite when launched outside the managed installation. The 0.4.x worker that rewrote the schema and the 0.5.0 tunnel must be stopped before the first 0.5.1 migration. Keep old executables disconnected from the live state directory.

## Recovery

An interrupted preparation or installation leaves the queue held. **Settings → AppDateManager updates** shows the target version, phase, backup and available error. If preparation failed before install, resolve the failure and retry the same signed target. If the new bundle has started, choose **Retry health check** after resolving the local worker or tunnel issue. If the app cannot start, complete the same signed installation at the standard path and check for leftover ADM processes using the [release procedure](RELEASE_0_5_1.md).

Resolve a backup or migration error on a copy of SQLite and its companion files. Ambiguous job IDs or credential assignments require local review. Preserve the live state directory, all backups, and SQLite's WAL files. If a known-good older app is needed for investigation, run it on an isolated copy of the recorded matching pre-migration snapshot. A release rollback is a higher signed version built from reviewed source and compatible with the installed database schema.
