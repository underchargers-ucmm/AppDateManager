# Repository Session State

## ADM on Windows, source only · 2026-12-28

- Asked for by the owner: a full ADM of its own on a PC, without iPhone, tested on GitHub's Windows, with pushes to feat/control-center-phase1. Not on main, no release, not installed on the owner's Mac. The version stays 0.9.2 until the next install.
- docs/WINDOWS.md says how it is made, what is different, what was checked and what was not. Workflow: .github/workflows/windows.yml, on every push to feat/control-center-phase1. Its artifact ADM-Windows holds the installer.
- An AI gets no command and no build on Windows (adm_sandbox.NOT_ON_WINDOWS), and callers are "unknown" there. Keep it so until something on Windows keeps an AI's commands away from ADM's records and keys.
- On a Mac only refusals behind sys.platform == "win32" were added to adm_full.py and adm_sandbox.py. They did change since the last Touch ID check, so repeat the native check with Touch ID before the next install on the Mac.
- Mac validation: 781 worker and 42 pytest tests, npm run build, cargo check. One browser test (test_scenarios, "nothing was held") failed once on a very busy Mac and passed 5 of 5 after that.
- Next, each only when the owner asks: try it on a real PC, sign the installer, keep AI commands apart on Windows, the Chrome extension there.

## 0.9.2 installed, Device Lab repairs · 2026-12-28

- Installed on the owner's Mac on 2026-12-28 at 11:32 as 0.9.2 (e1eb985), on main and on feat/control-center-phase1. The list of changes is in CHANGELOG.md.
- Asked for by the owner: try touch, input, rotation and recording on a spare device, not on those of TSKR or TRIF. Done through the real MCP tools in a throwaway ADM, on a simulator (iPhone 17, iOS 27.2) and an emulator (Pixel 9, Android 17) made for this and deleted afterwards.
- Cause of the Android access that came and went: "uiautomator dump" needs a second without any change and gives up on screens that never rest. worker/android/ScreenTree.java reads the screen twice and answers when both times show the same fields. Build it with scripts/build-screen-tree.sh after a change. The old command is still used when the reader fails.
- Seen on the devices: Android typing 8 of 8, scroll, rotation both ways, recordings of 28 and 70 s. iPhone touch, typing, keys, Home, rotation both ways (Safari; Settings does not turn), recordings of 5 and 25 s.
- iPhone touch starts in 81 to 108 s the first time, because Appium builds its helper, and in 24 to 35 s after that. This was not made faster.
- Validation: 762 worker and 42 pytest tests, npm run build, cargo check. The native checks and Touch ID were not run on 0.9.2.
- Not tested: physical phones, Android versions before 17 with the new reader.

## 0.9.1 installed, overnight repair · 2026-12-28

- Installed on the owner's Mac on 2026-12-28 at 10:21 as 0.9.1 (5897df9), pushed to feat/control-center-phase1. 761 worker and 42 pytest tests, 58 native checks without Touch ID. After the install: signature valid, worker files equal to the commit, 8 of 8 record comparisons, login service running, TRIF and TSKR limits 2000, one question of each answered by ChatGPT in 19 and 36 s. Backup: ~/ADM-backup-0.9.0-20261228-101109.
- Device Lab was not tested in this version, see 0.9.2 above. Not on main.

- Asked for in the owner's message "ADM — Overnight Reliability Repair and Scheduled Installation": one push to feat/control-center-phase1 and one install from 1:00 on 2026-12-28, only when every condition holds. Work branch: overnight-repair (local). The list of changes is in CHANGELOG.md.
- Touch ID: passed on the owner's Mac on 2026-12-27 at 23:00 with 16a22f9. The owner accepts it for 0.9.1 because adm_full.py, adm_sandbox.py and scripts/native-full-terminal.py did not change. It was not repeated on 0.9.1.
- Found on the way: test_v040 wrote the login service file of the installed ADM (LaunchAgents/com.underchargers.appdatemanager.worker.plist) when that file existed. The file was put right by hand, the running worker was not touched, and launch_agent now refuses a run with its own state. The service is still "needs_reload" since the 0.9.0 install.
- First install attempt, 2026-12-28 09:46 (b37de8f): all updater tests and the build passed, the health check failed ("MCP server did not initialize: IndexError"), and ADM went back to 0.9.0 by itself with all records equal. Cause: the login service named Homebrew Python 3.15, which has no MCP package, because the desktop app rewrote it after the Mac restarted. worker.service_python() now keeps a Python that has the package.
- Not solved in ADM: "409 not initialized" comes from OpenAI's tunnel-client 0.0.21 after a restart while ChatGPT keeps its old session. The MCP instructions now say how to go on. Its flag mcp.stdio_send_initialized_notification was not tried on the owner's tunnel.
- Not solved: Unix sockets stay closed in the scoped terminal on purpose. docs/SMART_PERMISSIONS.md shows a test database over 127.0.0.1.
- Open: Accessibility (new tab) and Screen Recording (picture of Terminal) are the owner's to allow in macOS.

## 0.9.0 installed, Trusted Agent Mode · 2026-12-27

- Installed on the owner's Mac on 2026-12-27 as 0.9.0 (5ca9937), pushed to feat/control-center-phase1. Native check 61 of 61 with Touch ID, 753 worker tests. After the install: signature valid, worker files equal to the commit, projects, keys and permissions unchanged, Claude moved to the new version without a restart. Backup: ~/ADM-backup-0.8.7-20261227-143149.
- Seen in the installed ADM: the project shell runs commands and leaves the signature valid, 6 ended Terminal sessions of this project were cleaned up (also window 2072), clean_up lists 10 GB and removed nothing. Terminal.app works since the owner allowed it: window, command, output and exit code. A real tab still needs Accessibility; without it a window opens.
- Small defect: manage_devices also lists simulators under iphones, because Xcode 27 reports them there.
- Asked for in the owner's message "Trusted Agent Mode and comprehensive autonomous development control". Plan: docs/superpowers/plans/2026-12-27-trusted-agent-mode.md. Results, the table of every tool, findings and the rollback check: docs/ACCEPTANCE_0_9_0.md. Rules: docs/SMART_PERMISSIONS.md, Trusted Agent Mode.
- New: worker/adm_trusted.py (folders, clean_up), worker/adm_projects.py (manage_project), manage_devices in adm_devices.py, src/trusted-mode.tsx, scripts/qa-tools.py (calls every tool in a throwaway ADM).
- The mode is the old setting allow_all. ROUTINE_TOO in adm_policy.py lists what it adds. Releases are never added, payments and more access for an agent always ask.
- iPhone Air belongs to TSKR Android and iPhone 17e to TRIF since the install, set with manage_devices. Their Android mappings did not change.
- Still open: a real tab in Terminal.app needs Accessibility for ADM, its picture needs Screen Recording. Physical phones were not tested.

## New layout, all ten pages · 2026-12-26

- Installed on the owner's Mac on 2026-12-27 as 0.8.3 (abbb3ab), pushed to feat/control-center-phase1. Native check 61 of 61. Signature, database and 6 projects checked after the install. Backup: ~/ADM-backup-0.8.2-20261227-000913.
- Not installed yet: the owner decided on 2026-12-27 that Approve all covers every request, also sudo, payments, releases, ADM settings and ADM's own updates. Later that day: except payments, see policy.opened(). 0.8.4 (6d0167e) is installed since 2026-12-27 without that exception; the exception is installed since 0.8.5 (5d91e8e). First real round trip with ChatGPT on 2026-12-27: the answer came back through answer_claude, but Send had to be pressed by Claude; page.js is fixed in 0.8.6 (ba659fc, installed 2026-12-27) and proven on the real ChatGPT page: sent by ADM, answered in 7 seconds. Known limit: ADM's own unsent question left in the box blocks the next ones (DRAFT_EXISTS) until the owner clears it. That limit is removed in 0.8.7: left_behind() and clear_and_send() in adm_ai_bridge.py, type() in page.js. Also in 0.8.7: ChatGPT shows its answer in its chat, and adm_reconnect.py keeps an MCP connection through an update by replacing its own process (no program in between, because adm_caller checks the parents). The update that brings it still needs one restart of Claude and Chrome. A Deny rule also stops a call. Clear all chats: policy.clear(), setting "chats_cleared"; rows are voided and hidden, not deleted.
- 0.8.7 (53b998e) is installed since 2026-12-27. Live with ChatGPT the same day (TSKR Android): short, long, reworded, follow-up and two questions at once were all answered in 7 to 24 s, with "Sagot: …" seen in the chat for the reworded, follow-up and first simultaneous one; an exact repeat was answered from ADM's record without a message. Not proven live: clearing a leftover question, the button, the MCP process replacing itself at the next update, a payment question. The first install attempt stopped at test_web_browser (title after `back`): that test depends on Chrome's back/forward cache; with the cache off it fails the same way.
- Installed on the owner's Mac on 2026-12-26 as 0.8.2 (a644abd), pushed to feat/control-center-phase1. Native check 61 of 61, including Touch ID and a running tunnel; the updater's own tests passed; signature, database and 6 projects checked after the install. Backup: ~/ADM-backup-0.8.1-20261226-225456.
- Terminal (src/full-terminal and the worker's native terminal) and Files (worker/adm_finder.py, src/finder.tsx, Protected features) have their new insides. The part below that calls them old is out of date.
- AI Workspace: src/chats.tsx replaces ai-workspace, all-ai-workspace and ai-session-setup. One owner-only action, ai_bridge_chats, feeds it. ai_bridge_connect is the one switch per project: it saves the conversation and adds the four review grants to the connections that already have the project.
- Automatic questions: submit starts "adm_ai_bridge.py --deliver" for a question that is not owner-only, when sending is on and the caller holds send_ai_chat_prompt. One lock per conversation. New tool answer_claude(code), under the submit_ai_decision grant. The owner's own answer to the same question is reused for 30 days. OWNER_TERMS now also catches deploying, publishing and pushing to production, main or a store.
- Browser: worker/adm_chrome.py use(), the tool use_chrome, setting "chrome_sites" {profile: [host]}. The owner's checkbox is the grant. change needs an exact approval, also with Always allow, but not with Approve all; payments always do. The extension (0.2.0) learns its profile from its own page link.html, which ADM opens. The owner loads the copy in ADM's data folder, and the host renews it after an update.
- Known limits: code editors that are no text field (Supabase SQL) cannot be filled; a website's own confirm box stops a step as uncertain; what a button does is judged by its kind and name, as the page gives them.
- Checked: 716 worker tests in 72 files and 42 pytest tests (four files failed at first: test_diagnostics and test_lab_upgrade need pytest and pass there; test_bundle_contents showed that adm_finder.py was missing from the app bundle, now fixed; test_sources was changed to the new rule that a question without ChatGPT reaches the owner), TypeScript and Vite build, cargo check, scripts/qa-chrome-extension.py in Chrome for Testing with stand-in websites, and a click-through of all ten pages in a throwaway ADM.
- Not checked: a click-through of the installed app, the owner's own Chrome, the real ChatGPT, GitHub and Supabase pages, and the Playwright scripts.

## New layout, first part · 2026-12-26

- Source only, local commit, not pushed and not installed. Installed is 0.8.1 (8e75d35). The next install needs a new version number.
- The owner agreed the ten pages in chat. New: src/dashboard.tsx, src/project-work.tsx (from autopilot.tsx). Removed: src/autopilot.tsx, src/web-lab.tsx, src/browser-lab.tsx, scripts/qa-autopilot.py.
- Remote UI control now knows only Dashboard, Projects, Builds and Testing, and always hides private values before a picture.
- Still the old content inside the new menu: Terminal, Files, Browser, AI Workspace. Still in the worker: adm_web_lab, adm_browser, the long tasks of adm_autopilot, and their MCP tools.
- Checked: 692 worker tests, 42 pytest tests, TypeScript and Vite build, and a click-through of all ten pages in a throwaway ADM. Not checked: the native app, and scripts/qa-workspace-ui.py and capture-settings-ui.py, which were changed for the new pages but need Playwright.

## ADM's Chrome extension, first small version · 2026-12-26

- The owner stopped the installation of 0.8.1 (a1e17d3) during its tests: more changes come first. Installed is 0.8.0 (79872e2).
- The owner's direction: "Approve all" becomes a plain on/off switch without a timer or a list (the background activity log stays); Claude's questions go to ChatGPT through ADM, answered ones are reused, and only what ChatGPT cannot decide reaches the owner; browser profiles in real Chrome; an extension written here, nothing from third parties.
- Built: chrome-extension/ and worker/adm_chrome.py (native messaging host, one socket per Chrome profile). adm_ai_bridge.chrome_send uses it when it is there.
- Tested: test_chrome.py, and scripts/qa-chrome-extension.py in Chrome for Testing with a stand-in page. Not tested: the real ChatGPT page, and whether ChatGPT asks for a confirmation before submit_ai_decision.
- Not built: a button that runs adm_chrome.install(), the side panel, the answered list, the switch.

## 0.8.1 installed (8e75d35) · 2026-12-26

- Pushed to feat/control-center-phase1 and installed with the owner's approval. This covers every section below that says "not installed". The next install needs a new version number.
- Native check 61 of 61 (692 worker tests, 22 skipped). After the install: signature valid, worker files equal to the commit, health good, Claude connected to 0.8.1.
- Backup: ~/ADM-backup-0.8.0-20261226-200454. Still open: a first real GitHub and Supabase sign-in, the owner's own Chrome, and the extension with the real ChatGPT page.

## The owner's Chrome profiles · 2026-12-26

- Source only, local commit, not pushed and not installed. adm_chrome.windows, choose, show, add; src/chrome-windows.tsx on the Browser page. Owner only: no AI can open or see these windows. Setting "chrome_profiles" {project: profile}.
- Chrome takes --profile-directory from a second start, also while it is open. ADM numbers new profiles from 1001, because Chrome does not count them and would reuse the number. Chrome does not open chrome://settings pages this way.
- Checked: 692 worker tests and 42 pytest tests, a click-through with stand-in profiles, and opening, adding and handing over in a separate Chrome for Testing. Not checked: the owner's own Chrome.

## Several GitHub and Supabase accounts · 2026-12-26

- Source only, local commit, not pushed and not installed. worker/adm_accounts.py, src/accounts.tsx on the Key Manager page.
- Signing in: gh auth login --web in its own process, with a private GH_CONFIG_DIR and without /usr/bin/security (sandbox-exec). Otherwise gh would sign the Mac's active account out of the Keychain. The login goes to Key Manager as GITHUB_TOKEN; setting "github_accounts" {key: account}. ADM shows GitHub's link instead of opening it: the default browser may be signed in to another account.
- Choosing an account assigns its key to the project in every environment and saves the expected account (project_logins). The worker now checks that account for fetches and release uploads too, when one is known.
- git gets url.insteadOf for SSH addresses of github.com, so the Mac's SSH key is never used in place of the chosen account.
- Supabase: a pasted access token as SUPABASE_ACCESS_TOKEN; setting "supabase_accounts" {key: organizations}. The linked project comes from supabase/.temp/project-ref, or else from one *.supabase.co address in the project's environment. keys.for_scripts keeps account logins out of build scripts and exported files.
- Checked: 688 worker tests and 42 pytest tests, a click-through with a stand-in gh, Keychain, GitHub and Supabase, and that the real gh prints a code while it cannot read the Keychain. Not checked: a completed sign-in at the real GitHub, and a real Supabase token.

## Questions and approvals together in AI Workspace · 2026-12-26

- Source only, local commit, not pushed and not installed. Version stays 0.8.1, which was never installed.
- Settings → Approvals is now AI Workspace → Approvals. PermissionRules is unchanged apart from Approve all.
- Approve all replaces the timed Allow all below: setting "allow_all" {since, on}, no end time, survives restarts. Off voids unused approvals and cancels the background jobs it let through. Until 0.8.3 it still asked for sudo, store releases, payments and ADM's own updates. The audit log stays; the owner wants no list of it in the UI.
- ask_ai_supervisor takes options (2 to 6). They are part of the request digest, only when given. submit_ai_decision must return one of them as choice, unless it defers. The owner answers with one click, also before ChatGPT has.
- An Xcode build elsewhere on the Mac made tests in five files fail, which would have stopped an installation. Tests now run the worker through worker/tests/alone.py, blind to other builds. ADM's own waiting is unchanged and has its own test.
- Checked: 677 worker tests with a stand-in xcodebuild running, 42 pytest tests, both qa-ai-workspace runs, a click-through in a throwaway ADM. Not run: scripts/qa-workspace-ui.py (Playwright is not installed), a native build, the real ChatGPT.

## 0.8.0 installed (79872e2), and the timed Allow all · 2026-12-26

- 79872e2 is installed on the owner's Mac: before-install.py compare 8 of 8, signature valid, both tunnels run on the new bridge. Always allow is still off.
- New after that, not installed: adm_policy.allow_all, setting "allow_all" {since, until}. The owner chose the widest scope: every agent, ChatGPT too, also main, deploys and live databases. Kept out: adm_policy.STILL_ASKED (by the text of the command, so a script can hide it), ALWAYS_ASK, releases, Deny rules, and tasks (their own rules).
- 507dfc1 still said 0.8.0, so the updater refused it before it changed anything. The version is now 0.8.1. Every commit to install needs a new version: open connections notice an update only by it.
- A rollback closes it first. Otherwise restrict_for_downgrade would save the temporary access as lasting grants.
- Known: a sudo request made while it was on, by an agent without its own terminal grant, needs "Allow for 1 hour" after it ends. "Allow once" is not enough then. Stop now cancels background commands, not a program already running in an open terminal tab.
- Clicked in a throwaway ADM with a stand-in for ChatGPT. Not run on this commit: the whole check-0.8.0.sh.

## 0.8.0: the first installation went back to 0.5.22 · 2026-12-26

- The owner approved a13019f. Fetch, 667 tests, build, signing and the swap passed. Then finish_update reported "Homebrew could not restart the configured ADM tunnel service" and the updater restored 0.5.22. before-install.py compare: 8 of 8, nothing lost.
- Cause: finish_update looked at the tunnel once, right after brew returned. launchd then still says xpcproxy (25 of 25 with a dummy service, running within 0.03 s). The tunnel's log starts 0.04 s after ADM gave up. Now it waits up to 10 seconds.
- 0.5.22 has the same code. Before Roll back to 0.5.22, stop the Homebrew tunnel first (brew services stop openai/tools/tunnel-client), and start it afterwards. Otherwise the rollback itself is undone.
- The installation of the fixed commit needs a new approval by the owner.

## 0.8.0: the new screens clicked through, and the four cd75238 failures · 2026-12-26

- Clicked in a throwaway ADM with test projects: Always allow on, for all, off; a task; In use now; stop a chat, a task, a command under Always allow; Allow again. Fixed: src/autopilot.tsx, src/style.css.
- adm_chats.UDID also matched UUIDs in folder names, so two chats blocked each other over a device that does not exist. Inside a path it now counts only after Devices/.
- The four failures on cd75238 came from the check: it sent an outdated revision, so the owner's own full terminal stayed on for the later parts. With that switch off, the four pass on cd75238 itself; with it on, exactly these four fail.
- New test: a task's rights end with its time, also before tick() pauses it. The Mac check had this, the unit tests did not.
- Not run on this commit: the whole check-0.8.0.sh. It passed on 49192cb.

## 0.8.0: Always allow, and why 0.5.22 asks for every sync · 2026-12-26

- Cause, read on the Mac without changing anything: the saved host_terminal grant is intact for every project. Since c9f8c1f (0.5.22, installed Dec 23 17:02) that grant only lets an agent ask (adm_policy.TIMED). 0.5.21 host_grant() ran it directly. The owner's windows on Dec 25 lasted one hour each and belong to one MCP session, so each end or new session asks again.
- worker/adm_always.py has its own setting, tied to no approval, session, revision or version.
- adm_full.caller() kept "unknown" for the life of a connection. Now only a clear answer is kept.
- Rolling back to a version before 0.5.22 still turns host access off, on purpose. The switch itself stays saved, and Settings, Approvals offers Restore earlier access.

## 0.7.1: branch feat/0.7.1 from the last 0.7.0 commit · 2026-12-26

- Browser profiles: worker/adm_profiles.py (names, links, who, accounts, download folders), adm_web.py (sessions go by profile), src/browser-profiles.tsx. A project's first profile has the project's number, so nothing moves.
- Linux: worker/tests/test_profiles.py and scripts/qa-browser-profiles.py. Still to test on the owner's Mac: real GitHub and Supabase sign-ins, an extension from the Chrome Web Store, the file dialog, Show in Finder.
- The accounts are the browser's. Sign-ins of git, gh and the Supabase command line are not linked to a project yet.

## 0.7.0: branch feat/0.7.0 from 70ee898 · 2026-12-26

- 0.6.0 (70ee898) stays unchanged. The owner decides whether it is installed first.
- Order: full terminal, browser profiles, start check, overnight mode, storage, iPhone touch speed. Each is tested on the owner's Mac before the next.
- Full terminal: worker/adm_full.py (who, rules, unsaved work, restart), adm_sandbox.full_profile (file protection), adm_caller.py (who is behind a connection), src/full-terminal.tsx. It reuses host_run, host_job_* and host_shell.
- Linux: worker tests and scripts/qa-full-terminal.py. Mac: scripts/native-full-terminal.py, in the owner's Terminal with ~/.adm-mcp/bin/python.
- Mac, Dec 26, 599b2f0: 20 of 23. Protection, Claude's identity, real tools and signing passed. The 33 test errors were the tests' stand-in for the sandbox, which ADM refused; the Swift check looked for a word Swift does not always print; the tunnel was not connected. The next commit fixes the first two and waits for ChatGPT.
- 0.7.0 is the full terminal only. Browser profiles follow as 0.7.1 on their own branch.
- For the start check: commands started by an MCP server belong to its Python for macOS privacy questions, not to ADM. Start them from ADM's own worker before asking for permissions once.
- Commands for the owner always use ~/.adm-mcp/bin/python, and scripts refuse another one.

## Phase 2: live devices, browser workspace, one build slot, boundary proposals · 2026-12-25

- 0.5.22 was installed from bc18381 on Dec 23 and is running. Later notes in the 0.5.22 section that say "Not installed" describe the time before that.
- Local commits after bc18381 on feat/control-center-phase1. The owner approved pushing and native testing. Not installed, version not raised.
- Devices: docs/DEVICE_LAB_UNIFIED.md. Browser: docs/ADM_BROWSER_WORKSPACE.md. Build slot and boundary proposals: docs/SMART_PERMISSIONS.md.
- New grants, given to nobody by upgrading: `control_device`, `control_browser`. New tools: `get_devices`, `control_device`, `control_browser`.
- Hashes in the native results below are from before the unpushed commits were rewritten on Dec 25, to remove a Stripe-shaped test value. Nothing else changed: 850432f is fce1322, a47846a is 553f1f2, 836851d is 2d22506, 6c5776f is 56d82ef, f4e003b is 5d11805.
- Later on Dec 25, on the Mac: pushed up to fd493a1. In the owner's Terminal: outside Rust and Xcode builds are seen and hold the queue, the helper runs as its own process, both sandboxes hold, the app builds and its signature is valid. Four worker tests failed because they saw the Mac's real emulators; fixed.
- In the approved terminal at b1e53ed: iPhone and browser 27 of 27, Android 15 of 15 twice after one failed run. See docs/DEVICE_LAB_UNIFIED.md.
- On Linux: 527 worker tests passed, 6 skipped, at b1e53ed.
- Dec 26: scripts/native-owner-check.py passed 23 of 23 on a547f6f in the owner's Terminal, without emulators running.
- 0.6.0 is a547f6f with a new version number, scripts/before-install.py and documents. It needed its own number: the updater refuses an equal one, and rollback skips a backup with the same number.
- Going back: 0.5.22 opens a database that 0.6.0 used, with the same projects, profiles and grants (rehearsed on Linux).
- Next: the owner pushes and runs scripts/before-install.py, then decides about the installation.
- **Linux:** 494 worker tests passed, 6 skipped, at 836851d; TypeScript and the rendered checks passed.
- **Mac, Dec 25:** iPhone 12 of 12, browser 11 of 11 plus 20 of 21 tests, build queue 12 of 12 tests. Android: each check passed at least once, no single run passed all. Details in the two documents. Queue tests ran without ADM's inner sandbox, because macOS does not nest sandboxes; the outer one stayed on.
- Not proven on the Mac: the live helper as a separate process, detection of builds outside ADM (the terminal cannot run ps), physical phones, native acceptance on the final commit.
- Pushing failed: ADM's approved terminal cannot read the Keychain, and Claude's workspace has no push access. The commits are in /Users/a1/adm-candidate.
- Early iPhone runs used Xcode's shared WebDriverAgent folder, which TSKR's Appium also uses. ADM now has its own folder.
- Next: owner pushes; repeat the Android check; recorded QA scenarios and AI coordination.
- Owner, Dec 25: phone approvals stay undeployed. ChatGPT also works in this project: agree on files before changing Device Lab, the queue or adm_live.

## 0.5.22 candidate — Control Center Phase 1 · 2026-12-23

- Branch feat/control-center-phase1 from c4fece6. The owner's brief requires an isolated branch, an explicit exception to the main-only policy. Consolidation: merge fix/adm-0.5.21-replacement-and-ux into main first, then this branch, then delete both.
- Status by item: docs/CONTROL_CENTER_AUDIT.md. Behavior and limits: docs/SMART_PERMISSIONS.md. Repository visibility: docs/PRIVATE_REPOSITORY.md. Phase 2 devices: docs/DEVICE_LAB_UNIFIED.md.
- Owner decisions, Dec 23: Telegram stays optional and off. Remote approval goes through ADM first. Scoped terminal needs no approval; host terminal is timed. Rollback must fail closed. Prepare private visibility but do not switch it.
- Validated on Linux: worker suite, TypeScript/Vite, rendered desktop checks, approval page, approval SQL on a disposable PostgreSQL 16, an upgrade by the real 0.5.21 updater, and a rollback to the real 0.5.21 worker.
- **First native run on 8ab2f14 failed** (macOS 26.6.2, ARM64, run by the owner through ChatGPT; 353 passed, 1 failed, 14 skipped). Scoped terminal: use_launchd and send_apple_event. Guarded Git over HTTPS timed out. Passed: frontend, cargo check, native bundle, signature, bundle worker start.
- Correction after that run: scoped profile blocks launcher programs; self-test adds an effects pass without that block; Unix sockets, outside Gradle and Kotlin daemons and simulators are closed to project scripts; agent iOS builds need an exact approval each time.
- **Validated on the Mac by Claude Desktop, Dec 23.** Product code 63e80c3: all 20 required native acceptance steps, a signed Android build inside the boundary, upgrade and rollback with both real bundles on a copy of the live database, the 14 tests skipped on macOS, all three connection command lines, rendered UI and the built app window. Results, limits, installation and rollback: docs/RELEASE_0_5_22.md.
- Fixed on the Mac, each reproduced first and covered by a test: the scoped profile hid the public certificate lists; Apple's Git launcher and Git's HTTPS helper did not run in the agent terminal; ADM's Git had no limit on a silent connection; a good poll kept an old source error; a status check could stop a starting worker (27 of 160 starts lost under forced contention, 0 of 160 after); the Homebrew tunnel was not recognized after Homebrew renamed its services.
- Guarded Git timeout: the network, not a rule. Host folder, audit gaps and login agent: causes in the release document. Nothing on the Mac was repaired or rewritten.
- Owner, Dec 23: phone approvals stay off. Do not apply the Cloud migration or host the approval page.
- Not installed. No hosted migration applied. No project, emulator, grant, credential or signing key was changed.
- Next: owner approval, then publish the branch, install the pinned commit, and follow the steps after installation. Consolidation into main is a separate step.

## 0.5.21 candidate — repository replacement, routing diagnostics, workspace UI · 2026-12-22

- Branch fix/adm-0.5.21-replacement-and-ux from 6f3c4cf. The owner's brief for this task requires an isolated branch, an explicit exception to the main-only policy. Consolidate into main after acceptance and delete the branch.
- TRIF root cause, checked read-only on the Mac: the recorded and live identities match on path, inode, branch and directory. Only st_dev differs (16777236 to 16777234) after the Mac restarted on Dec 20. The .git folder dates from Dec 12 and was not replaced. 9d8674c is an ancestor of 863a815 on main; batch-1 is unchanged. Move was enrolled after that restart and would have been blocked by the next one.
- TRIF still needs one genuine local review after installation. Its 0.5.20 receipt does not match, and ADM does not migrate a mismatch automatically. Nothing in TRIF, its enrollment or ADM's database was changed.
- Fixed a 0.5.21 test that passed only on a Mac whose real Chrome has Profile 3, and scripts/capture-settings-ui.py, which had failed on main since the shared-permission redesign.
- Validated code commit 4467f34: macOS 309 passed, 8 skipped, 91 subtests; native app bundle built, signed ad hoc and smoke-tested; five UI suites passed. A read-only rehearsal on TRIF's real history went from blocked to refreshed in throwaway ADM state. Results, untested areas, installation and the rollback limit are in docs/RELEASE_0_5_21.md.
- Not installed. The running ADM is still 0.5.20. Next: the owner publishes the branch and approves installation, then reviews TRIF once in Projects.

## Owner-question notification routing (candidate)

- Owner reported that Claude kept Expo paid-build questions in its own chat. Previously the AI bridge deferred every owner-only question before chat dispatch. New behavior routes a sanitized notification only when exact-chat sending is locally authorized; owner_notified means send clicked, not approval. Existing per-project grants, rate limits, deduplication, policy revision, scoped URL and uncertain-send rules remain binding. No AI owner approvals or provider confirmation bypass. Focused AI bridge tests 21/21 passed; full Mac pytest 297 passed, 8 skipped, 75 subtests passed; TypeScript/Vite build passed. Candidate branch only; actual owner confirmation and live routing are not tested. No running ADM installation, project grants, credentials, or TSKR/TRIF emulator state changed.

## 0.5.20 — automatic native build correction

- Owner reported failed automatic runs. Installed ADM 0.5.19 was healthy; actual auto jobs 9965 and 9974 failed at Compile local artifact, Tauri CLI 2.13.0 rejected worker-provided CI=1 because --ci expects true/false. Job 9974 had passed its 294 Python checks and frontend build before the failure.
- Reproduced the identical CLI argument error. Worker now exports CI=true. A small npm Tauri launcher only normalizes legacy CI=1 to true, ensuring the still-installed old worker can build the corrected source; other CI values are preserved. No dependency, permission, project-config or device changes.
- Actual Tauri CLI with legacy CI=1 now passes argument parsing and proceeds to the deliberately invalid target diagnostic. Added automated isolated auto pipeline checks for boolean CI during validation and compilation. First fixture omitted a mandatory unit command; corrected it. Full rerun: 295 passed, 8 skipped, 75 subtests, TypeScript/Vite and cargo check passed. Native automatic job on new commit still needs verification; installation of 0.5.20 remains separately pending owner approval.

## 0.5.20 — explicitly delegated chat fallback

- Owner approved implementing the fallback after 0.5.19 returned no native form support on live ChatGPT. New separately authorized Apply reviewed routine settings operation; it does not enter Full Development or Routine grants. One-time local permission enrollment required, including for every affected project on ALL. Exact existing snapshot restrictions, same authenticated MCP actor and request digest, transactional state/expiry/scope checks, actual persisted preview verification, grant recheck, safe duplicate receipt and rejection of contradictory decisions. No security/privilege increase, member/profile changes, hidden-terminal change, browser consent, release or credential route. Receipt says delegated MCP execution, not independently verified owner consent. Clients must wait for the actual user response. Native approval remains preferred when supported. Update does not alter granted operations.
- Focused real stdio and isolated settings regression: 15 passed, including client without elicitation, no delegation → refused, explicit grant → applies precisely, same decision is idempotent, contradiction denied, privilege increase denied and stale state denied. Full Mac validation: 294 passed, 8 skipped, 75 subtests; TypeScript/Vite, cargo check and synthetic UI smoke passed. Installation requires separate owner consent. Live ChatGPT custom MCP metadata still needs Refresh before new tools can appear; the browser connector blocks control of chatgpt.com, so the user must do the refresh.

## 0.5.19 — chat-side routine settings review

- **Installed and remotely verified:** pinned 3c5eb47f78672acaccd3396a513aa91e1bec5f52, supervised native install succeeded, artifact SHA-256 e51048a801642c19c1f482d19480d32db0807a53451edb99db2ef069b8505681. Local MCP exposes 146 tools, actual remote bridge and bundle 0.5.19, six project grant maps exactly unchanged (61 operations each), five emulators still connected. **Live chat confirmation blocked:** the current ChatGPT connector reports settings_chat_form_supported=false and its catalog still lacks the reviewed-settings tools. Native isolated stdio form test passed, but no live chat approval or live settings mutation was executed. Reconnection/catalog refresh and actual form support required; never simulate an owner approval.
- Owner wants settings approval inside the ChatGPT conversation instead of repeatedly opening ADM. Implemented native MCP form elicitation on main: prepare exact diff, confirm on the client, apply atomically and return a durable receipt. Full grants/profile/security changes, browser consent and release approvals still use local review because arbitrary MCP clients can produce their own form replies. Routine scope: worker preferences, visible terminal, reviewer daily limit, and revocations of selected routine grants without increases. No approval boolean in remote tool schema. Chat support is advertised by the actual connected client; unsupported, cancelled and timed-out calls do not apply changes. Local inbox remains for review/fallback.
- Focused regression passed 13 tests, including real isolated stdio elicitation, reject/cancel, duplicate receipt, stale update, scope restrictions and denial of privileged changes. Full Mac validation: 292 passed, 8 skipped, 75 subtests; TypeScript/Vite build, cargo check and rendered synthetic UI smoke passed. Owner approved supervised installation after validation. Actual connected-client elicitation and native install acceptance are separate and pending. No live setting, permission, emulator or project app changed.

## 0.5.18 — remote maintenance and reviewed settings

- **Installed and remotely verified** on Dec 22: pinned a164780d8cb76ce9b80abc8537c4b80a3d67efef; supervised unittest 255 run, 8 skipped, OK; native bundle SHA-256 a9865ffaf429579cb63eb0f89a373e15b45c38aac10a0ae38730fa52337e2251; backup of 0.5.17 and SQLite retained; code signature and smoke passed. One transient MCP timeout during swap; next capability call returned installed/running 0.5.18, 145 tools, six projects with all 61 effective grants each exactly unchanged. Work tunnel running, compatible remote reply after restart, queue idle. Installed diagnostic log reader returned pages from all five available sources (worker, self-update, both Work tunnel logs, current audit), with no raw tunnel payloads. Five AVDs online: 5580, 5582, 5584, 5586, 5590. No apps, databases, permissions or device sessions changed. The historical host audit chain still reports old link gaps; not rewritten. The current ChatGPT connector catalog has not yet exposed the four new names; reconnect/reload clients, then verify a real request and owner decision. Actual local desktop click-through remains pending; fixture and isolated stdio proved the flow.

- Owner requested remote diagnostic logs and settings preparation with owner approval only, including shared defaults and individual overrides. Implemented on current main from dc44689; source changes only until supervised installation. Read-only diagnostic catalog and bounded log pages, sanitized tunnel/audit fields, local offline log view, Work LaunchAgent recognition, local reconnect, and separate local-install and last remote call status. Existing KeepAlive remains unchanged; remote access cannot work during a network outage.
- Four new MCP tools: get_adm_logs, get_adm_settings, request_adm_settings_change and get_adm_settings_requests. Typed reviews cover explicit operation grants, development profiles, AI workspace, worker pause/sleep preference and native Terminal mode. All defaults preserve exceptions. Real setters preview inside a rollback savepoint and apply only via local exact owner approval within one transaction. Stale, revoked, expired and duplicate requests fail closed. Membership, OS permissions, credentials, backend and release authorization stay separate. No live settings changed in validation.
- Final Mac validation: pytest 289 passed, 8 skipped, 75 subtests; frontend typecheck/Vite and cargo check --locked --offline passed. Existing synthetic rendered React fixture extended: confirmed/cancelled settings review, single submit, receipt, log paging display and widths 320–1100; passed. Real isolated MCP stdio test proved sanitized log retrieval and pending → locally applied receipt. Actual installed desktop approval and live reconnect acceptance remain pending. Owner approved pinned installation after validation; retain all six project grant maps and five QA emulators.
- See docs/ADM_REMOTE_MAINTENANCE.md for the tool contract and approval sequence.

## 0.5.17 — one-screen QA session setup

- Owner approved implementation and install. All Projects → AI Workspace → Set up sessions: paste one saved conversation URL per selected project, review the exact destinations and AI review grants, then Save all sessions and Confirm locally. Existing shared settings, project membership, other grants and owner approval boundaries are not changed. New sessions require existing enabled chat reviewer, existing Chrome profile and existing eligible MCP enrollment. Existing session URLs remain distinct. Reconnect both AI clients after saving.
- Four isolated backend tests pass (atomic two-project save, idempotence, duplicate/stale/invalid route, nonmember and restricted profile, remote caller denied); rendered React fixture passes confirmation/cancel, duplicate prevention, shared default and project overrides, narrow grants, and 320–1100px no horizontal overflow. Frontend production build passes. Real signed-in browser sending and real model callback are not tested. No live configuration is changed by installation.

## 0.5.16 — shared settings with project overrides

- Owner requested a single shared default with individual project exceptions across AI Workspace, Projects Access and MCP Permissions. Defaults and exceptions persist locally; a later shared save preserves explicit exceptions. Existing grants remain untouched until the owner saves; chat destinations and send consent are still independent. No backend or emulator changes. New project membership and sensitive grants still require a reviewed save.
- Validation: focused worker regression and actual React synthetic fixtures; native update uses existing supervised test/build/rollback workflow. Synthetic UI testing does not establish a live signed-in chat round trip.

## 0.5.14 — AI Workspace UX polish, before native install

- Owner approved installing 0.5.14 with Unslop/Ponytail UI polish. Scoped to AI Workspace and its module guide; existing ADM theme, authentication, browser consent, MCP grants, queue logic and project settings unchanged. Before screenshot of the actual rendered React component with synthetic records showed inline, clipped fields, repeated heading and decision inbox below permissions. Now decision inbox and reviewer setup have a responsive grid, labeled full-width fields, semantic states, native filter, concise grouped settings, local confirmation, explicit draft/save/cancel and error feedback. Refresh preserves unsaved changes. Copy is available for awaiting prompts; uncertain sends are not encouraged to retry.
- Reusable local macOS synthetic fixture: node scripts/qa-ai-workspace/run.mjs (Node's native WebSocket, disposable headless Chrome and existing Vite, no new dependency or personal browser/session). Actual rendered before/after and 390px screenshots examined; tests passed on filters, draft-preserving refresh, Save/Cancel, duplicate-submit disable, error/draft preservation, discard, owner instruction and fixture reload. No horizontal overflow at 1100, 740, 390 or 320 px. Frontend typecheck and Vite build passed. Native cargo check was previously green at fc041be with identical native/worker code; the new standalone rerun exceeded the host tool's 25s deadline while compiling dependencies. Pinned self-maintenance will rerun worker validation and compile the native bundle before installation. Mock fixture is not a live desktop click-through or signed-in chat test.
- Native install explicitly approved; check queue idle, pin the newly validated main revision and use the existing supervised rollback-capable update. No hosted data, application build, emulator or live chat mutation.

## 0.5.14 — direct ChatGPT conversation decisions · 2026-12-22

- Owner confirmed the desired path: Claude → ADM → existing signed-in ChatGPT conversation → submit_ai_decision → ADM receipt → Claude. Implemented on latest main 7c88d91 in the separate Mac source checkout. Each project has its own locally assigned exact conversation URL and decision queue, with the existing Chrome profile selection retained. Chat mode is the default; old configs without an assigned URL defer, never automatically fall back to Codex. Legacy CLI requires explicit local selection.
- New separately granted send_ai_chat_prompt and submit_ai_decision operations. Structured prompt contains exact project/UUID/digest/policy revision; response binds to the pending receipt and remains advisory. Owner-only actions defer immediately; revoked grants/stale policies/mismatched IDs fail closed; duplicate clicks/responses cannot re-dispatch. One pending chat per project, 15-minute expiry, daily reservation cap; no idle inference. A shared MCP connection is not proof of model identity.
- Sender uses fixed-purpose Chrome Apple Events composer interaction only, behind a separate local consent. Exact URL guard in both phases; refuses missing/duplicate tabs and existing draft or recognized attachment; uncertain sends are never retried automatically. No transcript scraping, copied sessions, arbitrary scripts, credential entry or approval-card automation. Chrome's tab API cannot verify the profile ID, so owner must open the unique assigned conversation in the selected profile; Automation/JavaScript permission remains local. Manual prepared-prompt handoff is available if browser sending is not authorized/available.
- Validation on the Mac: 22 focused bridge/real stdio checks passed, including two distinct MCP clients submitting and reading the same scoped advisory receipt; synthetic DOM script test and native AppleScript compilation passed (not executed against the signed-in browser). Full pytest 267 passed, 8 skipped, 67 subtests passed; TypeScript/Vite build passed; cargo check --locked --offline -j 2 passed; diff check passed. Native packaging, installed desktop UI, actual signed-in send and real GPT MCP submission are not yet verified.
- Existing 0.5.13 install, both QA sessions, emulator assignments, project backends and native signing remain untouched. Next: separate owner approval at checkpoint to install 0.5.14; assign each existing ChatGPT URL in the selected IT profile, grant only the new required operations, reconnect both clients and run harmless live round trips. See docs/ADM_AI_WORKSPACE.md. No production or hosted changes.

## 0.5.13 — existing Chrome profile option

- Owner requested ChatGPT launch in the already signed-in Chrome work profile, with Claude continuing exclusively through ADM MCP. Added the local profile chooser, preserved the dedicated-profile default and independent decision queues. The launcher uses Chrome's standard profile selector without session copying, debugging, or signed-in-tab automation. Removed the Claude launch option. Existing choices require local review to select a shared profile. Source-only until a separately approved native update; no QA device or backend changes. Validation: 259 pytest passes, 8 skipped, 67 subtests passed; TypeScript/Vite production build passed. The existing IT Chrome profile was opened through Chrome's ordinary launch command without changing its data; installed desktop profile selector acceptance remains pending.

## 0.5.12 AI Workspace / Decision Bridge · 2026-12-21

- Follow-up health check on installed 0.5.11 found 12 missing chain links in the current audit file, each immediately following a record longer than the 8 KiB fixed-tail reader. All 4,658 individual hashes checked correctly; some gaps predate the AI Workspace work, and recent long source-write commands added others. Fixed the tail reader to locate a complete last JSON record; regression exercises 8,193, 32,768 and 150,000-byte commands and rotation. The historical audit file was not rewritten, reset or repaired; the health report may continue to report the existing link gaps. Owner review of history and native installation are separate.
- Source implementation on main from 40b33ac, using a separate Mac checkout. Added an AI Workspace panel, per-project explicit reviewer and persistent Chrome profile authorizations, separate MCP operations, private decision ledger, daily bounds, deduplication, atomic reviewer claims, policy-revision binding, and owner-only defer/record workflow. Defaults disabled; no hosted migrations, store releases, live project edits or actual owner approval bypass. The existing AppDateManager running 0.5.11 and all five emulator processes were left intact.
- Uses the official locally installed Codex CLI 0.174.0 signed in using ChatGPT, not consumer ChatGPT browser scraping or API-key extraction. Models run only on safe requested reviews, read-only, ephemeral, bounded, no shell, apps, hooks, child agents, memory, remote plugins or web search. Each project can run independently. Chrome workspaces are dedicated external headed profiles; extension installation and broad permissions remain local. Browser Lab's authorized typed synthetic controls are reused; no authenticated browser manipulation or extension install was live-tested.
- Validation on Mac: full worker regression at the first coherent batch 255 passed, 8 skipped (fixture-only Mac self-update tests), 67 subtests. Final focused bridge + real MCP tests 13 passed after hardening and policy-staleness checks; final TypeScript/Vite build and git diff check passed; explicit resource mapping complete. First TypeScript run found a missing navigation guide; corrected and rebuilt. Real dual Codex smoke: 2 independent synthetic prompts answered in 10.8 seconds; hardened detached two-project queue test: both running, both answered, 10.5s. Only harmless synthetic inputs sent. No actual migrated live ADM settings or real Claude requests.
- Initial policy: owner-only questions are recorded deferred without inference; continue independent QA. Routine recommendations do not constitute owner or service approval. Default model budget 12 per project per rolling 24h (configurable 1–30). Existing user login and ChatGPT usage apply. See docs/ADM_AI_WORKSPACE.md for exact grants and handoff. Native macOS packaging/installation, dedicated Chrome launch and extension acceptance, new MCP connection and both live Claude sessions remain pending.
- Next: checkpoint both ongoing QA sessions at safe boundaries, obtain owner approval for pinned native update, enable each local project and explicit MCP grants, reconnect both Claude clients, run benign live requests then resume. No auto-install/restart while QA is active.

## 0.5.11 installed and emulator acceptance · 2026-12-14

- Fast-forward code commit e6f2133a737e8ac92a5e84dbbaa91ff2e728905d. Linux pytest 252 passed, 1 skipped, 72 subtests. TypeScript and Vite passed. Pinned Mac maintenance passed unittest (211 run, 8 skipped), native build, backup, swap, restart and health checks. The desktop, worker and ChatGPT MCP reported 0.5.11 and protocol 6 with 136 tools and five projects. TRIF retained Full Development revision 1.
- TRIF QA evidence spans the maintenance checkpoints. Preflight 3688, compilation 3689, verified recovery 3699 and artifact 370 used 7790465c403f076e93a81bf306804ccc7c172a12. Build provenance shows qa=true. The original job remains failed at its old signature parser. No QA configuration was saved to the project or distributed.
- After disabling 5560's extra display, job 3712 launched TRIF on a full portrait screen (screenshot 378). On 0.5.11, jobs 3716 (5560) and 3717 (5562) verified 1080 × 2400 portrait, 2400 × 1080 landscape across emulator restart, then portrait and reset. Left both in portrait at 1080 × 1920, 420 dpi. 3716 verified streamed APK bytes, launch, foreground, screenshot 381 and zero crashes (382). 3717's post-install adb pull failed. Retry 3720 verified the installed package, certificate and identical SHA-256 on 5562, launch, foreground, screenshot 385 and zero crashes (386).
- Earlier live TSKR checks and all AVD assignments are recorded below. No physical TRIF device assigned. No live Claude session, external authentication, production operation or application source edit was attempted. Independent external clients retaining older stdio servers must restart them. Desktop click-through QA and complete application regression builds for other projects remain unverified.
- Explicit app/worker/tunnel restart was requested after QA. The first capabilities poll timed out during tunnel recovery. Subsequent live health and capability calls reported the active 0.5.11 worker, verified remote connection, bridge 0.5.11, protocol 6, five projects, no restart required and intact audit. TRIF retained its grant. Refresh 3723 returned the same approved SHA. No second live TRIF commit was available. The two-revision automated fixture passed without intervening approval.
- A clean run of the normal workflow on 0.5.11 passed preflight 3725 and build 3726 without recovery, producing verified QA APK 388 (trif.app, SHA-256 f3a4f982ca374750489f337c4bcfccb0b2b3f0e2efcd7e14f45e629d62aaeb49). TSKR Android and Admin configured tests 3727 and 3728 passed. ADM preflight 3729 passed. Above All refresh 3730 fetched f4ea4806e62fa301ef19f1f52c4132a5b358a3d1.
- Final end-to-end job 3732 completed all 16 steps for artifact 388 across 5560 and 5562. Both showed portrait 1080 × 1920, verified the streamed APK, launched, passed the exact foreground check and recorded zero crashes. Client screenshot 389 and crash report 390. Tasker screenshot 391 and crash report 392. Above All preflight 3733 passed, unit validation 3734 failed (exit 1). No application sources modified.
- TRIF AVDs reported hw.keyboard=no and Android nokeys. After job 3736 stopped both, backed up each config as config.ini.adm-keyboard-20261214123318 and enabled hw.keyboard=yes, hw.keyboard.lid=no and cold boot on these two AVDs. TSKR and standalone AVDs were left alone.
- Job 3738 passed all 12 post-keyboard steps including launch and foreground on both TRIF AVDs. Live Android configuration on both changed from nokeys to keysexposed-qwerty. Both reported only display 0 at 1080 × 1920, rotation 0. Owner hardware keystrokes have not been independently verified.

## Device display follow-up · 2026-12-14

- The Mac installed bfb3c0d6eec0b015743a455dd44e4e434546d759 as 0.5.10 through self-maintenance. Linux 251 passed, 1 skipped. Recovery job 3699 verified TRIF artifact 370 from compilation 3689, package trif.app 1.0.0 (1), SHA-256 3a2ac4232afbe6f9e8b1a715c936ec8717c94236d91a6d040dfa7231b20f700a, QA provenance true. Job 3703 verified streamed installation and installed bytes on 5560, then foreground verification stopped on a second display.
- All five AVD configs checked. TSKR 5554 and 5556 passed jobs 3702 and 3706 with resize to 1080 × 2400, landscape 2400 × 1080 across restart, portrait and restoration to 1080 × 1920 at 420 dpi. Standalone-QA has portrait 1080 × 2400 at 420 dpi, no extra display and no assigned project role. No standalone control attempted.
- TRIF 5560 had an extra 2160 × 3840 display and mixed primary and secondary app records. 5562 reported NOSENSOR despite a rotation lock. Job 3707 reset both baselines and 3710 stopped 5560. Backed up its AVD config to config.ini.adm-20261214121128, disabled only its extra display and selected cold boot. No user data wiped.
- 0.5.11 selects primary display 0 for geometry and app checks, rejects ambiguous display records and saves/restores fixed-to-user-rotation for images that support it. Linux device suites 68 passed, 10 subtests. TypeScript and Vite passed. Native checks pending.

## 0.5.9 Mac acceptance · 2026-12-14

- Pushed 5733ad586b2eb0ceaf7832e0df9cc8776de0f073 fast-forward to main. Final Linux run on this commit: 251 passed, 1 skipped, 72 subtests. TypeScript and Vite passed.
- The first pinned self-update stopped during discovery because the Mac bridge interpreter lacked pytest. Installed pytest 9.2.0 in that environment via ADM and repeated the same pinned update with testing enabled. Mac unittest ran 210 tests, 8 skipped, OK. Supervisor completed native build, backup, swap, service restart and health checks. It reported five projects and 136 MCP tools. Installed app, worker (PID 66498) and ChatGPT MCP all reported 0.5.9, protocol 6. Remote verified, audit intact. Independently launched Claude was not observed.
- TRIF Full Development revision 1 persisted. Refresh 3685 imported 7790465c403f076e93a81bf306804ccc7c172a12 with execution allowed without manual approval. Environment validation and signing passed. Batch 3688 used qa-apk. Preflight passed. Client boot and display readback 3687 reported portrait 1206 × 2622, 480 dpi.
- TSKR Android and Admin preflight jobs 3692 and 3693 passed on 0405a23 and 6734e82. Above All still had no recorded revision. ADM reported 5733ad5.
- Native findings for 0.5.10: build 3689 compiled the TRIF QA APK, but Build Tools 37 prints “V2 Signer: certificate” instead of “Signer #1 certificate”. Verbose apksigner verified one signer. The parser now requires that count for scheme labels, rejects duplicate digests, and still checks both pins. Recover this build through ADM.
- Tasker 3691 applied 1080 × 2400. Rotation settings read angle 1, yet Android stayed portrait. Job 3694 restored the original 1080 × 1920, 420 dpi, automatic rotation. Use WindowManager rotation and save/restore the app orientation policy on supported AVDs. Focused Linux validation passed 75 tests and 12 subtests. Recheck landscape, restart and restore on the Mac after update.

## 0.5.9 development access and emulator controls · 2026-12-14

- Started from main 0f21193. On the Mac, 0.5.8 reported worker and bridge 0.5.8, protocol 6, Full Development for TRIF. Refresh 3669 succeeded at 7790465c403f076e93a81bf306804ccc7c172a12. Environment validation and signing passed. Preflight reproduced the exact-revision approval error.
- Source status and execution now use the same decision. For Full Development in development, qa or staging, a verified tracked local Git tip qualifies after import. Existing 0.5.8 receipts migrate on refresh from an approved tracked ancestor. The importer checks the Git directory identity, branch, app directory, tree and fast-forward history. Changing the repository requires local review. Other local source types retain explicit approval. Remote Git builds, tests and preflight resolve against the configured branch and reject side commits.
- Use queue_project_checks with the exact SHA, steps preflight and build, format qa-apk for Expo test listings. This sets EXPO_PUBLIC_TEST_LISTINGS=1 in an isolated job snapshot and checkout. QA artifacts including recovered APKs are blocked from distribution. Normal builds keep the existing profile, dotenv and Keychain assignments. Release, deletion, authentication and new device consent remain separate.
- Device Lab streams the verified APK, rechecks installed bytes, and routes quick rotation and display layout through one recoverable baseline per assigned AVD. Apply size and layout uses the selected orientation. Viewport receipts contain numeric geometry only. Android can omit overrides matching physical size or density.
- Connection health filters incompatible bridge receipts. Self-maintenance probes the actual stdio capability version and protocol. Managed tunnels restart during install. External clients holding older stdio processes must restart those processes.
- Linux validation during implementation included the 244-test baseline suite (one skipped), 12 source tests including a real Git upgrade, two builds and side-branch rejection, 67 device/diagnostic tests and a real stdio probe (136 tools, protocol 6). The final focused run passed 92 tests with one skipped. TypeScript and Vite passed. TSKR Android and Admin refreshed in jobs 3675 and 3677. Android signing passed. All five environment inventories reported zero missing required fields. No project app sources edited.
- Pending at this checkpoint: pinned native self-update and live TRIF acceptance, including another real revision. No physical device assigned to TRIF. Do not infer native acceptance from the Linux tests.

## v0.5.8 installed on the Mac — 2026-12-14

- Owner ran the pinned bootstrap for 9744d0de286f4f6688e5b50fcc2c4d64c59cf7cb with `ADM_PYTHON=$HOME/.venvs/adm-qa/bin/python`. Owner's Terminal output:
  - preflight passed: git 2.56.1, node v24.22.2, cargo 1.100.1, Xcode CLT, 35 GB free, Python 3.12.16;
  - source integrity verified;
  - supervisor state `succeeded done`;
  - "ADM 0.5.8 installed from 9744d0d…".
- So on macOS the worker tests (including the native Terminal contract tests), Tauri build, codesign verify, smoke test, backup, swap, restart and health checks all passed inside the supervisor. Acceptance step I1 passed. The full supervisor log is on the Mac at `~/Library/Application Support/com.underchargers.appdatemanager/self-maintain/log.txt`.
- Owner reports that Owner Host Access and the macOS prompts were already accepted. Confirm with I2–I4 and T1 through ADM.
- Next: ChatGPT runs docs/NATIVE_ACCEPTANCE_0_5_8.md from I2 onward through ADM's MCP tools, recording real evidence here. Later ADM updates use ADM maintenance (Settings) or `start_adm_self_update`, not the bootstrap.

## v0.5.8 bootstrap blockers fixed — 2026-12-14

- The first real Mac bootstrap at 867ee13 aborted safely before replacing the app: 199 tests ran with 2 errors in test_native_terminal, and real Terminal.app windows opened. The owner verified `$HOME/.venvs/adm-qa/bin/python` (3.12.16, mcp imports). The Mac is still on 0.5.6.
- BUG-01 interpreter: `PY=$(PlistBuddy … || command -v python3)` captured PlistBuddy's "Does Not Exist" stdout into the path. `find_python` now tries, in order:
  - `ADM_PYTHON` (if set and invalid, it fails clearly);
  - the LaunchAgent's interpreter, only when the plist exists;
  - `~/.venvs/adm-qa/bin/python`;
  - python3.13…python3 on PATH;
  - Homebrew / `/usr/local`.

  Each candidate must be 3.11+ with mcp. Tests: worker/tests/test_bootstrap.py (fake interpreters: missing LaunchAgent, override, invalid override, PATH fallback, nothing usable).
- BUG-02 readiness: production bug. macOS `/usr/bin/script` flushes its log every 30 s by default, so the 15 s readiness check could never pass. The launch command is now `/usr/bin/script -q -t 0 <log> /bin/zsh -l -i`. The fake test backend used GNU `script -c` syntax; on macOS it now runs the exact production launch command, and on Linux the util-linux form.
- BUG-03 real windows: the MCP stdio test ran `host_run` in a worker subprocess with the default Visible preference, which reached the real AppleTerminal. `available()` now refuses the real backend unless the state folder is the installed ADM's (`ROOT == DEFAULT_ROOT`) and `ADM_NATIVE_TERMINAL` is not `off`. Diagnostics no longer call osascript in that case, and the supervisor's test run sets `ADM_NATIVE_TERMINAL=off`. Production Visible remains the default. The fake backend now closes its pty fds.
- Validation (Linux): pytest 244 passed, 1 skipped, 72 subtests. The supervisor-style `unittest discover` (isolated ADM_DATA_DIR, ADM_NATIVE_TERMINAL=off) ran 205 tests OK with 1 skipped. npm build and shellcheck pass. Not re-run on a Mac yet.
- Owner cleanup: close any leftover "ADM ·" Terminal windows from the failed run. They point at deleted temporary folders.
- Validated code commit: 9744d0de286f4f6688e5b50fcc2c4d64c59cf7cb. It supersedes 867ee13; do not install 867ee13.
- Next action on the Mac (Terminal, once):

```bash
SHA=9744d0de286f4f6688e5b50fcc2c4d64c59cf7cb; curl -fsSL "https://raw.githubusercontent.com/underchargers-ucmm/AppDateManager/$SHA/scripts/bootstrap-0.5.8.sh" -o /tmp/adm-bootstrap.sh && ADM_PYTHON="$HOME/.venvs/adm-qa/bin/python" bash /tmp/adm-bootstrap.sh "$SHA"
```

## v0.5.8 installation readiness — 2026-12-14

- Based on d2b0def. Source only; no Mac attached to this cloud session. The Mac still runs 0.5.6; nothing was built, installed or restarted there.
- QA-12 unsaved edits: ProjectEditor reports a dirty flag (serialized draft vs. initial); App asks Save / Discard / Continue editing (shared `chooseAction` modal, trusted local clicks only) before sidebar navigation or Cancel. Save submits the form and navigates only after a successful save (`settled`); failed saves keep the draft.
- QA-13 footer: while editing, `.workspace-main.editing` is a flex column, the form fills it, only `.project-editor-fields` scrolls, and the footer is a normal flex item. No sticky offsets remain.
- QA-17 fixed-width root cause: the CSS shell was already fluid. The constraints were a fixed 1100×760 native window that reset each launch, a two-column field grid that stretched inputs across large screens, and fixed caps on previews, logs and dialogs. Fixes:
  - tauri-plugin-window-state =2.5.1 (size/position/maximized; off-screen positions not restored; fullscreen not restored);
  - default window 1200×800, min 680×530, resizable/maximizable;
  - `.fields` auto-fill columns (min 300px) with wide single-line inputs capped at 960px;
  - grant grid auto-fill;
  - device previews scale to 78vh (auto width/height keep tap mapping exact);
  - log panel grows with the window;
  - dialogs capped to the viewport;
  - collapsible sidebar rail persisted in localStorage `adm.sidebar`.
- QA-15 bootstrap: `scripts/bootstrap-0.5.8.sh <sha>` checks:
  - tools, Node 18+, disk space, and worker Python 3.11+ with `mcp`;
  - that the commit is on main, plus `git fsck`;
  - then runs the supervisor pinned with the new `commit` option, verified in `Run.source()`.
  `signingIdentity: "-"` makes `codesign --verify` deterministic. MCP `start_adm_self_update` gains `commit`, `mode=recover` and all simulations.
- QA-16: docs/NATIVE_ACCEPTANCE_0_5_8.md rewritten by area. Groups: installation I1–I4, host H1–H10, Terminal T1–T13, maintenance M1–M9, projects/devices P1–P8, window W1–W6. All steps pending.
- Validation:
  - Linux worker tests: 238 passed, 1 skipped (macOS sandbox), 72 subtests.
  - `npm run build` passes.
  - `cargo check --locked` passes on Linux (GTK/WebKit dev headers installed; not a Mac build).
  - Browser tests: validate-project-enrollment.py passes. `capture-settings-ui.py --checks` passes; it covers no horizontal scroll on every sidebar page, editor footer visibility with the last section above it, and grant columns at 1024×768, 1280×800, 1440×900, 1920×1080, 2560×1440 and 3440×1440. It also covers sidebar collapse persisted across a reload, and unsaved changes (no prompt when unchanged; Continue keeps the draft; Discard; a failed save keeps data; Save then navigate). The draft also survives resizing.
  - Bootstrap: shellcheck clean, plus a Linux dry run with only macOS commands stubbed (real clone, on-main check, fsck, cancel path, bad-SHA path).
- NOT validated on a Mac: Tauri build/codesign, window-state restore, native fullscreen, multiple displays, the real install, launchd, tunnels, Terminal.app, macOS prompts, devices.
- Validated code commit: 867ee13f5a8c2c958ee4cb864d6a4fd4e1bfdd68 (later commits on main only touch documentation unless recorded here).
- Superseded install command for 867ee13 removed: see the 9744d0d entry above.

  Then enable Owner Host Access locally, approve the Automation prompt, and have ChatGPT run docs/NATIVE_ACCEPTANCE_0_5_8.md, recording real evidence here.

## v0.5.8 operational autonomy, native Terminal, UI refinement — 2026-12-14

- Based on 0.5.7 (9d7b7a0). Stage 1 backend 29417ff; stage 2 (this checkpoint) UI, bootstrap, docs. Source only: no Mac was attached to this cloud session, so nothing was built, installed or restarted on the Owner's Mac, which still runs 0.5.6.
- Backend: crash-safe self-update (journal, RENAME_SWAP, retained backup, standalone adm_recover.py watchdog LaunchAgent, schema-aware DB restore, locks), real MCP stdio probe and separate connection levels, hash-chained rotating redacted audit, legacy --project registration scope with revoke, emergency stop, native Terminal.app sessions (adm_native_terminal.py, native_terminal tool, host_run mode preference/visible/background, Visible default).
- Remote UI from All Projects: webview mailbox `ui_control:*`, enabled only locally; MCP commands for project P use it only when P has no live mailbox of its own and the caller holds control_adm_ui for every configured project (mcp_server passes `covers`).
- UI: Settings → MCP access → Owner host access now holds Terminal mode (segmented), Open Terminal, permission diagnostics, session takeover/release/interrupt/show/close, ADM maintenance (update/repair/rollback/recover/health, live log), registration revoke, emergency stop. Grants grouped Routine / Development / Separate authorization with counts and Select all/Clear all. Project editor is one scrolling form with a section jump bar and sticky Save/Cancel. Segmented controls replace the tunnel profile, project access profile and Build History filter selects. `host_maintenance_status` runs the MCP health probe only when `health: true`.
- Bootstrap: scripts/bootstrap-0.5.8.sh (owner runs once on the Mac; pins ADM_BOOTSTRAP_SHA; does not enable Owner Host Access). Docs: docs/OWNER_HOST_ACCESS.md (crash safety, health, native Terminal, Automation/Accessibility, emergency controls, bootstrap), docs/NATIVE_ACCEPTANCE_0_5_8.md (N1–N22, all pending).
- Validation (Linux): 237 passed, 1 skipped (macOS sandbox), 72 subtests; TypeScript + Vite build passed; Playwright: scripts/validate-project-enrollment.py passed against the new dist; scripts/capture-settings-ui.py captured before/after screenshots (All Projects header, project editor, MCP access) against the real worker CLI. Native Terminal tests are mock-tested only (FakeTerminal with a real zsh/script pty). Self-update tests use fixture bundles.
- NOT validated: cargo check, tauri build, codesign, real /Applications swap, launchd watchdog, Homebrew/launchd tunnel restarts, Terminal.app AppleScript, Automation/Accessibility/Screen Recording prompts, devices.
- Exact next action on the Mac: run scripts/bootstrap-0.5.8.sh with ADM_BOOTSTRAP_SHA set to the reviewed main commit, then work through docs/NATIVE_ACCEPTANCE_0_5_8.md and record real evidence here.

## v0.5.7 owner host access and self-maintenance — 2026-12-14

- Based on main 54649fc. Source only; this cloud session had no Mac attached (list_computer_folders returned none), so nothing was built, installed or restarted on the Owner's Mac.
- New worker/adm_host.py: local-only Owner Host Access switch (SQLite, survives updates), host file tools (list/stat/read/write incl. resumable base64 chunks with SHA-256, copy/move/delete-to-Trash/mkdir/hash/zip/tar.gz/extract), one-shot host commands, durable detached background jobs, audit log, health diagnostics, worker/tunnel/app restart, remote project registration with profile and MCP-grant inheritance.
- adm_shell gains a host mode: persistent, reconnectable owner login-shell PTY without the project sandbox, gated by host_terminal and the owner switch.
- New worker/adm_self_update.py: detached supervisor for fetch → tests → npm build → tauri build → verify/archive → reserve queue → prepare_update → bundle swap with retained backup → self_maintenance_finish (existing finish_update path) → tunnel restarts → health (worker version, MCP tools, unchanged projects/profiles/grants) → automatic rollback.
- FULL profile adds host_files, host_terminal, register_project, maintain_adm. Desktop: Settings → MCP permissions → Owner host access. Version 0.5.7 in all five manifests; both new modules are bundle resources. Docs: docs/OWNER_HOST_ACCESS.md.
- Linux validation: 226 passed, 1 skipped (macOS sandbox), 67 subtests; TypeScript + Vite build passed; resource manifest complete; git diff --check clean. New tests cover files (9 MiB binary chunked round trip, boundaries), commands, jobs, host PTY reconnect, registration inheritance, MCP stdio transport, and a real fixture-bundle self-update (worker restarted on new version, permissions preserved), forced health-failure rollback and test-failure no-op.
- NOT validated: cargo check / native tauri build, real /Applications swap, codesign, launchd/Homebrew tunnel restarts, MCP reconnection through the live tunnel, Android/iOS device QA. These require the Mac.
- Exact next action on the Mac (one time): build and install 0.5.7 with the existing release procedure (docs/RELEASE_0_5_6.md steps with 0.5.7), enable Owner host access in Settings, restart the tunnel. After that, AI agents run start_adm_self_update for future updates and the acceptance list in docs/OWNER_HOST_ACCESS.md through MCP.

## v0.5.6 independent sources — 2026-12-12

- Starting from main at 2e6ed867632e3831f2494b967fe0505adc4b996c. Live MCP reported installed/bundled 0.5.5, protocol 6, and the original four project enrollments.
- ADM-managed Git revisions now feed the existing build pipeline for local Git, bundle, folder, and ZIP sources. An isolated Linux run enrolled each source, approved its exact revision, ran the real queue, and generated a verified fixture artifact for each. No external project sources were used.
- Chromium exercised form variants, consent/cancellation, error persistence, processing and single submission, saved state after reload, and desktop mailbox navigation, hierarchy, and redaction. It uses the production frontend and real worker CLI with a simulated native capture.
- Remote Git keeps existing project configurations, provider credentials, and polling. Enrollment de-duplicates repeated requests while named project configurations can share a source.
- A disposable Node fixture with no Git repository passed offline npm ci, preflight, tests, build, and artifact inspection. The pinned folder revision was c194955a5b0af4e604cfb7362c8976ffa138f5c5 and dist/app.txt had SHA-256 ca2d3ff6d5883dbc00de96c748a1ccc8f417a3a2425faf1c9c2196c3f1ccc660.
- Linux regression passed 213 tests and 61 subtests with one macOS-only sandbox test skipped. The final artifact-inspection adjustment passed the 27-test focused source, workspace, and bridge suite. The final focused run passed 92 tests with one skipped. TypeScript and Vite passed.
- Mac ADM job #3020 validated the implementation commit 8be2eedca63deb633293cf900d827b11727679be with 214 Python tests, 61 subtests, TypeScript, and Vite. The existing branch watcher fetched this commit and reported its duplicate automatic observation as skipped in job #3021. The installed MCP retained TSKR Android, TSKR Admin, Above All, and AppDateManager on main.
- Mac build job #3023 ran the exact implementation commit and passed validation again. The configured ADM project has no build command and output paths for desktop packaging, so the job stopped before compilation. The release Mac's local signing workflow in docs/RELEASE_0_5_6.md is the remaining route for the signed updater and DMG.
- Locked Cargo metadata reports 0.5.6. Linux cargo check stopped at missing GLib development metadata. ARM64 compilation, the signed installer, installed bridge acceptance, and mobile device acceptance require the release Mac. No updater has been published.

## v0.5.5 action-feedback hardening — 2026-12-12

- Owner approved ADM-first remediation. Based on main `12167de`. Consolidate all 39 remaining browser-native confirmation calls across 16 modules into a shared local modal. Default focus Cancel; Escape cancels; trusted local click required to approve; no remote UI targets; remote interaction blocked while a modal is open. Existing Host File Manager exact-plan confirmation and backend permission checks preserved.
- Add explicit processing/response feedback for selected UI mutation requests, and more specific feedback in permissions, development access, approvals, test accounts and Web Lab. This is not proof every button in the app has been exercised.
- ADM job #2940 on `b79c6e064ec929e3c92442b136cccc370459fb88` passed 206 tests and 58 subtests, TypeScript and Vite (59 modules). Verified all five version manifests and npm root lock entry at 0.5.5. This checkpoint changes only documentation. Native signed build, click-through regression and deployment pending. Current installed v0.5.4 remains working except the reported enrollment defect. Preserve existing tunnel services, state, and emulators.


## Host File Manager action feedback remediation

- Owner reported Enroll folder does nothing in installed v0.5.4; live MCP list_host_roots returned empty for all four projects. Native window.confirm is a suspected WebView issue, not a proven root cause.
- Replace Host File Manager enroll/revoke/approve with explicit in-app review, single-flight submission, saved-state readback and accessible status/error/cancel messages. Preserve local-only authorization and exact plan semantics. No real enrollment, file removal or installation performed by this patch.
- ADM job #2917 at `21ed6985d81591729eb83e89236b36183d020d56` passed 206 tests, 58 subtests, TypeScript and Vite build; this documentation checkpoint changes no tested code. Native build, actual click-through acceptance and broader legacy action-feedback audit remain pending. Do not describe native QA as passed based on compile tests.


## v0.5.4 source checkpoint — 2026-12-12

- Host File Manager and project cleanup candidate based on `82d7132`. Explicit local directory enrollment, scoped MCP operations, reviewed batch approval, reversible quarantine and restore; All Permissions includes new grants. No live folder grants or removal performed.
- Verified on the owner's Mac: ADM job #2878 at `ddcd4d49eb887d9ef26c60732c7efa85adb34522` passed 206 tests and 58 subtests, TypeScript typecheck and Vite production build. npm ci reported zero vulnerabilities. This documentation-only checkpoint preserves those tested code bytes. Owner subsequently provided successful cargo check, 166 release-script unit tests, signed updater archive and DMG build at `16e3f44`; live MCP confirmed installed/bundle 0.5.4, 52 grants, four projects and both emulators online. Host enrollment click-through acceptance failed and is being remediated above. Owner authorized local install and fast-forward main push. Preserve existing data and signing configuration.
- See docs/HOST_FILE_MANAGER.md and docs/PROJECT_CLEANUP.md.

## Current Baseline

- Repository: underchargers-ucmm/AppDateManager
- Authoritative branch: main
- Implementation checkpoint: `f1097fbebacc476f7c57c79eb4027f70499350aa` based on main db2f5a7.
- Automated validation: PYTHONPATH=worker python -m pytest -q -rs worker/tests passed 186 tests and 48 subtests. One macOS sandbox test skipped, one dependency warning. npm run build passed. Java helper compiled against Java 8 APIs. Resource mappings checked. Isolated stdio discovery, typed schemas, permission rejection and scoped history read passed.
- Current version: 0.5.5 source, installed ADM 0.5.4, protocol 6. Action-feedback hotfix not yet installed. Historical baseline below is retained for reference.
- Last updated: 2026-12-12 Asia/Manila

### Device Lab continuation

F01–F04 now include 49 screen presets, overlay and rotation restoration, jitter and intermittent scenarios, GSM where reversible, guarded UID monitoring, assigned iPhone syslog, comparative ICMP and HTTPS probes, upload and a no-curl Android helper. See docs/DEVICE_LAB.md and docs/ADM_PERMISSION_PROFILES.md for local acceptance and permissions. Owner handles native work. Keep automatic images disabled except for explicitly enrolled synthetic APKs. No arbitrary packet loss control, Apple hardware emulation, full source symbolication or private iOS logging. Verify DEX execution, device recovery, operating-system log formats and cross-device isolation locally. Prior entries below describe historical checkpoints.

## Active Work

- Assigned agent: none
- Assigned modules: none
- Files being modified: none
- Current task: none — branch cleanup is waiting on the Mac (see Pending Work)
- Known dependencies: Owner's Mac with ADM running, for project-config inspection
- Coordination status: free

## Completed Implementation

- Completed QA items: consolidation of all ADM branches into main (2026-12-09).
- Completed modules: emulator GPS presets and travel simulation, standalone QA tools and installed-app QA, Appium session binding, local signed iOS builds with exact-device installation, TSKR Expo Web Lab with credential-form recording protection. See `docs/RELEASE_0_5_3.md`.
- Relevant commits: previous main `a600cfd`; fast-forward to `822e22c` (feat/ios-local-install, which already contained gps-seed `8a6db6d`, standalone-qa-tools `5345c59`, standalone-appium-qa `5e420e9`); merge of qa/web-lab-validation `3131d3e` → `0d87034`.
- Actual validation results (Linux cloud sandbox, 2026-12-09):
  - `pytest worker/tests`: 145 passed, 1 skipped, 1 failed. The failure is `test_mcp_stdio_051` — the sandbox has `mcp` 2.x while `worker/requirements-mcp.txt` pins `mcp<2`. It fails identically on `822e22c` without the Web Lab merge. Not a merge regression; still unverified.
  - `py_compile` of all worker modules and `git diff --check`: passed.
  - TypeScript (`npm run build`) and `cargo check`: NOT RUN — no `node_modules` or crate cache and package installs were blocked.
  - Native macOS build, Device Lab, Appium, iOS and Web Lab runtime acceptance: NOT RUN.

## Pending Work

- Remaining implementation: none.
- Required before branch deletion: on the Mac, list registered ADM projects and active jobs; switch the project tracking `feat/device-lab-gps-seed` (and any other project on a non-main branch) to `main` in place. Then delete the five redundant branches below. All five tips are ancestors of main, so no archive tags are needed:
  - `feat/device-lab-gps-seed` `8a6db6daea127d7cde319916c630ae46e67814bc`
  - `feat/standalone-qa-tools` `5345c5953738bf1aabd7eb0c9adb508cf6a02e33`
  - `feat/standalone-appium-qa` `5e420e96aa9c264919ea064300d25b1d927c486a`
  - `feat/ios-local-install` `822e22c34b6602c19e396615ff150e4156521546`
  - `qa/web-lab-validation` `3131d3e5740d7ea1c9b786e2c2384d46f32c05c1`
- Deferred validation: `pip install -r worker/requirements-mcp.txt` then rerun `test_mcp_stdio_051`; `npm ci && npm run build`; `cargo check`; native 0.5.3 signed build.
- Deferred physical-device QA: iPhone install (Owner has no iPhone); Android Device Lab acceptance of 0.5.3.
- External dependencies: Owner's Mac (offline from this session on 2026-12-09).
- Genuine blockers: ADM project configuration is local SQLite on the Mac and could not be read.

## Deployment Status

- Latest validated source: `0d87034` (partial, as above)
- Latest built artifact: none for 0.5.3
- Latest installed version: unknown from source; Owner's Mac runs a pre-0.5.3 build
- Hosted migration status: no schema change (schema 3)
- Production deployment status: none. No GitHub release, no install.

## Security and Restrictions

- Existing security safeguards: permission grants and MCP operation grants, release approvals, signing pins, exact-device authorization, Web Lab credential-form protection and isolated backend, fail-closed standalone QA.
- Disabled features: automatic OTA (off by default).
- Required Owner approvals: local 0.5.3 install, any release publication, iPhone install.
- Existing deployment restrictions: no GitHub CI workflows or Vercel config in this repo. GitHub webhooks could not be inspected from the session.

## Continuation Instructions

- Exact next action: locally run signed desktop release procedure for v0.5.4, preserving the installed app and state backup; reconnect both MCP clients and validate synthetic-folder operations before enrolling real directories. ADM tracking was switched to main and fetch succeeded in job #2869. Historical branch deletion is not part of this release.
- Do not repeat completed tasks.
- Preserve existing implementations.
- Strict main-only development (see `CLAUDE.md` / `AGENTS.md`).
- Coordinate simultaneous changes.

---

## History (pre-consolidation notes, kept for reference)



## v0.5.1 stabilization

- Started at `673b167a6c56f2b0118314673024c71386dae1a9`. Package, npm lockfile, Rust and Tauri manifests now declare 0.5.1. MCP remains protocol 6.
- Schema 3 uses an atomic SQLite upgrade guarded by the existing worker lock. The regression fixture replays the 0.4.x downgrade and duplicate assignment failure with 46 jobs and four Keychain metadata records. Backups, integrity and foreign keys, version rejection, concurrent access, and ambiguous recovery have test coverage.
- Native signed upgrades retain the queue reservation through worker shutdown, backup, installation and the new bundle's local health checks. Login agent reconciliation and Homebrew tunnel restart require Mac acceptance.
- Full Development Access remains local per project. A stdio protocol fixture checks the six grants, cross-project isolation, capability refresh and the exact local release boundary. Legacy direct remote publication calls require the exact approval route.
- The known Job #43 source is `0d712a2c228f44144ed29277a8d35f21b5c6520d`. The live 0.5.0 tunnel showed a failed job and no registered APK. It later became unavailable. Recovery and actual certificate/access verification remain pending on the Mac.
- See the [v0.5.1 release procedure](docs/RELEASE_0_5_1.md) for one native app and DMG build, migration verification, and Mac acceptance. Keep the actual devices and provider targets separate from fixture results.

## v0.4.1 development on main

### Consolidated release candidate integration

- Unified local permission review now exposes missing grants and new operation diagnostics, preserves supported existing scopes, and keeps sensitive grants individually authorized.
- Regression Guard has project-local nested feature contracts and managed file write enforcement for protected paths. External editors, arbitrary terminal commands and GitHub writes are not intercepted.
- ADM Cloud uses separate Supabase project noxnlmaiozclakrvfjyg. Optional local authentication stores sessions in Keychain. Per-owner SQLite outbox and cursor, project opt-in, conflict review, project/feature snapshots, handoff notes, recent redacted job/test summaries, MCP development sessions and cooperative resource lease operations are connected to hosted RPCs. No cloud record controls local permission grants, execution or signing. Manual and opt-in bounded background sync, owner usage estimates, explicit retention controls, and time-limited cooperative lease renewal are available. Automatic sync retries with backoff and only sends previously queued metadata. Lease loss stops renewal without automatic reacquisition. Real provider quota alerts and remote feature merge remain unimplemented.
- Browser Lab creates an isolated Playwright Chromium runtime with locally approved test origins and typed scenarios; reports and screenshots are recorded. Third-party requests, redirects, WebSockets and password/file input are intentionally unsupported. Synthetic test data only. Browser runtime and actual native acceptance remain unverified.
- Device Lab includes exact-view smart wait/absence assertions, verified-app foreground assertions and relaunch without clearing data. Native Android runtime acceptance remains required.
- Version 0.4.1 manifests and explicit resource packaging are aligned. The release build script gates on npm typecheck, worker tests, version/resource consistency, native Tauri build, and bundled-worker smoke. The hosted foundation migration filename now matches the existing hosted version without a database mutation.
- Source commits and hosted SQL acceptance are distinct from executable validation. Do not claim a release until the Mac build and runtime checks pass. Existing installed v0.4.0 connection cannot execute the new v0.4.1 tools. Do not use TSKR project recipes to test ADM itself.


Started at verified remote `bbce8cf42918a78ee33f39d47f059c47ab10a446`. Find the latest implementation milestone with `git log -1 --format=%H -- SESSION_STATE.md`.

- Managed Node installs approved checksum-pinned releases into ADM's private data directory, verifies Node, npm and npx, then updates one project's selection if its configuration revision is current. Jobs use the selected Node on PATH and fail preflight when it is missing or invalid. Existing projects without a selection use their previous PATH.
- Desktop access is in **Environment → Project Node.js**. For MCP, enable the separate `install_project_node` grant in local ADM settings, read `get_project_toolchain`, then queue the exact version and current revision with approval. Start a new preflight after success so it snapshots the new selection.
- Current validation covers the Linux x64 Node 22.23.5 official archive, npm/npx version verification, project isolation, archive containment, and managed PATH through the MCP job path. The live v0.4.0 MCP connector listed both TSKR projects. Its Mac requires the consolidated update to expose the new tools.
- Android SDK discovery and installation run in the existing worker. The stable catalog is filtered to compatible images and exact project SDK components. Installation requires a separate grant, checks the configured SDK and revision, verifies files, preserves existing AVDs, and leaves SDK license acceptance to the local operator. Provisioning answers the custom-hardware prompt with the default profile.
- **Environment → Android SDK** refreshes and installs packages, then **Device Lab** provisions a pair from an installed image. MCP order is `refresh_android_sdk` → successful job → `get_android_sdk` → `install_android_sdk` with the revision and approval → `provision_emulators`. Worker integration checks exercised this sequence through a fixture SDK manager; the Linux workspace has no Android SDK or KVM.
- Project input manifests report required names and whether ADM finds a local environment value, selected dotenv value, or registered credential. An explicit grant and approval allow changes only to locally declared public options. The current revision guards edits and one-step restore. The previous values and 20 audit receipts stay in SQLite. A desktop edit opened before a remote change must be reloaded before saving.
- Set the field in **Projects → Pipeline → Public inputs and approved options for MCP**, for example `{"BACKEND_URL":["https://staging.example.com"]}`. Use `get_project_environment` and `update_project_environment`. The status is an input availability check. Use actual preflight and a test build to validate the source's backend contract.
- Development Files prepares a separate checkout at a pinned Git commit. It survives repeated preparation, retains local edits, and leaves the build checkout and origin source unchanged. Approve specific relative files or folder prefixes in **Projects → General**. Desktop and MCP can list, open, create, and revision-check UTF-8 edits. The MCP file grants are separate. Hidden paths, symlinks, external hard links, and detected credential material stay outside file access.
- Integration validation used a real local Git repository and worker. It verified pinned initialization, filtered listing and pagination, rejection of linked and sensitive paths, successful create and compare-and-replace, and preservation of the edited copy on a second preparation.
- Saved file diffs compare with the pinned base through the same read grant. The desktop renders a bounded unified diff and MCP returns the patch, base SHA, current checksum, and truncation status. Real Git fixtures cover both changed tracked files and added files.
- Terminal runs locally approved named recipes in a real PTY within the independent checkout. The existing worker owns live processes, time limits, cancellation, and receipts. Sessions reopen with saved, redacted log pages. Known prompts accept only locally enabled Enter, Yes, or No actions. Terminal jobs use a separate home and do not load Keychain or dotenv values.
- Configure recipes in **Projects → Pipeline**, for example `{"typecheck":{"argv":["npm","run","typecheck"],"timeout":180}}`. Use the Terminal page or `start_project_terminal`, `read_project_terminal`, and `send_project_terminal_input`. The single worker runs one live job at a time and interrupted PTY jobs require a new start. Keep recipe commands and repository code trusted.
- MCP `wait_for_project_job` waits up to 20 seconds for a final state or literal redacted log match and can return a bounded log page. `queue_project_checks` accepts ordered preflight, test, and local-build stages at one exact SHA. It checks every stage's existing grant. Follow-up jobs run only after success, and `get_project_check_batch` returns durable receipts. A failed or cancelled stage skips its dependents. Start a new chain to rerun it.
- TSKR signing/backend preflight and paired devices still require actual Mac acceptance. Continue with the consolidated v0.4.1 release procedure, then extended lab and infrastructure requirements.

## Prior implementation

Baseline `9a5e3816f5dfdc08ae40a47433ab96e5d7291fb8`. This document belongs to the implementation commit on `main`.

## Implemented

- Tauri v2 and React share the Python worker's SQLite state with a stdio MCP bridge. One file-locked worker owns fetch, test, build, and release execution. Project snapshots, exact Git SHAs, commit dedupe, cancellation, timeouts, retries, recovery, logs, and artifacts are durable. The worker uses isolated checkouts and reuses dependency caches.
- Desktop includes a first-project flow, project editor, dashboard, queue, live logs, history, artifacts, OTA history and recovery, Credentials, diagnostics, and settings. Closing the window hides it. The menu and launch agent control the worker. macOS Keychain keeps secrets separate from configuration and the worker redacts logged values.
- Android uses the local project Gradle wrapper or configured command. The APK/AAB gate verifies package and certificate identity and checks version-code monotonicity. Maestro can start an AVD, install an APK, run flows, and persist reports/screenshots. GitHub draft release upload is optional and requires explicit approval.
- Expo Android OTA checks the actual APK pulled from the baseline device, matches its signed native fingerprint and release identity against the candidate, and verifies the live EAS channel mapping. The reviewed EAS CLI runtime guard can stop group creation on mismatch. Releases keep a unique marker and receipt, support staged rollout, prior-group rollback, and reconciliation. Automatic OTA starts disabled. Incompatible automatic updates route to an APK build.
- TSKR Android and Admin templates use the existing repositories and configured mobile project identity. The Admin recipe uses `react-admin`. No TSKR credentials, backend, application configuration, or Expo release was changed.
- macOS application and disk-image bundle configuration, icons, and dependencies are documented. Native iOS uses a configured command and has no dedicated device or signing verification engine. Other non-Android adapters use configured project tools.

## Validation

- `npm run build` passed TypeScript checking and Vite production bundling. The Chromium smoke used the built UI with the actual local worker via a test transport. It created a project, ran a local build, and opened its logs, history, artifact, and diagnostics.
- `python3 -m unittest discover -s worker/tests -v` passed eight tests covering exact Git pinning, automatic commit dedupe, invalid release authorization, timeout and retry, cancellation, crash recovery, test short-circuit, and release identity parsing.
- Stdio MCP smoke verified 13 tools, denied a write without the correct grant, and performed an actual branch fetch with a matching project grant.
- `cargo fmt --check`, Python compilation, JavaScript guard syntax, and `git diff --check` passed. `cargo check` stopped in Linux dependencies because GLib/GObject development metadata was unavailable. Native application compilation remains unverified here.

## Remaining

- Build, launch, and package on macOS to validate the Tauri app, Keychain, launchd, tray, and installer. No `.app` or `.dmg` was generated on the Linux host.
- Enter TSKR's verified production package, version code and existing signing identity. Configure private repository access and existing release inputs locally. Run a signed APK/AAB build, Maestro, and physical-device acceptance with the approved binary.
- Live EAS publication, rollout, rollback, reconciliation, and GitHub draft distribution require separately authorized compatible credentials and targets. Those external mutations were left untouched in development. Android OTA currently requires Expo fingerprint policy, an ADB-read APK with an embedded fingerprint, EAS CLI `27.11.0`, a simple live channel mapping, and a standard unsigned Expo update manifest.

### Final enforcement and capacity increment

- Protected paths are compared against a locally pinned Git baseline for build/test/preflight/OTA; terminal recipes are refused with protected paths. External GitHub writes cannot be prevented by local ADM.
- Explicit local merge of remote feature metadata is revision-checked, never imports locks, and rejects overwriting protected local contracts.
- Optional workspace:main lease policy verifies the exact active lease UUID/fence and server holder before managed file writes. Other GitHub clients are not covered; terminal recipes are blocked under coordination policy. Local settings retain control even when signed out.
- Browser Lab supports approved origins and synthetic OAuth authorization-code/S256 PKCE test scenarios with bounded redirects and clean return assertions. Real-provider Google/Apple login, MFA and CAPTCHA remain manual. Device Lab supports verified snapshot tap plus recapture and an explicitly authorized 60-second local scrcpy video viewer; no remote continuous video feed.
- Authenticated aggregate database-capacity telemetry, configurable MB threshold and 70/85/95 percent local warnings; daily best-effort check when automatic sync is enabled. Separate local Supabase Management API reader for the dedicated ADM organization's plan and feature entitlements, scoped PAT in Keychain, official billing/usage links, and explicit operator-entered billing-period usage/quotas with warnings and stale-date detection. The public documented API does not expose complete billing-cycle usage; no invented endpoint, no automatic billing fetch, and no invoice predictions.
- Source verification only. No native build, executed full regression suite, signed installer or 71-tool runtime acceptance yet. Existing local MCP is v0.4.0 with only TSKR projects; do not use those projects to build ADM. The repository's local release script is the consolidated test/build entrypoint.

### Provider integrations

- Local ADM Cloud account sign-in is required to access the local provider reader. Create a scoped PAT in Supabase Dashboard limited to the dedicated ADM organization, Organization Settings: Read. Enter it only in ADM; never place it in Git, chat, project environment, or cloud metadata. Only documented GET organization and GET entitlements requests are used. Manual refresh; no token exposed via MCP. Disconnect removes the local token, not the upstream token; revoke it in Supabase when appropriate.
- Actual provider billing-cycle usage is available in the official Supabase dashboard. Copy matching scope, period, units and quota into the reviewed usage record; thresholds reflect those values, not entitlement values or database size. No automatic billing retrieval without a documented supported API.
- New source tests and bundle resources are present. Execute the consolidated regression/build on macOS before release; actual scrcpy, controlled OAuth provider, scoped PAT and billing workflow remain unverified at runtime.

### Remaining integrations increment

- Remote dedicated emulator preview: new explicit view_device_live_frames MCP permission and locally approved bounded preview jobs. Newest frame is available while running, not an encoded H.264/video transport. Local scrcpy video remains separate.
- Actual Google/Apple sign-in acceptance: dedicated local headed browser and automated return/marker assertions; manual test-account credential/MFA entry. No credentials or provider pages collected. Synthetic PKCE/state regression remains the unattended path.
- Billing: official organization plan and entitlements reader and reviewed dashboard usage record remain supported. No documented complete billing-cycle Management API feed verified; automated retrieval remains unsupported. Do not invent a billing endpoint or use internal dashboard credentials.
- New source changes require consolidated macOS validation; no new installer or runtime acceptance claim.

### Continuous video and retained OAuth increment

- Dedicated actual-provider browser profiles are locally enrolled and scoped by project/provider, with seven-day authorization, local clearing and headless verification. Provider expiry and security challenges require operator reauthentication. Browser sessions remain local.
- Continuous Android H.264 capture → FFmpeg MJPEG HTTP stream, independently supervised Client and Tasker channels, embedded desktop views, bounded reconnect and typed input, loopback-only capability URL and separate MCP operation. Source implementation, not native runtime validation. Remote video requires a separately authorized tunnel; no public relay or transport of video bytes through MCP. Install FFmpeg locally. Existing snapshot polling and scrcpy remain available.
- Billing integration unchanged. Consolidated macOS build and signed installer pending; current connected v0.4.0 cannot exercise new tools. Do not use TSKR jobs to build ADM.

### Release-candidate hardening

- Per-role continuous encoder watchdog and independent reconnect, bounded stream authorization heartbeat, separate asynchronous input processing, modern APK path/hash verification and fallback pull. Added paired transport, revocation and parser fixture tests; these require execution on the checked-out repository.
- Retained OAuth profiles expose last check and reauthentication-required state, explicit local reauthentication, and immutable enrolled read-only authenticated page checks. Failed authentication does not extend the seven-day local authorization. No real provider credentials automated. Added input validation fixtures and bundled smoke checks for disabled video/profile defaults and new grants.

### Focused transport verification

- Linux source-excerpt fixture checks (Python 3.13.5, FFmpeg 7.1.5): four passed. Real two-second synthetic H.264 input decoded to 24 MJPEG frames with the implementation's FFmpeg arguments; incremental parsing including size rejection, loopback token rejection, simultaneous HTTP viewers and revocation passed. One authenticated-check input-validation fixture passed. Equivalent regression tests are committed. These were isolated source-excerpt tests, not the full repository suite or an actual Android/macOS run.
- Current implementation exposes 75 MCP tools and 39 operation grants. Full Python/TypeScript/Rust validation, actual two-emulator and provider acceptance, signed DMG creation, upgrade and MCP reconnect are still pending on the authorized Mac. Existing live MCP reports installed v0.4.0; no ADM project is available through that connection. The Linux environment cannot fetch the repository via git (GitHub DNS unavailable). No TSKR or Supabase changes in this increment.

### 0.5.14 installation receipt (AI Workspace polish)

- Installed c779469, then repaired the same version at 9b1423e after finding Python startup generated unsigned bytecode in the sealed application resources.
- Repair passed 234 tests (8 skipped), TypeScript/Vite and native build, then worker/MCP health. External strict codesign verification passed after the reconnect; zero .pyc files in the installed worker resources. All five QA emulators remain connected; caffeinate remains active.
- UI regression harness uses a synthetic backend; no real ChatGPT/Claude question or answer was sent. The local owner still needs to select the existing Chrome profile and exact conversation for each project, enable chat sending, and grant the two bridge operations to the appropriate MCP clients. No app or hosted project changes.

### 0.5.15 All projects scope

- Local UI defaults to All projects throughout ADM. AI Workspace shows the combined queue and shares reviewed reviewer settings; Projects → Access shares profiles; Settings → MCP access edits grants once across all configured projects. Mixed saved values are not silently overwritten. Explicit project selection still isolates credentials, chat URLs and sending consent, devices, folders, build actions and releases.
- Atomic bulk AI settings and access-profile saves require local confirmation, the complete current project set and exact revisions. No remote wildcard/MCP grants or automatic authorization paths were introduced. New projects are not automatically granted sensitive permissions.
- Focused backend tests pass; both headless UI suites pass, including common saves, preserved distinct conversations, mixed grants, cancellation, responsive layout. Production frontend builds cleanly. Tests operate only on synthetic state.
