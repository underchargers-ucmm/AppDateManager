# Smart permissions

Grants under **Settings → MCP access** remain the base. Rules under **Settings → Approvals** decide when a granted call may run. Upgrading adds no rules, so existing grants behave as before.

| Mode | Effect |
| --- | --- |
| Allow | Runs without asking. Needs one project and one operation. |
| Ask me | Holds the call until the owner decides on the Mac or the paired phone. |
| Ask me on this Mac | Holds the call. The phone gets a notice without details. |
| Deny | Refuses the call. Deny always wins. |

A rule can be limited by project, agent connection, operation, environment, resource and expiry. A resource is an exact value or a folder ending in `/**`. Commands match only exactly. After Deny, the most specific rule applies; a tie goes to the stricter mode.

## Requests

- A held call stores the tool, exact arguments and a digest. **Allow once** is used up by one identical call from the same agent within an hour. Changed arguments make a new request.
- `request_permission` asks for an operation the project does not grant. The owner can allow it for the session or the project, or reject it.
- Allow for this session ends with that MCP connection, or after 12 hours. One tunnel connection can serve several chats.
- Requests expire after 24 hours. Changing the project's access profile withdraws open requests and the allow rules made under the old profile. Unchecking a grant removes its allow rules.
- A value that looks secret is hidden. A request with a hidden or very long value can only be allowed once, on the Mac.
- Releases, OTA and rollout keep their own exact approval. No rule can allow them.
- The receipt says whether the call returned. For a queued job, check the job for its result.

## Approve from your phone

1. Create a bot with @BotFather and paste the token under **Settings → Approvals**. It is stored in macOS Keychain.
2. Send the pairing code to the bot from your own Telegram account within 10 minutes.

The worker calls Telegram. Nothing listens for incoming connections. ADM accepts a decision only from the paired account, in the private chat, on the message it sent for that request. New access to Terminal, host files, ADM maintenance and credentials stays on the Mac. Telegram bot chats are not end-to-end encrypted.

## Limits

- **An agent with `host_terminal` runs as your macOS user.** It could call ADM's local interface or edit its database, and so approve its own requests. Set `host_terminal` to Ask me if you rely on these rules. A separate macOS account or Touch ID would be needed to close this.
- The agent is identified by its saved MCP profile. The client name is what the client claims. ChatGPT and Claude need separate profiles to have separate rules.
- A resource rule covers the tool it names. A shell command can still reach the same folder.
- ADM cannot turn off confirmations that ChatGPT, Claude, macOS or a provider shows.
- **ADM 0.5.21 ignores these rules.** After a rollback, Ask and Deny stop applying and the saved grants decide alone. Uncheck any grant that must stay blocked before rolling back.
