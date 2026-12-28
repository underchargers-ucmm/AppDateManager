# Changelog

## Next — ADM on Windows (source only, no release)

- ADM can be built as a Windows app with its own installer, projects, records and keys. What works there, and what does not, is in docs/WINDOWS.md.
- An AI's commands and builds are refused on Windows, because nothing there keeps them away from ADM's records and keys yet.
- On a Mac nothing changes.

## 0.9.2 — Device Lab reads screens that never rest (installed on the owner's Mac)

- Android: ADM can read and use a screen with a clock or a countdown. Android's own command waits for a second without any change and gave up after 36 seconds. ADM now uses its own small reader (worker/android). Fields with passwords still stop an agent, and a screen that is really changing is still refused. Each step is also about twice as fast.
- A recording can be stopped on any screen. Before, it could not be stopped while the screen moved or showed something private.
- iPhone simulator: starting it now waits until iOS is up, so the next step no longer fails with "The device did not respond".
- iPhone simulator: right after Home, a touch could still land on the Home screen, because iOS names the closing app for a moment. ADM now waits for that.

## 0.9.1 — Questions, builds and connections that recover (installed on the owner's Mac)

- Questions to ChatGPT: the limit can be up to 2,000 in 24 hours for each project. ADM shows how many are left and when the next place opens. A new limit alone no longer closes open questions.
- A technical question that only mentions production, billing or a migration now goes to ChatGPT, marked as advice that approves nothing. A question that asks to do such a thing still goes only to the owner.
- A question that could not be sent, because ChatGPT was busy or the owner was writing there, is sent when the conversation is free, also after a restart. The owner's text is never touched. What was sent is never sent twice. A late answer still counts. At most 20 questions of a project are open at once.
- After "usage cap reached", the same question can be asked again when there is a place.
- Android: a version code that another commit already used stops the build before the long compilation, with the next free number.
- Disk: ADM says how much space is short, and warns when earlier builds needed more than there is. Cleanup lists older builds by project and leaves Gradle caches alone while a Gradle daemon is still running.
- Terminal: when a new tab is not possible, ADM names the permission that is really missing.
- The handoff shows its age, what finished since, and the installed ADM. When a note names no source, ADM no longer says that it is up to date.
- The audit check says in words that old gaps are not new damage. Settings requests say what happens next.
- Fixed: a test run could replace the file of the login service of the installed ADM. A run with its own data now never touches it.
- Fixed: after a restart of the Mac, the ADM app moved the login service to the first python3 on the Mac. Without the MCP package there, the next update failed its health check and went back.
- Fixed: simulators were also listed as real iPhones. A tunnel with several sessions could not continue after an update.

## 0.9.0 — Trusted Agent Mode (installed on the owner's Mac)

- Approve all is now Trusted Agent Mode: the same one switch, only for the owner. It now also covers asking ChatGPT, opening ADM's own pages, registering a project and routine settings. Payments and more access for an agent still ask. What ran because of it is recorded as run by the agent, not as approved by the owner.
- Terminal: a new tab no longer looks for a window that is gone ("Can't set window id 2072 to 1"). Ended sessions are cleaned up. ADM no longer types into a finished tab whose number macOS gave to a new one. Claude and ChatGPT follow the same rules, and two agents typing at once wait for each other. `exit` in a command no longer ends the tab.
- The project shell runs commands again: before, it took them and never ran them.
- `clean_up`: agents list and delete old builds, caches and what is in the folders the owner opened, to the Trash or for good, with one receipt. Key files and unsaved work always stay.
- `manage_project`: find, check, edit, archive, restore and remove projects. The owner has the same buttons on the page of a project. `register_project` says which field is missing.
- `manage_devices`: see all devices, assign or free them, start and stop simulators and emulators, install and record. A device that another project uses is refused, with the name of that project.
- Agents can open seven of ADM's pages. A picture hides fields, code, chats and live screens. Files, Terminal and Accounts stay with the owner.
- Fixed: an Android emulator started on a very busy Mac could stay "unauthorized" and never become ready.
- Fixed: opening a project shell wrote Python cache files into the installed app, which made its signature invalid. The app itself kept working.
- Fixed: AI access showed "Project not found" when a tunnel still named a project that is no longer in ADM.

## 0.8.7 — Claude stays connected through an update, and unsent text no longer blocks questions

- ChatGPT also writes its answer in its own chat, in one short line, so the owner does not think it stopped.
- ADM removes its own unsent question from ChatGPT's box before it types the next one, only when the text is exactly what ADM typed. Any other text stays, and the question in AI Workspace gets the button **Clear the box and send**.
- Claude and ChatGPT stay connected through an update of ADM. The connection moves to the new version by itself between two calls. The first update after this version is the first one that needs no restart of Claude.

## 0.8.6 — Questions to ChatGPT are sent, not only typed

- A question to ChatGPT was typed but not sent, because ADM gave up 250 ms after typing when ChatGPT redrew its message box. ADM now waits up to 5 seconds until the box holds exactly the question and Send is ready.

## 0.8.5 — Approve all asks before a payment

- Approve all asks before a payment again, by the owner's decision of 2026-12-27: websites in Chrome with words such as buy, upgrade, billing or checkout, and Stripe commands. Everything else still runs without asking.

## 0.8.4 — Approve all means all

- Approve all now covers every request, by the owner's decision of 2026-12-27: also sudo, payments, releases, changes of ADM's settings and updates of ADM itself. A rule that says Deny still wins, and everything stays in the activity record.
- AI Workspace: Clear all chats cancels every waiting request, ends open questions and empties the chats.
- Fixed: two programs could write the same background job's file at once, so a cancel could fail.

## 0.8.3 — ChatGPT's new page (installed on the owner's Mac)

- Adding a Supabase account says which permissions the token needs. New Supabase tokens only do what you tick when you make them.
- Questions to ChatGPT work with its page as changed in December 2026: ADM finds the new message box and buttons and waits while the page loads. It says a question was sent only after ChatGPT took it out of the message box. The new names come from a real test message in the owner's Chrome.

## 0.8.2 — New layout, chats, and websites in your Chrome (installed on the owner's Mac)

- Ten pages instead of seventeen: Dashboard, Projects, Files, Terminal, Browser, AI Workspace, Builds, Testing, Accounts, Settings.
- Dashboard: what waits for you, projects, the folders of the projects by repository owner, the number of built files, recent activity and active jobs.
- Projects: cards with aligned buttons. The name of a project opens one page with its actions, source, accounts, environment and AI access.
- Builds: active and finished jobs, their logs, built files and Expo updates on one page.
- Testing: devices and the latest results come first. Accounts: GitHub, Supabase and other keys. Settings: This Mac and AI access have their own tabs.
- Terminal works like the Mac's own: tabs, a + button and one terminal, for the whole Mac and without choosing a project. Your own tabs are always on and no AI sees them. Tabs and running commands of Claude and ChatGPT are there with their name. Right-click for saved commands (the former recipes) and recent ones.
- Settings, AI access, opens the terminal to Claude and ChatGPT together, also while the tunnel runs. They can then read every file, also .env and key files. The Keychain, browser passwords, mail and ADM's own records stay closed, key files cannot be changed, and deleting outside a project, sudo, pushes to main and releases still ask. An update does not turn this on: until you press Allow both, it stays Claude only, without key files.
- Files shows the project's real folder on this Mac, like the Finder: open, change, save, rename, new file or folder, and the Trash. Files that can hold passwords or keys are listed and never opened. A project without a folder can be downloaded with one button. No AI tool leads to this page.
- AI Workspace is a chat for each project, like a messenger: Claude's questions with their choices, the answers and approvals, with Approve all above it. Setup has one switch for ChatGPT's answers and the permission rules.
- ADM asks ChatGPT by itself. A question goes to the project's conversation in a short message, ChatGPT answers with a code, and Claude waits for the answer in ADM. The owner's own answer to the same question is used again for 30 days. What only the owner can decide is never sent and still waits for him.
- Browser has a card for each profile of the owner's Chrome, with checkboxes for the websites Claude and ChatGPT may use there: GitHub, Supabase, ChatGPT, Claude, or one he adds. They read pages with his sign-in through ADM's own extension, in tabs ADM opened. A change shows him its exact steps first, unless Approve all is on. Sign-in, token and card pages stay closed, and payments always ask. ADM's test browser is the second tab.
- Protected features (the former Regression Guard) says in one line whether something that must keep working has changed, shows the changes, and asks three questions for a new feature.
- Gone from the app: long tasks, Web Lab and Browser Lab. Their worker code and AI tools are still there.
- Always allow moved to the page of each project, and for all projects to Settings, AI access. The switches themselves did not change.

## 0.8.1 — Questions and approvals in one place (installed on the owner's Mac)

- Approvals moved from Settings to AI Workspace, next to Claude's questions.
- Claude's questions have choices. The owner answers with one click or in his own words, also from the page of all projects and also before ChatGPT has answered.
- Approve all: one switch, on until the owner turns it off. No agent asks then, also not ChatGPT, and also not for pushing to main, deploying or live databases. ADM still asks for sudo, store releases, payments and its own updates, and a Deny rule still holds.
- Supabase accounts, next to them: paste one access token for each account and choose one for each project. Supabase commands of a project use its account. Build scripts and exported environment files never get these logins.
- Your Chrome, on the Browser page: open a real Chrome window in any of your own profiles, choose the profile of each project, or make a new one. ADM reads only the names of the profiles.
- GitHub accounts, under Key Manager: sign in to any number of accounts on GitHub's own page and choose one for each project. Fetches, builds, pushes and gh commands of a project use its account, also when Claude runs them and also when the repository has an SSH address. ADM shows which account can open which repository, and stops when a login belongs to another account. The Mac's own gh login stays as it is.
- ADM's own Chrome extension types a prepared question into the one ChatGPT conversation the owner chose. It works in the owner's normal Chrome, only on chatgpt.com, and reads nothing from the page. Without it ADM uses AppleScript as before.

## 0.8.0 — Always allow, and long tasks from every Claude chat (installed on the owner's Mac)

- Always allow: one switch per project, or one click for all, under Tasks, Setup. Every Claude chat then does normal development there without asking. It has no end date and depends on nothing that expires: not on an approval, a session, a version or the full terminal. Only the owner turns it off.
- It still asks for pushing to main, deploying, live databases, store releases, sudo, spending and deleting outside the project, in one request with the reason.
- Syncing from GitHub or a bundle keeps uncommitted work. A conflict stops only that sync, and nothing changes.
- The tunnel and other programs never get it, by macOS signature. It keeps working while the tunnel runs.
- One unclear look at who is behind a connection no longer makes that chat ask until Claude restarts. ADM looks again at the next call.
- Setup says where to turn on ADM's access to this Mac, and Always allow waits for it instead of failing. Both Stop buttons of a task ask first.
- A number in a folder's name is no longer taken for a simulator, so two chats no longer wait for a device that does not exist.
- An update waits up to 10 seconds for the restarted tunnel. It looked once, too early, and put the old version back.

- Tasks: the owner starts a long task in ADM, for one project and for a time he chooses. Any Claude chat then works on it without approvals. Several tasks run at the same time. The full terminal goes off for a task when it ends, is stopped, or its time is over, and stays on for the others.
- Every chat of the Claude app can use all of ADM. What the owner allows holds for all of them. ADM gives each chat a code by itself, so it can tell them apart.
- A device, browser profile, terminal tab or folder belongs to one chat or task at a time. Another waits up to 20 seconds, then hears who has it and what is free. In the full terminal macOS keeps a command from changing a folder that another chat uses.
- In use now, under Tasks: which chat or task uses what, with a stop button for each.
- A slow tool call no longer holds up the other chats of the same connection.
- Only the Claude app gets this, by its macOS signature. ChatGPT, other programs and other projects keep their ordinary rules.
- What ADM does not allow is refused at once and goes into the report: sudo, releases, pushes to main, online databases, deleting outside the project.
- Every step is saved in ADM. When a chat stops, "continue" and the name of the project in any Claude chat goes on from there. When the time is over the task pauses and its files stay.
- Setup page: every permission, login and tool that tasks need, with its status and a button. READY needs a rehearsal without a question from macOS. Claude can read the page and propose answers, which the owner approves.
- After a task, ADM deletes what the task made: its temporary files, videos, builds, and the emulators with its number. The report and pictures of failures stay, and so does work that is saved nowhere else.
- No new build starts with less than 15 GB of free space.
- Free up space: lists older ADM backups and all but the newest two builds per app. Only the owner's yes to that exact list deletes them.
- Each project has its own GitHub and Supabase login for terminal commands. The wrong account stops the command. Tasks never see a login: ADM pushes their adm/ branches.
- The owner names the websites that tasks may use, per project.
- Optional and off: Autopilot, where ADM runs Claude Code itself with the owner's Claude plan. ADM installs and works fully without it.
- The build signs ADM, so macOS keeps its privacy choices from this version on.

## 0.7.0 — Full terminal (in development, not installed)

- Full terminal: Claude can run any command in any folder without an approval for each one. Only the owner turns it on, in Terminal → Full terminal. ChatGPT and unknown programs are refused by their macOS signature.
- The full terminal and the tunnel to ChatGPT are never on together. Turning one on turns the other off, also after a restart.
- Deleting, moving and replacing files works in the project's folders, temporary folders and tool caches. Anywhere else the owner first sees the path, the size and what is lost.
- Unsaved Git work is copied into ADM before each command, and commands that would discard it are refused.
- Tabs keep their folder and log after a restart. Marked commands start again one at a time. Emulators wait for 15 GB of free disk space.
- ADM is signed with the owner's Apple certificate when there is one, so macOS can keep its privacy choices after an update.

## 0.6.0 — Control Center Phase 2 (candidate)

- Live screens in Device Lab: see and use iPhone simulators, Android emulators and phones inside ADM, with rotation, recording and app logs.
- Browser: a Chrome profile per project inside ADM, with tabs, console, network and elements. Signing in happens in an ordinary Chrome window that ADM and agents are disconnected from.
- Agents use devices and the browser only after the owner grants it and hands over control. They stop on password fields, sign-in pages and CAPTCHAs.
- One large build at a time across all projects. Waiting work says why and starts by itself. ADM recognizes builds nobody declared, also outside ADM.
- Agents can propose terminal boundaries for one project. ADM checks the repository, and the owner approves on the Mac.
- A page change an agent starts waits for the owner, whatever the button is called. So do live connections (WebSocket) and page addresses that can change something.
- QA scenarios: record what you or an agent does in the browser or on a device, add checks, replay, and see pictures, the failed step, logs and requests.
- Shared tasks for Claude and ChatGPT: name a lead, take tasks with their files, hand over. ADM stops an AI from changing files another one has taken.
- Agents learn when text they typed on Android did not arrive, and a moving screen is read again instead of refused.
- All native checks passed on the owner's Mac on Dec 26. Results and open points: docs/DEVICE_LAB_UNIFIED.md and docs/ADM_BROWSER_WORKSPACE.md.

## 0.5.22 — Control Center Phase 1 (candidate)

- **Changed on purpose:** a grant for the host terminal, host files or registering projects now lets an agent ask. The owner allows one call or one hour. Installing or rolling back ADM always asks.
- Agent terminal: routine development commands run without approval inside folders, commands and network the owner sets per project, enforced by macOS.
- Commands and project scripts started by agents cannot reach ADM's records, the Keychain, login items or installed tools. ADM proves this with escape tests before use. iOS builds are not isolated yet, so each one an agent starts or retries needs the owner's approval.
- Rolling back to a version without these rules keeps the restrictions, and older versions refuse the newer database.
- Owner approval on another device through ADM Cloud with a second factor. Off by default; the server part is not installed.
- Project handoff, resume and awareness of other active sessions.
- Large commands can reserve disk space, so queued builds wait.
- Protected folders are recognized by identity. Before, a different spelling such as `~/library` passed the check on macOS.
- Source updates fail at once when Git has no access.
- Folder access survives a Mac restart, and files removed through ADM can still be restored after one. macOS renumbers disks on restart, and ADM took that for a different folder. Folders enrolled in 0.5.21 or earlier need one last re-enrollment.
- Health names the audit records behind a warning, without their content.
- Git, curl and pip work over HTTPS in the agent terminal. Its private-file rule also hid the public list of certificate authorities.
- Git, make and clang from Apple run in the agent terminal, also when only listed commands may run.
- Git gives up after two minutes without a byte and retries, and a good poll clears an earlier source error.
- A status check can no longer stop a worker or upgrade that starts at the same moment.
- ADM recognizes the Homebrew tunnel again after Homebrew renamed its services, so updates restart it with the new version.

- Permission rules: allow, ask, ask on this Mac, or deny, by project, agent, operation, environment, resource and expiry. Existing grants are unchanged and no rule is added on upgrade.
- An approval covers one exact call and is used once. Agents can request a missing operation; only the owner decides.
- Optional approval from a paired private Telegram chat. Off by default.
- Tools that only read are marked read-only, so clients that honor the hint stop asking for each status call. Refresh the ChatGPT connection to pick this up.
- Health explains audit gaps and the login service. Restart worker reloads an enabled login service.
- Builds wait for the project's minimum free storage and start by themselves. Settings → Resources shows disk, memory, waiting work and storage by type.

## 0.5.21 — repository replacement review, routing diagnostics and a tighter workspace

- Local Git projects can recover from a changed repository identity in Projects. Review repository replacement compares the live repository with the accepted import. The owner approves that exact comparison locally, and ADM then runs the normal refresh. New commits, another swap or a configuration change after the review stop the approval. Unrelated history is refused.
- Local Git identity uses the folder's creation time and inode instead of the volume number, which macOS changes on restart. Earlier receipts must still match exactly, or the owner reviews them once.
- AI Workspace can test the route without sending a message, says why a question was not routed, and lets the owner share one conversation between projects by choice.
- Projects shows revision, source and build state, one blocker with one action, and grouped actions. Paths, full revisions and history are under Source details. Dashboard lists what needs the owner.
- The project editor has an Environment section, follows the visible section, hides unselected platforms and points to the invalid field.


- Route owner-only questions, including paid-build overage, to the exact already-authorized project chat as bounded notifications. Record send-only receipts, preserve genuine owner/provider confirmation, refuse AI decisions on owner questions, and continue independent QA. No new grants or automatic approvals.

## 0.5.20

- Restricted fallback for chat clients without form elicitation: separate locally granted Apply reviewed routine settings operation, exact digest-bound execution and receipts labeled delegated MCP. Excluded from automatic Full Development/Routine grants, revocable and required on every affected project. No new grants/security changes, credentials, release approvals or independent human identity claims.

## 0.5.19

- Native MCP form elicitation for bounded, already-authorized routine settings reviews. Exact diff, explicit decision, atomic shared/project application and durable receipt. Unsupported clients defer. Privilege increases, security/identity configuration and release approvals remain independently local; form replies are not cryptographic human identity proof.

## 0.5.17

- One local QA session setup in All Projects → AI Workspace. Assign distinct existing ChatGPT conversations and consent to the four exact advisory operations together for selected, already enrolled projects. One transaction, stale/duplicate checks, preserved shared defaults and unrelated permissions. Reuse each conversation throughout QA; no inference while idle.

## 0.5.16

- Persistent All projects defaults for AI reviewer settings, development access and MCP permissions. Save all preserves individual project overrides; Use shared settings removes an exception. Shared saves are revision-checked and limited to reviewed project scope. Project-specific chat destinations and send consent remain independent.

## 0.5.15

- Default workspace scope is All projects, without silently picking the first project. AI Workspace combines decision queues and edits shared reviewer settings; MCP access and project profiles have an All projects editor with mixed-state grants and a single reviewed save. Chat destinations, send consent, environment credentials, file roots and device/build operations remain project-specific. Existing grants are unchanged until saved.

## 0.5.14

- AI Workspace: responsive decision inbox, grouped local setup, clear states and filters, full-width inputs, draft-safe refresh and visible save/error feedback.
- Direct existing-ChatGPT-conversation decision bridge, local exact-chat assignment and opt-in scoped prompt sending, independently granted MCP response tool, durable advisory receipts and owner-only deferral. No CLI inference in chat mode. Native installation and live browser acceptance require separate owner review.

## 0.5.8

- Crash-safe self-update: fsynced install journal, atomic APFS bundle swap, retained verified backup, a standalone recovery watchdog LaunchAgent, database restore when a new version changed the schema, start/run locks with stale-lock handling, fault-injection tests.
- Honest connection health: local worker, MCP initialized (real stdio handshake), tunnel service, and remote verified / not yet verified are reported separately.
- Native Terminal.app sessions for AI commands (Visible by default, Background available): real output and exit status, input, Ctrl+C, owner takeover, rename, resize, focus, screenshot, safe close, revocation.
- Security: hash-chained, rotating, redacted host audit log; `NAME=value` secret redaction; legacy `--project` tunnels get revocable per-project registration scope; emergency stop.
- UI: Owner host access panel with Terminal preference and sessions, ADM maintenance (update, repair, roll back, recover, health, live log), registration revoke and emergency stop; grouped permission grants with counts and per-group Select all/Clear all; one scrolling project editor with a sticky Save/Cancel footer; Remote UI usable from All Projects (only for connections authorized on every project); segmented controls replace the tunnel-profile, access-profile and history-filter dropdowns.
- One-time bootstrap from 0.5.6: `scripts/bootstrap-0.5.8.sh <sha>`, pinned to an exact main commit with tool, disk, Python and repository integrity checks. Self-updates accept `commit=` and are ad-hoc signed (`signingIdentity: "-"`) so `codesign --verify` is deterministic.
- Installation fixes: the bootstrap's Python discovery no longer reads a missing LaunchAgent (PlistBuddy's error text ended up in the path); it supports `ADM_PYTHON` and `~/.venvs/adm-qa`. Visible Terminal sessions start macOS `script` with `-t 0` (the default 30 s log flush prevented readiness detection). Tests and isolated runs can no longer open real Terminal.app windows.
- Unsaved project edits: leaving the editor asks Save / Discard / Continue editing; failed saves keep the draft.
- Adaptive window: the editor's fields scroll inside the form above a fixed Save/Cancel footer (no offsets); field grids, permission grids, logs and device previews use the available width and height; the sidebar collapses to an icon rail and remembers it; the native window remembers size, position and zoom (tauri-plugin-window-state) and is not restored onto a disconnected display.

[Owner Host Access](docs/OWNER_HOST_ACCESS.md) · [Native acceptance](docs/NATIVE_ACCEPTANCE_0_5_8.md)

## 0.5.7

- Owner Host Access: one local switch lets authorized MCP connections manage host files (binary, large, resumable, archives), run shell commands and durable background jobs, and use a persistent host PTY.
- ADM self-maintenance: health diagnostics, worker/tunnel/app restarts, and a supervised fetch → test → build → verify → install → health → automatic rollback from source.
- Remote project registration; new projects inherit the owner's default profile and the caller's MCP grants.
- Full Development Access adds host_files, host_terminal, register_project and maintain_adm (effective only while Owner Host Access is on).

[Owner Host Access](docs/OWNER_HOST_ACCESS.md)

## 0.5.6

- Enroll and build from Remote Git, Local Git, Git Bundle, Local Folder, and ZIP Archive sources.
- Verify local source updates, browse retained revisions, and approve an exact revision for execution.
- Track source and build provenance in artifact records.
- Show enrollment progress and errors, and capture Projects evidence through the scoped Desktop UI Bridge.
- Retain existing project records, SQLite schema 3, MCP protocol 6, and the signed desktop release workflow.

[0.5.6 release and installation instructions](docs/RELEASE_0_5_6.md) · [0.5.5 release notes](docs/RELEASE_0_5_5.md)
