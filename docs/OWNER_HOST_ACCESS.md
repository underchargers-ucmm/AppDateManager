# Owner Host Access (0.5.7)

ADM can act as the full development bridge between authorized AI connections (ChatGPT, Claude, Codex) and the owner's Mac. One local switch turns it on. The existing per-project tunnel permission profile still decides which connection can use which tool.

## Enable once

Settings → MCP permissions → **Owner host access** → Enable. This is a local-only setting (the MCP bridge cannot change it). It is stored in ADM's SQLite settings and survives restarts and ADM updates. While it is on, newly enrolled projects get **Full Development Access** automatically.

Local CLI equivalent (same confirmation semantics):

```bash
python3 /Applications/AppDateManager.app/Contents/Resources/worker/adm_worker.py call <<< '{"action":"host_access_set","data":{"enabled":true,"confirmed":true,"revision":0}}'
```

## Grants

Full Development Access now includes `host_files`, `host_terminal`, `register_project` and `maintain_adm`. All five existing full-development projects get them without a new permission review. They take effect only while Owner Host Access is on. `get_adm_capabilities` reports both the grants and `owner_host_access.enabled`, so granted and operational access are shown separately.

## MCP tools

| Area | Tools |
|---|---|
| Files | `host_list`, `host_stat`, `host_read`, `host_write`, `host_file_operation` (mkdir, hash, copy, move, delete, archive, extract), `get_host_audit` |
| Commands | `host_run` (login shell, pipes, scripts, env, stdin, timeout up to 900 s), `host_job_start` / `host_job_read` / `host_job_list` / `host_job_cancel` (durable background jobs, up to 7 days) |
| Terminal | `host_shell` (persistent PTY: open, list, read, command, input, cwd, resize, interrupt, close; reconnect with list/read) |
| ADM | `get_adm_health`, `restart_adm_service` (worker, tunnel, app), `start_adm_self_update` (update, repair, rollback), `get_adm_self_update` |
| Projects | `register_project` (inherits the default profile and the caller project's MCP grants) |

Large and binary transfers: write 4 MiB base64 chunks with `mode="offset"` at the current size (a wrong offset returns the resume offset) and pass `final_sha256` on the last chunk. Read with `host_read` at `next_offset`; the whole-file SHA-256 is returned at EOF.

## Boundaries

- File tools work under the home folder, `/tmp`, `TMPDIR`, `/Volumes`, `/opt/homebrew` and `/usr/local`. They refuse ADM's own state directory, credential stores (`~/.ssh`, `~/.gnupg`, `~/.aws`, `~/Library/Keychains`, `~/.config/gh`, …), signing and key files, and text containing credential material. Delete goes to `~/.Trash` unless `permanent=true`; the roots and the standard home folders cannot be deleted or moved.
- Commands and the host PTY run as the owner with the owner's real environment, without the project sandbox. They are not filtered: treat them like a local terminal. Output is redacted for known token formats only. Commands containing credential literals are refused in the PTY. Every command, write and service action is appended to `host-audit.jsonl` in the ADM state directory.
- macOS privacy protections (TCC, Full Disk Access, admin authentication) still apply. Nothing here uses `sudo`.
- Release publication, OTA, store submission and signing keys keep their existing local approvals.

## Self-maintenance

`start_adm_self_update` starts a detached supervisor (it survives the tunnel restart) that:

1. clones or fast-forwards `main` into `<state>/self-maintain/src` (non-fast-forward is refused),
2. checks the version manifests and refuses a downgrade (`repair` rebuilds the same version),
3. runs the worker tests in an isolated state directory, `npm ci` and `npm run build`,
4. runs `npm run tauri build -- --bundles app` (the updater public key is embedded when `~/.adm-updater.key.pub` exists; no private key is used),
5. verifies version, bundled worker files, `codesign --verify`, an isolated worker smoke test, and archives the bundle with its SHA-256,
6. reserves the queue (waits for active jobs), stops the login agent and worker, backs up SQLite,
7. swaps `/Applications/AppDateManager.app` with renames and keeps the previous bundle in `self-maintain/backups/`,
8. starts the new worker through the existing post-update health path, restarts the Homebrew and Work tunnels, reopens the app,
9. checks the worker version, MCP tool registration and that projects, profiles, tunnel grants and Owner Host Access are unchanged,
10. rolls back to the previous bundle automatically if anything after the swap fails.

Poll `get_adm_self_update` (reconnect after the tunnel restart). `simulate_failure="health"` exercises the rollback path; `mode="rollback"` restores the most recent retained bundle.
