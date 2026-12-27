# Trusted Agent Mode Implementation Plan

> Executed natively in one session, task by task, with a test before each change.

**Goal:** Claude and ChatGPT do routine development in ADM without repeated approvals, inside a policy that only the owner sets.

**Architecture:** "Approve all" (setting `allow_all`) becomes **Trusted Agent Mode**: the same switch, plus the folders the owner authorizes. No second
switch. `adm_policy` stays the only place that decides. New work goes into `adm_trusted.py` (folders, cleanup) and `adm_projects.py` (projects).

**Tech stack:** Python worker, FastMCP, Tauri/React. No new dependency.

**Spec:** the owner's message of 2026-12-27, "Trusted Agent Mode and comprehensive autonomous development control", sections 1 to 8.

## Global constraints

- An agent never creates an owner approval, and never widens its own access. Payments always ask.
- The audit record says `trusted_agent` for what the mode let through, `local_owner` only for a person's click in ADM.
- TSKR and TRIF source and live databases are not touched. Destructive tests use fixtures.
- No push and no installation. The result is a release candidate.

## Findings on 0.8.7

| # | Finding | Evidence |
|---|---|---|
| F1 | A new Terminal tab uses the window of a session whose shell ended | The record of window 2072 has a dead shell and was never closed. The error names that window. |
| F2 | Dead Terminal sessions are never closed | 11 of 13 records on the owner's Mac |
| F3 | `native_terminal` and `host_shell` refuse Claude where Always allow is on, also `status`, and allow ChatGPT | Live call: "Terminal tabs cannot be checked" |
| F4 | A setting that an agent changes under Approve all is recorded as `local_owner`, and may widen the agent's own access | `adm_settings_review.propose` |
| F5 | `register_project` answers `'repo'` for a missing field | `store.normalize`: `data["repo"]` |
| F6 | Agents see no unassigned device and cannot assign one, so TSKR and TRIF stay empty | `get_devices` |
| F7 | Setup reports the Android emulator as missing | It looks only in PATH, not in the SDK |
| F8 | Projects cannot be checked first, edited, archived or removed by a tool, nor removed at all | No such action |
| F9 | Outside the full terminal a delete does not look for unsaved work | `host_grant`: `loss()` only when `full` |

## Review focus

- The owner takes a device back while an agent uses it: the agent stops, also in Trusted Agent Mode.
- A cleanup path is a link, or holds a link, to something outside the authorized folder: refused, or only the link goes.
- The owner turns the mode off during a job: the job is cancelled.
- Two projects want the same simulator: the second is refused, and is told who has it.
- A project is removed while its build runs: refused.

## Tasks

1. **Terminal** (`adm_native_terminal.py`, `mcp_server.host_grant`): `reap()` closes records with a dead shell; a tab opens in a window found by its
   live tty, else a new window; one rule for typed text for both agents. Tests: `test_native_terminal.py`, `test_policy.py`.
2. **Policy** (`adm_policy.py`, `adm_settings_review.py`, `adm_trusted.py`): `trusted(folders...)`, owner only; channel `trusted_agent`; settings that
   widen access wait for the owner; read-after-write in the answer. Tests: `test_trusted.py`.
3. **Cleanup** (`adm_trusted.py`, tool `clean_up`): list, then remove by digest; permanent only in authorized folders; receipt with free space.
4. **Projects** (`adm_projects.py`, tool `manage_project`): discover, validate, edit, archive, restore, remove. Typed `register_project`.
5. **Devices** (`adm_devices.py`, tool `manage_devices`): discover, assign, unassign; boot and shut down emulators; install; record.
6. **ADM screens** (`UI_PAGES`, `src/`): the remaining pages; the switch, its folders, and project archive and removal.
7. **Acceptance** (`scripts/qa-tools.py`): calls every MCP tool against an isolated ADM on the real Mac, and writes the matrix.
8. **Release candidate**: 0.9.0 version, documents, upgrade and rollback check.
