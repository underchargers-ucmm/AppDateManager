# ADM permission review after updates

Settings → MCP permissions retains the existing local profile and scoped grants. New tool names are compared with the last reviewed operation catalog; they are not granted automatically. Choose **Select all permissions** for one project, selected projects or all configured projects to include every available operation, including development and separately authorized grants. Confirm the selection, review the draft, and Save reviewed grants. Routine-only selection and individual checkboxes remain available. The screen distinguishes explicitly selected grants from effective saved access; Read Only and Standard Development profiles still restrict effective permissions. Existing action-level approvals are unchanged. Restart the tunnel after a new bundle installs to register new tool definitions. get_adm_capabilities reports the available catalog and missing scoped grants. No remote permission-grant tool is added.

Browser Lab, cloud sync and multi-agent desktop tools must register actual scoped permissions when implemented. Do not add placeholder grants or use cloud sync to modify local authorization. The local user retains authority over permissions, signing, credentials and production operations.


## Project profiles and migration

Project Access is stored locally. Existing tunnel project scopes and explicit grants survive the SQLite migration. Read Only permits scoped reads. Standard Development covers repository fetches, workspace edits, tests, builds, and OTA classification. Full Development Access adds the interactive shell, managed SDK and Node operations, Key Manager diagnostics, APK recovery, and assigned-device testing. Changing a project profile invalidates queued MCP work and active PTY sessions issued under its prior revision.

Credential migration records metadata pointing to the original macOS Keychain items. Validate the migrated entries in Key Manager before replacing or rotating anything. An independent copy gets a separate Keychain slot. A shared reference points to the same credential and follows its rotation. Local validation checks Keychain availability, expiration, and credential format. The consuming provider or signed-build validation confirms provider acceptance.

For a full-access project, use `request_project_release` to submit the exact target for local approval. ADM queues the release only when the desktop owner approves that request. Existing manually enabled automatic OTA and legacy tunnel configuration retain their previously authorized behavior.

## Android diagnostic permissions

The FastMCP declarations in worker/mcp_server.py are the discovery source. The new run_device_diagnostic and get_diagnostic_timeline tools use the existing run_device_lab grant and local project enablement. No new operation is auto-granted. Review that grant before reconnecting, since it now includes persistent display overrides and bounded device HTTPS GETs. The typed wrapper uses the existing scenario validator, queue and approval rules. get_device_lab exposes catalog metadata within the existing project scope. Results still require evidence authorization. Never accept endpoint URLs, curl options, arbitrary log filters or shell commands from MCP. The Mac operator chooses a non-sensitive backend health endpoint locally.

### Streaming and device probes

FastMCP generates tool discovery and input schemas from worker/mcp_server.py. After the Owner updates the local bundle, a connected client moves to the new version by itself (worker/adm_reconnect.py); reconnect it only when it does not. No new tunnel, automatically granted operations or changes to signing are needed.

- run_device_diagnostic, get_diagnostic_timeline, get_diagnostic_history and compare_device_network require run_device_lab and existing local authorization. Review the scope before use. Probes can send a fixed 1 MB zero payload to Cloudflare and ten ICMP echo requests to 1.1.1.1.
- start_iphone_monitor and read_iphone_monitor require run_assigned_device. Starting also requires explicit approval, exact configured UDID and the recorded project iOS artifact. ios_runtime is non-replayable.
- stop_runtime_monitor requires explicit approval, the corresponding device operation and cancel_build. Only the target project, role and monitor job are accepted.
- Automatic Android screenshots are disabled by default. Only enroll a synthetic APK with no sensitive content. No OCR or visual secret redaction is provided. Never enroll personal accounts or production data. Revoking consent prevents future captures and does not remove existing evidence.
