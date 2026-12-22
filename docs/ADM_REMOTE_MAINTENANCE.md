# ADM remote maintenance and settings review

## Diagnose without manual Terminal commands

- `get_adm_health` reports the local installed/worker version, current MCP invocation, known tunnel services and latest compatible MCP response. The expensive isolated stdio probe remains available from local **Check health** and supervised installation.
- `get_adm_logs(project)` lists available diagnostic sources. Fetch a source with no offset for the latest page; use offset 0 and the returned generation/next_offset for history, or a short literal query for filtering. Missing files, rotation and oversized/incomplete lines are explicit. Tunnel diagnostics preserve recognized DNS, timeout, network and retry categories and bounded metadata; transport payloads and audit command contents are not returned. Worker and update text is redacted on a best-effort basis. Build, device and host job logs retain their existing scoped tools.
- The same diagnostic log reader is in **Settings → MCP access → Diagnostic logs**, usable locally if the Internet is down.
- The local installer result and remote verification are distinct. If no recent compatible call exists, the UI does not claim a working connection. A running service is not proof of connectivity. A recoverable last-call timestamp is not a continuous heartbeat.
- Detect the previously configured Work LaunchAgent as well as Homebrew. Local **Reconnect tunnel** restarts only existing services and can interrupt active calls. Self-update retries a failed restart of a previously loaded Work agent, and records the local-install verdict separately from remote verification. Existing launchd KeepAlive handles ongoing network recovery. No DNS, credentials, browser sessions or tunnel configurations are changed.
- If the Mac or upstream tunnel is offline, remote log reads cannot work until connectivity returns. The local files and durable receipts remain available; do not blindly retry mutations after a response is lost.

## Settings workflow

ADM prepares exact reviews so the owner need not edit settings manually. An already scoped connection with `maintain_adm` and Owner Host Access can:
1. Call `get_adm_settings(project, kind, scope)`. The default scope is ALL; use a project ID for an individual override. ALL requires every current project to be enrolled in the caller's saved MCP permission profile. Legacy connections must use a saved profile.
2. Call `request_adm_settings_change(project, kind, patch, revision, scope)` with the returned exact revision. The request performs a rolled-back preview of the real setter; no settings are applied.
3. If the receipt has `chat_eligible: true`, call `confirm_adm_settings_change(project, request_id, review_digest)`. It has no approval boolean argument: the MCP server requests a native form containing the exact persisted diff, and commits only after a positive response. Reject changes no settings; cancel, unsupported client, timeout or lost connection leaves the request pending unless the durable receipt says otherwise. The installed connection reports `settings_chat_form_supported` in `get_adm_capabilities`. A client can synthesize form replies, so these receipts are labeled MCP elicitation, not independently authenticated human approval.
4. For protected settings, or if this client cannot display the native form, use **Settings → MCP access → Settings approval inbox** for independent local owner consent. Both paths reuse the same atomic setter, exact preview, scope and revision checks. A stale, expired, duplicated, revoked or out-of-scope request must not apply. Pending requests last 24 hours; history is bounded to 100 requests.
5. Call `get_adm_settings_requests(project, request_id)` for the durable result. Do not interpret submission as approval. If the owner is unavailable, continue independent QA and defer the change.

Supported patch categories:
| kind | patch |
| --- | --- |
| permissions | supported operation names and true/false. No membership change. |
| project_access | profile: read_only, standard_development, full_development or null |
| ai_workspace | enabled, browser_enabled, browser_profile, daily_limit, rules, review_mode; chat_url and chat_send_enabled only for an individual project |
| worker | paused, prevent_sleep (existing per-job sleep behavior), All only |
| host_preferences | terminal_mode: visible or background, All only |

Chat review is limited to worker pause/sleep preferences, visible Terminal mode, AI Workspace daily request limit, and revoking already saved routine operations (no new explicit or effective grants or membership; only exact selected operations). A shared save that would affect unrelated settings remains local. New grants, development profiles, browser routes/send consent, the reviewer policy, background Terminal mode, credentials and release actions still require their existing independent local review. No chat client may assert approval through a tool parameter, and AI advisory decisions cannot be used as owner approval.

Shared defaults preserve per-project overrides. No raw database, Keychain, source path, browser session, signing material, operating-system permissions or release approval writes are exposed by this workflow. Project release/environment config uses the existing specialized tools and their approvals. No automatic privilege grant, new project enrollment, production action, external-service approval, or owner-host enablement is performed. Updating the app does not change live settings. External MCP clients may need to reconnect/reload the tool catalog to discover settings and diagnostic tools.
