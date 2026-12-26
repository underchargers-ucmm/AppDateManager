# Control Center audit and plan

Source audit of commit `c4fece6` (ADM 0.5.21), 2026-12-23. It was done from source and Linux tests. The Mac was offline, so nothing here describes live state on the Mac.

## Reported findings

| Finding | Cause in source | Change |
| --- | --- | --- |
| `audit_intact: false` | Before `f26bfbe` (0.5.12) the tail reader read 8 KiB. A longer record made the next record start with `prev: null`. The session notes record 12 such gaps with every record hash correct. The gaps stay until the file rotates at 5 MiB. | `get_adm_health.audit` counts legacy gaps, altered records, broken links and unreadable lines. `audit_intact` stays false while gaps exist. A damaged line no longer crashes the health check. |
| `login_agent: not_loaded` | One value covered two cases: the owner never enabled Start worker at login, or it is enabled and launchd did not load it. | `worker.login_service` reports `off` or `needs_reload`. Restart worker now reloads an enabled service. **Which case applies on the Mac is unconfirmed.** |
| `settings_chat_form_supported: false` | Accurate. The connected client does not advertise MCP form elicitation. ADM cannot turn it on from the server. | Approval no longer depends on it. See [SMART_PERMISSIONS.md](SMART_PERMISSIONS.md). |
| AI Supervisor tools missing in ChatGPT | The server always lists them. ChatGPT works from the tool list saved at the last Refresh. ADM gave the client nothing to compare with. | `get_adm_capabilities.tool_catalog` lists every tool, a revision, and the refresh steps. |
| Repeated prompts (found during the audit) | One tool had annotations. OpenAI documents that a tool without `readOnlyHint` is treated as a write and asks for confirmation. | Tools that only read are now annotated. Takes effect after Refresh. |

## Capability inventory

| Area | State | Evidence and gap |
| --- | --- | --- |
| Desktop UI | Implemented | Tauri 2, React, shared components. No dark theme. Main bundle over 500 kB. |
| MCP server | Implemented | Real stdio tests. Discovery gap fixed above. |
| Worker and queue | Implemented | One serial queue, crash recovery, durable logs. Commands started with `host_job_start` run outside it. |
| Permission profiles and grants | Implemented | Lacked ask, deny, expiry and scope. Added in Phase 1. |
| AI Workspace and Supervisor | Incomplete | Advisory routing works in tests. One open question per project. No live signed-in round trip is recorded. |
| Browser Lab, Web Lab | Implemented | Test runners with isolated profiles. Not a general browser. |
| Device Lab | Implemented | Emulators, physical Android, diagnostics, evidence. |
| Android builds | Implemented | Signing pins, artifact checks, APK recovery. |
| iOS builds | Incomplete | Development signing, exact-device install, runtime monitor. Simulators: see the unified Device Lab. No TestFlight. |
| File Manager, terminal | Implemented | Rooted file plans with undo, host shell, native Terminal. |
| Key Manager | Implemented | Values stay in macOS Keychain. |
| Source management | Implemented | Five source types, reviewed replacement. |
| Cloud sync and leases | Implemented | Leases need a signed-in cloud account. |
| Regression Guard | Implemented | Protected features, pinned baseline. |
| Releases and self-update | Implemented | Exact approvals, rollback. No unified view. |
| Embedded browser workspace | Built, run on the Mac, not installed | [Browser workspace](ADM_BROWSER_WORKSPACE.md) |
| Integration Manager, Backend Control Center | Missing | Supabase plan reader only. |
| QA Studio | Incomplete | Scenarios and evidence exist. No defects, coverage or readiness report. |
| Scheduler | Missing | Source polling only. |
| Recovery and handoff | Incomplete | Cloud session notes only. No local handoff record. |
| Remote build agents | Missing | Phase 4. |
| Cost monitor | Incomplete | Supabase only. |

## Phase 1 status

| Item | Source and Linux tests | Needs the Mac or the owner |
| --- | --- | --- |
| Audit, health, discovery | Done | Done |
| Permission rules and exact approvals | Done | |
| Agent terminal and timed host terminal | Done | Done |
| Isolation of project scripts | Done, except iOS builds, which need approval each time | Done |
| Fail-closed rollback | Done, tested against the real 0.5.21 source in both directions | Done with both real bundles, contained |
| Approval from another device | Done | Hosted migration, second factor, page hosting |
| Coordinator: handoff, resume, session awareness, deduplication | Done | Live ChatGPT and Claude session |
| Resource scheduling and reservations | Done | |
| Private repository readiness | Reviewed, updater prepared | Access check on the Mac |
| Reviewed cleanup of shared caches, retention policy | Not started | |

Run `~/.adm-mcp/bin/python scripts/native-acceptance.py REPORT.json` from a separate checkout on the Mac. It installs nothing.

It covers isolation, Git (compared with and without isolation, then clone, commit and push), npm, Gradle with the owner's own Gradle home, a signed Kotlin app built through ADM's real queue with a throwaway key, the worker tests and the native bundle. It also reads the installed ADM's folder list, audit log and login item to explain health warnings, without writing to them.

On 0.5.21 ChatGPT can run it with `host_job_start`. From 0.5.22 the host terminal is itself isolated and macOS does not nest these sandboxes, so the run needs another route. That route is not built.

First native run, 8ab2f14, macOS 26.6.2 on ARM64: **failed.**

| Finding | Cause | Change |
| --- | --- | --- |
| Scoped terminal could use launchd and Apple Events | The profile let `launchctl` and `osascript` start. The old checks did not show whether launchd or System Events did anything | Both programs are blocked, and new attempts check the real effect without that block |
| Git over HTTPS timed out inside the guarded boundary | The network. Runs inside and outside stall equally often, waiting for GitHub | The check tries three times. ADM ends a connection that is silent for two minutes |
| Nested Xcode sandbox refused | Expected: macOS does not nest these sandboxes | iOS builds stay outside the boundary and need approval each time |

Final native result on 63e80c3: **passed.** See [ADM 0.5.22](RELEASE_0_5_22.md).

Phase 2 covers the embedded browser workspace and the [unified Device Lab](DEVICE_LAB_UNIFIED.md).
