# Shared tasks for Claude and ChatGPT

**Status, 2026-12-25.** Its tests passed on Linux and on the owner's Mac. Not installed, so not yet used by two AIs at once.

One list of tasks per project, under AI Workspace. Agents read it with `get_project_handoff` and change it with `update_project_tasks`.

- **Tasks:** open, in progress, blocked or done, with a note and the files or folders they change. No files means the whole project.
- **Files:** while an AI holds a task, ADM refuses changes to its files by others. A task for the whole project also closes the agent terminal to others. This happens before an approval is used up.
- **Lead:** only the owner names one, in the window. Then others work only on tasks the lead assigned to them, and change files only within a task they hold.
- **Handover:** passes the task with a note on what is done and what is left. The other AI finds it under `for_you`.
- **Abandoned tasks:** after 4 hours without a sign of the holder, others can take over. The owner can free a task at any time.

**Limits.** Claude and ChatGPT can use the same connection profile, so ADM tells them apart by the name their program gives. That keeps them out of each other's way, but it is not a security boundary: grants, approvals and terminal boundaries are. In terminals, host commands and Git, ADM cannot see which files a command changes.

Code: `worker/adm_team.py`, `src/team.tsx`.
