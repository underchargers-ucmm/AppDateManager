# ADM 0.5.8 native acceptance (macOS)

Run on the owner's Mac after the bootstrap. Each step lists the MCP call an agent (ChatGPT, Claude, Codex) makes through ADM, or the local action the owner performs, and the evidence that counts as a pass. Record PASS only with that real evidence. Linux tests, mocks and source review do not count.

Status at commit time: **all steps pending**. Nothing below has been run on a Mac.

| # | Area | Action | Pass evidence |
|---|---|---|---|
| N1 | Bootstrap | Owner runs `scripts/bootstrap-0.5.8.sh` with the reviewed SHA | Final line `ADM 0.5.8 installed`; `get_adm_health.installed_app_version` = `running_bundle_version` = 0.5.8; projects, profiles and grants unchanged |
| N2 | Native build | `cargo check` in `src-tauri/`, then supervisor `tauri build` | Both exit 0 (see `self-maintain/log.txt`) |
| N3 | Health levels | `get_adm_health` before and after one MCP call following a tunnel restart | `remote` goes `not_yet_verified` → `verified`; `mcp_initialized` true |
| N4 | Owner switch | Owner enables Owner Host Access in Settings | `get_adm_capabilities.owner_host_access.enabled` true; MCP cannot change it (`host_access_set` with `_actor` is refused) |
| N5 | Terminal permissions | Owner clicks *Check Terminal permissions* | Automation shows `granted` after approving the macOS prompt; prompt was shown by macOS, not bypassed |
| N6 | Visible open | `native_terminal(operation="open")` | A Terminal.app window appears in front; `list` shows it alive |
| N7 | Command + exit | `native_terminal(command, text="echo ok; false", wait=10)` | Output `ok`, `exit_code` 1, the same text visible in the window |
| N8 | host_run visible | `host_run(command="pwd", mode="preference")` | `terminal: visible` and real output; switching Settings to Background makes the next call `background` |
| N9 | Input | Run `read x; echo got:$x`, then `input(text="abc")` | Output `got:abc`; `get_host_audit` has no `abc` |
| N10 | Interrupt | Run `sleep 100`, then `interrupt` | Prompt returns within 2 s, exit 130 |
| N11 | Takeover | Owner types `ls` in the window | Next AI `command` is refused with the takeover message; *Release to AI* restores it |
| N12 | Manage | rename, resize, focus, clear, `native_terminal_screenshot` | Title/size change visibly; screenshot PNG shows the window (Screen Recording prompt approved by the owner) |
| N13 | Tabs | `open` with a second session while a window exists | New tab with Accessibility granted; clear error naming Accessibility when not |
| N14 | Close safety | `close` on a session sharing a window with an owner tab | Only ADM's tab closes; the owner's tab stays |
| N15 | Revocation | Owner *Stop remote activity* | All sessions report `revoked`; AI commands refused; host jobs cancelled |
| N16 | Self-update success | `start_adm_self_update(mode="repair")` | `succeeded`; watchdog agent removed; tunnel reconnects |
| N17 | Rollback | `start_adm_self_update(mode="repair", simulate_failure="health")` | `rolled_back`; previous bundle running; database intact |
| N18 | Crash recovery | `simulate_failure="crash_after_swap"` | Within ~60 s the watchdog restores the previous bundle; status `rolled_back` |
| N19 | Registration revoke | Register a scratch project over MCP, then owner *Revoke access* | The project is gone from the caller's scope; it stays in ADM |
| N20 | Remote UI, All Projects | Owner enables *Remote UI · all projects*; agent calls `control_adm_ui` | Works only for a connection granted `control_adm_ui` on every project; otherwise refused |
| N21 | UI layout | Owner reviews Settings → MCP access, the project editor and Build History | Grouped grants with counts; one scrolling editor with sticky Save/Cancel; segmented filters |
| N22 | Devices | Existing Android/iOS device QA from earlier releases | Unchanged results on the connected devices |
