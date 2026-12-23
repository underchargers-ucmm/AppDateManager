# Making the ADM repository private: impact review

Reviewed 2026-12-23. **Visibility has not been changed.**

## What is public today

- All 159 commits were scanned for private keys, GitHub, Supabase, OpenAI, AWS, Google, Slack and Telegram credentials, and signed tokens. None were found. One Supabase publishable key is present. It is meant to be public and depends on the project's row-level security.
- `SESSION_STATE.md` and `docs/` describe how the Mac is set up: project names, emulator ports, tunnel service names, permission history, known weaknesses, and the ADM Cloud project address. Commit records carry three email addresses.
- Test files contain only made-up credentials and devices.

There are no forks. Copies made while it was public cannot be recalled.

## What changes when it becomes private

| Area | Effect | Before switching |
| --- | --- | --- |
| Update from source | `git fetch` needs a credential. Without one, the update now stops at once with the reason. Before, it could wait for a password. | Run the access check below. |
| Signed updater (Settings → Updates) | `releases/latest/download/latest.json` returns 404 without a GitHub login. The last public release is 0.3.1, so it offers nothing today. | Before the next signed release, choose where to publish it. A separate public repository that holds only signed bundles is the simplest. |
| Recovery and rollback | No effect. They use local backups. | None |
| ADM's own project in ADM | Fetches with the GitHub token assigned to the project. | Confirm a token with read access is assigned. |
| Claude and ChatGPT GitHub access | Each needs access to this private repository. This Claude session has it. | Check ChatGPT's connection. |
| `scripts/bootstrap-0.5.8.sh` | Needs a signed-in Git on a new Mac. | None |
| GitHub Actions | The repository has no workflows. | None |

## Order

1. Install 0.5.22 and run one source update, so its checkout exists.
2. Run the access check: `host_source_access` in ADM. `credential: true` means this Mac can still fetch when the repository is private. The check uses `git push --dry-run` and sends nothing.
3. Change the visibility on GitHub. This is the owner's action.
4. Run the check again, then a repair update. If either fails, set the repository back to public. Nothing on the Mac depends on the switch.
