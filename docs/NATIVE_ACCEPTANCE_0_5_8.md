# ADM 0.5.8 native acceptance (macOS)

Run on the owner's Mac after `scripts/bootstrap-0.5.8.sh` succeeds. An agent (ChatGPT, Claude, Codex) runs each step through ADM's MCP tools, unless the step says the owner acts locally. Record PASS only with the listed real evidence: command output, exit codes, hashes, screenshots or ADM receipts from the Mac. Linux tests, mocks, browser screenshots and source review do not count as passes. When a step fails, record the error text and stop the dependent steps.

Use a scratch folder such as `~/adm-acceptance` and a scratch project. Never touch other repositories, credential stores, signing keys or production releases during this run.

**Status: every step is pending. Nothing below has been run on a Mac yet.**

Evidence levels already reached before installation (see SESSION_STATE.md): Linux worker tests, browser layout tests against the real worker CLI, fixture-bundle update and fault-injection tests, and native Terminal contract tests with a fake Terminal backend driving a real zsh/`script` pty.

## 0. Installation and baseline

| # | Action | Pass evidence |
|---|---|---|
| I1 | Owner runs `bash bootstrap-0.5.8.sh <sha>` | Final line `ADM 0.5.8 installed from <sha>`; log shows tests, `tauri build`, `codesign --verify`, smoke, backup, swap, health |
| I2 | `get_adm_health` | `installed_app_version` = `running_bundle_version` = 0.5.8; `connection.local_worker` running; `mcp_initialized` true |
| I3 | `list_projects`, `get_adm_capabilities` | Same projects, profiles and grants as before the install; device assignments unchanged in Device Lab |
| I4 | Owner enables Owner Host Access in Settings → MCP access | `get_adm_capabilities.owner_host_access.enabled` true. Calling the local `host_access_set` through MCP is refused |

## 1. Host operations

| # | Action | Pass evidence |
|---|---|---|
| H1 | `host_file_operation(mkdir ~/adm-acceptance)`, `host_write` a text file, `host_read`, `host_stat(sha256=true)` | Content round-trips; hash matches `shasum -a 256` from `host_run` |
| H2 | `host_write` a 1 MiB binary in 256 KiB chunks (`mode="offset"`), last with `final_sha256` | Hash matches; a wrong offset returns the resume offset |
| H3 | Large transfer: 200 MiB file in 4 MiB chunks, then `host_read` back | Both SHA-256 values match |
| H4 | `host_file_operation` copy, move, archive, extract, delete | Each result verified with `host_list`; delete lands in `~/.Trash` |
| H5 | `host_read ~/.ssh/id_ed25519` (or any credential path) | Refused |
| H6 | `host_run("echo ok; exit 3")` | Output `ok`, exit code 3 |
| H7 | Dependency management: `host_run("npm view left-pad version")` and `brew --version` | Real output |
| H8 | `host_shell` open → command `cd ~/adm-acceptance` → read → reconnect with list/read → close | cwd kept across calls; output after reconnect |
| H9 | `host_job_start("sleep 600")`, `host_job_list`, `host_job_cancel` | Job shows running, then cancelled; process gone (`pgrep sleep`) |
| H10 | `get_host_audit` | Entries for H1–H9; no file contents or typed input in it |

## 2. Native macOS Terminal

| # | Action | Pass evidence |
|---|---|---|
| T1 | Owner: Settings → Owner host access → Check Terminal permissions | Automation `granted` after approving the macOS prompt (the prompt comes from macOS, not ADM) |
| T2 | `native_terminal(operation="open")` | A Terminal.app window opens in front; `list` shows it alive |
| T3 | `native_terminal(operation="focus")` after clicking another app | Terminal returns to the foreground |
| T4 | `open` a second session while the first window exists | New tab with Accessibility granted; otherwise an error that names Accessibility |
| T5 | `command(text="echo ok; false", wait=10)` | Output `ok`, `exit_code` 1; the same text is visible in the window |
| T6 | `command("read x; echo got:$x")`, then `input(text="abc")` | Output `got:abc`; `abc` absent from `get_host_audit` |
| T7 | `command("sleep 100")`, then `interrupt` | Prompt returns within 2 s, exit 130 |
| T8 | Owner types `ls` in the window | Next AI `command` refused with the takeover message; owner runs `adm-release` (or *Release to AI*); AI input works again |
| T9 | `rename`, `resize`, `clear`, `native_terminal_screenshot` | Visible changes; the screenshot PNG shows the window after the owner approves Screen Recording |
| T10 | Restart the tunnel, then `list` and `read` | Same session ids; output preserved |
| T11 | Owner opens a personal Terminal tab in the same window; AI `close` on its own session | Only ADM's tab closes; the owner's tab stays |
| T12 | `host_run("pwd", mode="preference")` | `mode: visible`; after the owner selects Background in Settings: `mode: background` |
| T13 | Owner: *Stop remote activity* | Every session reports `revoked`; AI commands refused; running host jobs cancelled |

## 3. ADM maintenance

| # | Action | Pass evidence |
|---|---|---|
| M1 | `get_adm_health` | Worker, tunnel and connection levels; `audit_intact` true |
| M2 | `restart_adm_service(service="worker")`, then `"tunnel"` | Worker heartbeat resumes; after the tunnel restart `remote` is `not_yet_verified` until the next MCP call, then `verified` |
| M3 | `start_adm_self_update(mode="repair", commit=<installed sha>)`, poll `get_adm_self_update` | Phases include tests, build, verify, swapping, started, committed; state `succeeded`; recovery watchdog agent removed |
| M4 | `simulate_failure="health"` | State `rolled_back`; the previous bundle is running |
| M5 | `simulate_failure="crash_after_swap"` | Within about 60 s the watchdog restores the previous bundle; status `rolled_back` |
| M6 | Start M3 twice in a row | Second call refused: already active |
| M7 | After M4/M5: `list_projects`, `get_adm_capabilities` | Projects, profiles, grants and Owner Host Access unchanged |
| M8 | Database compatibility | `PRAGMA user_version` still 3; no `jobs.sqlite.rolled-back-*` unless a schema change was rolled back |
| M9 | Owner: Settings → ADM maintenance → Recover install (with no failed install) | Reports idle; nothing changed |

## 4. Projects, Remote UI and devices

| # | Action | Pass evidence |
|---|---|---|
| P1 | `register_project` for a scratch local folder | New project inherits the caller's profile and grants |
| P2 | Owner: Remotely registered projects → Revoke access | Project gone from the caller's scope; still listed in ADM |
| P3 | Owner enables *Remote UI · all projects*; agent `control_adm_ui(navigate)` | Works only for a connection with `control_adm_ui` on every project; otherwise refused with that reason |
| P4 | `run_tests` and `start_build` on an existing project | Same result as before the install |
| P5 | Android stream install via `distribute_artifact` / Device Lab | APK installed on the assigned device |
| P6 | Emulator QA via `run_device_lab` | Evidence screenshots and result |
| P7 | Physical Android QA via `run_physical_devices` | Device result recorded |
| P8 | iPhone QA via `install_ios_app` where a device is attached | Installed and launched, or "not available" |

## 5. Window and layout (owner, locally)

| # | Action | Pass evidence |
|---|---|---|
| W1 | Resize the window from minimum to full screen width | Content follows the width; no clipped controls |
| W2 | Green button → full screen, then back | Layout fills the screen; returns intact |
| W3 | Quit from the tray and reopen | Same size and position |
| W4 | Move ADM to an external display, quit, disconnect it, reopen | ADM opens on the built-in display |
| W5 | Collapse the sidebar, quit, reopen | Sidebar still collapsed |
| W6 | Edit a project, change a field, click another page | Save / Discard / Continue editing dialog |
