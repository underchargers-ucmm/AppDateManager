# AppDateManager 0.5.22

Control Center Phase 1. Changes: [CHANGELOG](../CHANGELOG.md). Permissions, terminals and limits: [Smart permissions](SMART_PERMISSIONS.md).

Not installed. Validated product code: `63e80c3`. Later commits on the branch change only documents and two UI test scripts.

## Validation on the Mac, 23 December 2026

macOS 26.6.2, ARM64, installed ADM 0.5.21 running beside it.

| Check | Result |
| --- | --- |
| `scripts/native-acceptance.py` on 63e80c3 | All 20 required steps passed |
| Isolation, both boundaries | No escape attempt worked |
| Agent terminal from the built app, 17 allow and refuse cases | As expected |
| Android release build through ADM's queue, inside the boundary | Signed APK verified in 65 s; Gradle 9.4.1, Android 36, build tools 37.0.0; generated app, throwaway key |
| Worker tests, Python 3.12 | 387 run, 14 skipped, passed twice |
| Worker tests, Python 3.15, which the installed worker uses | Passed, except the tests that need the MCP package, which is not installed there |
| The 14 tests skipped on macOS | Passed, see below |
| Upgrade and rollback with both real app bundles and a copy of the live database | 19 checks passed, see below |
| Claude Desktop, ChatGPT work tunnel and Homebrew tunnel command lines against the built app | 147 tools become 157. No tool or grant removed. Projects, grants, environments and credential records unchanged |
| Rendered UI: workspace, settings, AI Workspace, approval page | Passed in Chromium, 680 x 530 to 3440 x 1440 |
| Built app window, synthetic projects, throwaway home folder | Started, restarted and quit; all 8 remotely controllable pages opened; enrollment form opened |
| Same UI in macOS WebKit, 5 pages at 1200 x 800 and 680 x 530 | No overflow, no error shown |

Not tested: pictures of the native window (the test process has no Screen Recording permission, so nobody has compared its appearance), VoiceOver, a real ChatGPT conversation on 0.5.22, launchd, app quit and tunnel restart during an install of 0.5.22, and an Android build of TSKR or TRIF inside the boundary.

### The 14 skipped tests

They cover ADM's updater and rollback: 8 in `SelfUpdateTests`, 6 in `DowngradeTests`. The skip on macOS is deliberate. The updater quits the app by name, writes a LaunchAgent and restarts the tunnel by label, so on a Mac these tests would act on the owner's running ADM.

**Do not set `ADM_SELF_UPDATE_FIXTURE` on a Mac that runs ADM.** They were run in a macOS sandbox that could not write outside its own folder, signal other processes, use the network or the Keychain, or start `launchctl`, `osascript`, `open` or `brew`. Python reported another platform there, so the steps that need those programs were left out.

### Upgrade and rollback

Same sandbox, the installed 0.5.21 app, the built 0.5.22 app and a copy of the live database (6 projects, 462 artifacts):

- A failed update puts 0.5.21 and its data back.
- The 0.5.21 updater installs 0.5.22. Data and access records are identical. Afterwards 0.5.21 refuses the database.
- A failed rollback keeps 0.5.22 and its access.
- The 0.5.22 updater rolls back to 0.5.21. Data is identical. Host access is off and no grant is added.
- 0.5.22 installs again, and **Restore earlier access** returns every grant.

Checked separately on copies: the atomic exchange of the two app bundles, and both signatures afterwards.

## Health warnings on 0.5.21, explained

| Warning | Cause | After installing |
| --- | --- | --- |
| Host folder invalid | macOS renumbers the disk on restart (16777236 to 16777232). Same folder, same inode | Enroll the folder once more. Later restarts no longer matter, proven with a real renumbering |
| `audit_intact: false` | 12 gaps from the 8 KiB reader fixed in f26bfbe on 21 December. No record altered, no link broken | Reported as legacy gaps. The log is not rewritten. Health reads only the current file, so the warning ends when the log rotates at 5 MiB |
| Login agent not loaded | It was never turned on | Reported as off |
| Homebrew tunnel not running | It runs. Homebrew renamed its service | Recognized |

Guarded Git timeout: the network, not isolation. 40 runs inside and 40 outside had the same median (1.9 s) and maximum (14.6 s and 14.5 s), and stalled runs were waiting for GitHub to send. Of 9,521 polls by the installed ADM without isolation, 17 took longer than 60 s.

## Known limits

- iOS builds are not isolated. Each one that an agent starts needs the owner's approval.
- `native-acceptance.py` cannot run from the 0.5.22 host terminal, because macOS does not nest these sandboxes.
- A new, empty ADM database next to a tunnel config that names other projects cannot open **Settings → MCP access** ("Project not found"). 0.5.21 has the same fault. An existing installation is not affected. On such a Mac, `scripts/capture-settings-ui.py` needs that config hidden.

## Install

Needs the owner's approval, a checkpoint of TSKR and TRIF work, an idle queue and a few gigabytes of free disk. Publish the branch, then:

~~~text
start_adm_self_update(project=<AppDateManager>, mode="update",
                      ref="feat/control-center-phase1", commit=<approved SHA>)
~~~

It tests and builds the pinned commit again, backs up the app and database, swaps the app and checks health. A failed step restores 0.5.21.

Then:

1. Restart the Homebrew tunnel once: `brew services restart openai/tools/tunnel-client`. The 0.5.21 updater does not see it, so it would keep the old bridge.
2. Reconnect Claude Desktop and refresh the ChatGPT connection.
3. Compare the version, projects, grants, credentials and devices with the values from before.
4. In ADM, revoke the home folder and enroll it again.
5. Approve host access when an agent asks: one call or one hour.

## Roll back

`start_adm_self_update(project=<AppDateManager>, mode="rollback")`. Agents lose host access, and TSKR Android loses agent-started builds, until the owner restores access. Do not replace the app by hand: 0.5.21 cannot open the database.
