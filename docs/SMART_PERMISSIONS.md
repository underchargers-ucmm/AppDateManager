# Smart permissions

Grants under **Settings → MCP access** remain the base. Rules under **AI Workspace → Approvals** decide when a granted call may run. Upgrading adds no rules. One thing changes on purpose: a saved grant for the host terminal, host files or registering projects now lets an agent ask, where before it ran directly.

| Mode | Effect |
| --- | --- |
| Allow | Runs without asking. Needs one project and one operation. Host access also needs an end time within 24 hours. |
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

## Two terminals

| | Agent terminal (`dev_run`, `dev_job_start`) | Host terminal (`host_run`, `host_shell`, `native_terminal`) |
| --- | --- | --- |
| Approval | None. You set the boundaries once per project. | One call, or one hour. No permanent permission can be saved. |
| Reach | The folders, commands and network you chose. | Anything your macOS user can reach, except the protected places below. |
| Enforced by | macOS Seatbelt, denied by default. | macOS Seatbelt, protected places denied. |
| Record | Host audit log and the durable job. | Host audit log, the request and its receipt. |

A window belongs to one agent connection. Shells and jobs started inside it end with it. Host file changes and registering a project follow the same rule. Installing, repairing or rolling back ADM asks for that exact action, unless Trusted Agent Mode is on.

**Protected places.** Agent-started commands cannot reach ADM's database, approvals, audit log and backups, the ADM app, the login Keychain, login items, shell startup files, Git and npm settings in your home folder, Homebrew and SDK programs, or Git hooks and config in ADM's checkouts. They cannot use `launchctl`, `open`, `osascript`, `security`, `sudo` or `crontab`, and the scoped terminal cannot either. They cannot connect to other programs' Unix sockets (Docker, tmux, Watchman, an editor), and Gradle uses its own background process instead of one started outside. Project scripts cannot use simulators; a command you approve for the host terminal can. Project scripts run by ADM's own tests and builds have the same limits, because an agent can write those scripts.

**ADM tests this on your Mac.** Before first use, and after each macOS or ADM update, it runs real escape attempts in throwaway folders. One pass leaves out the list of blocked programs and checks only what changed outside, so the result does not depend on that list. If one works, agent commands are refused and AI Workspace → Approvals names it.

## Trusted Agent Mode

One switch, called Approve all before 0.9.0, in **AI Workspace** and in **Settings → AI access**. Only the owner turns it on or off, in ADM. It has no end time, and it stays on after a restart and an update.

| While it is on | |
| --- | --- |
| Runs without asking | Everything else an agent may do in the projects its connection has: commands, files, builds, tests, devices, browser, pushes, deploys, live databases, sudo, routine settings and updates of ADM. A release too, but only where the owner gave that connection the release grant: the mode does not give it |
| Still asks the owner | A payment that ADM recognizes, and any setting that would give an agent more access than it has |
| Never possible for an agent | Turning the mode on, choosing its folders, answering its own request, reading the Keychain or passwords saved in Chrome, changing ADM's records |
| Still refused | Whatever a Deny rule names |

**Payments are recognized, not guaranteed.** ADM looks for words such as buy, upgrade, billing or checkout in Chrome steps, and for Stripe commands. A payment behind other words, or inside a script, is not seen.

**Records.** What ran because of the mode is recorded as run by the agent under Trusted Agent Mode. It is never written as an approval by the owner.

**Stopping.** Turning the switch off ends it for the next call and cancels what still waits because of it. The owner can also take one device back, stop a job, or close a terminal, while the mode stays on.

**Folders.** The owner opens two lists of folders for agents. Neither list is needed for normal work inside a project.

- *Folders agents may clean up*: `clean_up` may delete what is inside, to the Trash or for good. The folder itself stays. Tool caches, older builds and work folders of ended chats need no entry, but caches are left alone while a build runs. Key files, sign-in files and unsaved Git work always stay. A link is removed as a link, never what it points to. Each cleanup leaves one receipt with the sizes, what was kept and why, and the free space before and after.
- *Folders with projects*: `register_project` and `manage_project` may take a local source only from inside these. A GitHub address needs none.

**Projects.** An agent may edit names, branches, commands and similar fields, and archive any project of its connection. It may remove only a project that an agent registered. A project with releases, saved credentials or unsaved work can only be archived. In a project with saved credentials, only the owner changes the commands and the environment. Removing puts ADM's copies and records in the Trash and never touches the source.

## Agents can propose terminal boundaries

With `request_adm_settings_change` and the category `agent_terminal`, an agent proposes folders, commands and network for one project. ADM reads which repository each folder is. A folder of another project is refused for everyone, and an agent can only name checkouts of its own project. The proposal shows the repository beside each folder. It is approved on the Mac, never in a chat or on a phone.

Leave the command list empty in most cases. With a list, only those programs run, so `ls`, `cat` and `grep` stop working too.

## One large build at a time

A queued build, a command that declares `needs_gib`, and a command that starts Xcode, Gradle, Cargo, CocoaPods, Swift, Expo or a local EAS build share one slot across all projects. ADM also looks for such builds that run outside it. Work that has to wait says why and starts by itself. A build older than three hours outside ADM is ignored, so a hung one cannot hold the queue. A build hidden inside a script is seen once it runs, not before.

An approved host command that waits uses up its approved time. It never starts after that. A waiting agent command is dropped when the owner changes that project's boundaries.

## Approve from your phone

Off by default. Requests go to your ADM Cloud account and you decide on your own approval page (`remote/approvals`). The server accepts a decision only from a session that passed a second factor. The Mac's session never has, so an agent with the Mac's cloud token cannot decide, change or replace a request.

It needs three steps that are not done yet: apply `20261223040000_adm_owner_approvals.sql` to the ADM project, add an authenticator app to the ADM Cloud account, and host the approval page. When it is on, agents get the page address with every waiting request, so ChatGPT or Claude can tell you in the chat.

## Approve in Telegram

Optional and off by default. Create a bot with @BotFather, paste its token under **AI Workspace → Approvals**, and send the pairing code within 10 minutes. ADM accepts a decision only from the paired account, in the private chat, on the message it sent for that request. Telegram bot chats are not end-to-end encrypted.

## Rolling back

Versions before 0.5.22 cannot follow these rules, so they must not get the chance to ignore them:

- After an install finishes, 0.5.22 marks its database. Older versions refuse to open it. Replacing the app by hand stops there.
- ADM's own rollback first writes the current limits into the only settings the older version reads. Whatever needs your decision becomes unavailable, development profiles become exact lists, and host access is off. If a tunnel grants operations on its command line that ADM cannot narrow, the rollback stops before changing anything.
- If the rollback fails, the database from just before it is restored with the original access.
- Back on 0.5.22 or later, AI Workspace → Approvals offers **Restore earlier access**.

## Limits

- **iOS builds are not isolated yet.** `pod install` and `xcodebuild` need the Keychain to sign, and Xcode starts its own sandbox. Simulators can also start programs outside the boundary. An agent that can change an iOS project and start its build could reach your macOS user. So every iOS build an agent starts or retries needs your approval of that exact call. No grant, rule or time window covers it, and rolling back to an older version withholds builds for iOS projects.
- Isolation relies on Apple's `sandbox-exec`, which Apple marks as deprecated. A separate macOS user for agents would be stronger, but it needs an administrator and a second toolchain setup.
- Tools that rely on a Unix socket in a shared folder, such as the Nx or Watchman background process, do not work inside these boundaries. The same goes for SSH agents other than the one macOS provides.
- A throwaway test database: run it over TCP, not over a socket. For PostgreSQL: `initdb -D "$TMPDIR/db"`, then `pg_ctl -D "$TMPDIR/db" -o "-p 55432 -h 127.0.0.1 -k ''" start`, and connect with `-h 127.0.0.1 -p 55432`. Choose a free port, and stop the database when the test ends.
- Some project tools write Git settings during install. Husky, for example, cannot register its hooks inside these boundaries.
- The agent is identified by its saved MCP profile. The client name is only what the client claims. ChatGPT and Claude need separate profiles to have separate rules.
- ADM cannot turn off confirmations that ChatGPT, Claude, macOS or a provider shows.
