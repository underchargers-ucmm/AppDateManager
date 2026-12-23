# Owner Host Access (0.5.7, updated 0.5.8)

ADM can act as the full development bridge between authorized AI connections (ChatGPT, Claude, Codex) and the owner's Mac. One local switch turns it on. The existing per-project tunnel permission profile still decides which connection can use which tool.

## Enable once

Settings → MCP access → **Owner host access** → Enable. This is a local-only setting (the MCP bridge cannot change it). It is stored in ADM's SQLite settings and survives restarts and ADM updates. While it is on, newly enrolled projects get **Full Development Access** automatically.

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

`start_adm_self_update` (optionally `commit=<sha>` to pin an exact commit on `ref`) starts a detached supervisor (it survives the tunnel restart) that:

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

### Crash safety (0.5.8)

- Before anything is stopped the supervisor writes an fsynced journal (`self-maintain/journal.json`) and installs a watchdog LaunchAgent (`com.underchargers.appdatemanager.recovery`, every 60 s) that runs a standalone copy of `adm_recover.py` (stdlib only, independent of the app bundle).
- The bundle swap uses `renamex_np(RENAME_SWAP)` on APFS, so there is never a moment with no app installed. The verified backup is copied, never moved, during recovery.
- If the supervisor dies, the watchdog (or the next app start, or `mode="recover"`) restores the previous bundle, restores the database backup when the new version changed the schema (`PRAGMA user_version`), releases the queue reservation and restarts services. The current database is kept as `jobs.sqlite.rolled-back-<time>`.
- `start.lock`/`run.lock` stop concurrent runs; a stale lock from a dead process is ignored. A new run is refused while an unfinished journal exists.

## Connection health

`get_adm_health.connection` reports each level only with its own evidence: `local_worker`, `mcp_initialized` (a real stdio initialize + tools/list), `tunnel_service`, and `remote` (`verified` only when an MCP call arrived after the latest restart, else `not_yet_verified`). A running process alone is never reported as connected.

## Native Terminal (0.5.8)

Tests, fixtures and the supervisor's smoke checks run on a temporary state folder; the real Terminal.app backend refuses to run there (and whenever `ADM_NATIVE_TERMINAL=off`), so automated runs never open windows on the owner's desktop. Only the installed ADM, using its real state folder, drives Terminal.app.

`host_run` and the `native_terminal` tool can run commands in a visible Terminal.app window. Settings → MCP access → Owner host access → **Native Terminal**: *Visible Terminal* (default) or *Background*. `host_run(mode="preference")` follows that setting and falls back to the background shell with `fallback_reason` when Terminal is unavailable; `mode="visible"` fails instead of falling back.

- Each session runs `/usr/bin/script` recording a login `zsh`. ADM's prompt hooks print markers so output and exit status come from the real shell, never from inference.
- `native_terminal` operations: status, open, list, command, read, input, interrupt (Ctrl+C to the foreground process group), clear, rename, resize, focus, close, plus `native_terminal_screenshot`. Close only ends ADM's own session; another tab in the same window is left open.
- **Owner takeover**: typing your own command in the window (or `adm-takeover`, or *Take over* in Settings) pauses AI input until you run `adm-release` or click *Release to AI*. Revocation and emergency stop end AI control of every session.
- Input sent with `input` is never written to the audit log. Output is redacted for token formats and `NAME=value` secrets, but a shell running as you does not isolate credentials.
- macOS approvals: **Automation** (ADM → Terminal) is needed for every visible operation; **Accessibility** (System Events) only for opening new tabs; **Screen Recording** only for screenshots. ADM never bypasses these prompts. *Check Terminal permissions* shows the current state; `denied` means System Settings → Privacy & Security → Automation.

## Emergency controls (local, work without the tunnel)

Settings → MCP access → Owner host access:
- **Disable owner host access**: cancels running host jobs and revokes AI control of Terminal sessions.
- **Stop remote activity** / **Stop and disconnect tunnel**: the same, and optionally stops the Homebrew and launchd tunnel services.
- **Remotely registered projects → Revoke access**: removes a project registered over MCP from the profile scope it inherited, including legacy `--project` tunnels.
- **ADM maintenance**: Update from main, Repair, Roll back, Recover install, Check health, with the live supervisor log.

The audit log is hash-chained (`prev`/`hash`), rotated at 5 MiB (4 generations) and redacted; `get_adm_health.audit` separates known gaps written before 0.5.12 from altered records, broken links and unreadable lines. `audit_intact` is true only for an unbroken chain. The chain is not signed, so it does not prove who wrote a record.

## One-time bootstrap from 0.5.6

0.5.6 has no self-maintenance, so this is the one manual install. On the Mac, in Terminal, with the reviewed main commit (the exact command for the current release is in SESSION_STATE.md):

```bash
SHA=<full main commit>; curl -fsSL "https://raw.githubusercontent.com/underchargers-ucmm/AppDateManager/$SHA/scripts/bootstrap-0.5.8.sh" -o /tmp/adm-bootstrap.sh && bash /tmp/adm-bootstrap.sh "$SHA"
```

The script itself is downloaded from that commit. It then:

1. checks Xcode command line tools, git, Node 18+, Rust and 10 GB free disk, and picks the worker Python: `ADM_PYTHON` if set, else the login worker's interpreter (when its LaunchAgent exists), `~/.venvs/adm-qa/bin/python`, then `python3.13`…`python3` on PATH and Homebrew. Each candidate must be Python 3.11+ with `mcp`. Missing pieces are reported with the fix and nothing is changed;
2. clones main, verifies the commit exists and is on main, and runs `git fsck`;
3. asks once for confirmation, then starts the 0.5.8 supervisor pinned to that commit: worker tests, `npm ci`, frontend build, `tauri build`, bundle file checks, `codesign --verify` (ADM is ad-hoc signed), an isolated worker smoke test, verified app and database backups, atomic swap, worker/tunnel/app restart, health and permission checks, automatic rollback;
4. follows the supervisor until it finishes and prints the result, the log location and recovery steps on failure.

It does not enable Owner Host Access and does not answer macOS prompts. Afterwards: Settings → MCP access → Owner host access → Enable, then *Check Terminal permissions* and approve the Automation prompt. Because the build is ad-hoc signed, macOS may ask for Automation, Accessibility or Screen Recording again after later self-updates.

Native acceptance steps: [NATIVE_ACCEPTANCE_0_5_8.md](NATIVE_ACCEPTANCE_0_5_8.md).

Poll `get_adm_self_update` (reconnect after the tunnel restart). `simulate_failure="health"` exercises the rollback path; `mode="rollback"` restores the most recent retained bundle.
