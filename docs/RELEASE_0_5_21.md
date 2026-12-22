# AppDateManager 0.5.21

## Why TRIF was blocked

ADM identified a Local Git repository partly by the number macOS gives its volume. That number changed when the Mac restarted on 20 December. TRIF's path, folder ID, branch and app directory were the same, and its `.git` folder dates from 12 December, so nobody had replaced it. ADM then asked for a review that Projects could not start, because the worker accepted staged imports only from archives. Every Local Git project could be blocked this way after a restart.

## Changes

See [CHANGELOG](../CHANGELOG.md), [Replaced Local Git repositories](SOURCE_MANAGEMENT.md#replaced-local-git-repositories) and [Testing and sharing a conversation](ADM_AI_WORKSPACE.md#testing-and-sharing-a-conversation). There are no new dependencies, MCP tools, grants or schema version. SQLite stays on schema 3 and the MCP protocol on revision 6.

## Validation of 4467f34

| Check | Where | Result |
| --- | --- | --- |
| Worker and MCP tests | macOS 26.6, Python 3.12 | 309 passed, 8 skipped, 91 subtests |
| Worker and MCP tests | Linux, Python 3.13 | 314 passed, 3 skipped, 96 subtests (fa31b60; the source tests also passed on 4467f34) |
| TypeScript and Vite | macOS and Linux | Passed |
| `cargo check --locked` | macOS | Passed on fa31b60; no Rust source changed since |
| App bundle, ad-hoc signature, bundled worker smoke test | macOS | Passed; bundle reports 0.5.21 |
| Projects, replacement review, editor, AI Workspace, approvals | Headless Chrome with the real worker | Passed, 680 × 530 to 2560 × 1440 and 1.25×, 1.5×, 2× scaling |
| Settings, enrollment and two AI Workspace UI suites | Headless Chrome | Passed |
| TRIF history, 9d8674c to 863a815 | macOS, throwaway ADM state, read-only | Blocked, reviewed, approved, refreshed; TRIF files unchanged |

Not tested: the installed window in macOS WebKit, VoiceOver, a real ChatGPT send or answer, the Chrome tab probe against signed-in Chrome, and TRIF's own enrollment.

## Install

Wait until TSKR and TRIF work is checkpointed and the queue is idle. Get the Owner's approval, then publish the branch and run the supervised update pinned to its commit:

~~~text
start_adm_self_update(project=<AppDateManager>, mode="update",
                      ref="fix/adm-0.5.21-replacement-and-ux", commit=<approved SHA>)
~~~

It waits up to 15 minutes for running jobs, tests and builds the pinned commit, backs up the installed app and database, swaps the app, restarts the worker and tunnel, and checks health. A failed step restores 0.5.20. The build needs a few gigabytes of free disk.

After installation:

1. Confirm 0.5.21 for the app, worker and MCP bridge, then compare projects, grants, credentials, artifacts and devices with the values recorded before the update.
2. In **Projects → TRIF**, choose **Review repository replacement**, compare it with the TRIF row above, and approve. The refresh runs by itself.
3. Refresh Move once so its record no longer depends on the volume number.
4. In **AI Workspace**, run **Test connection** for each project, then ask one harmless question from Claude.

## Roll back

`start_adm_self_update(project=<AppDateManager>, mode="rollback")` restores the previous app. ADM 0.5.20 can read the database, but it does not understand the new repository record, so Local Git projects that were refreshed on 0.5.21 will be blocked on 0.5.20 until 0.5.21 is installed again. Remote Git projects are not affected.
